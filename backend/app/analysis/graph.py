"""The linker: turns per-file facts into one code graph for a snapshot.

Nodes are strings:
  file:<path>                 a source file
  sym:<path>#<qualname>       a definition
  route:<METHOD> <path>       an HTTP endpoint, with router prefixes applied
  ext:<package or host>       an external dependency or service
  env:<NAME>                  an environment variable

Every edge records where it was found (path and line) and how certain it is:
  confirmed  resolved through the language's own rules: an import that names a file in the
             repository, a call whose name is bound to a definition by an import or by scope
  inferred   matched by convention: a frontend URL matched to a backend route, a method call
             matched to the only method in the repository with that name

Nothing is added on a guess: a call that cannot be resolved is simply not an edge.
"""

from __future__ import annotations

import posixpath
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from app.analysis.facts import Call, FileFacts, HttpCall, Symbol

Confidence = Literal["confirmed", "inferred"]

JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
# Third-party clients whose use marks an integration with an external service.
SERVICE_PACKAGES = {
    "openai", "anthropic", "boto3", "botocore", "stripe", "twilio", "sendgrid", "redis", "celery",
    "qdrant_client", "pymongo", "motor", "elasticsearch", "kafka", "aiokafka", "pika", "firebase_admin",
    "slack_sdk", "smtplib", "httpx", "requests", "aiohttp", "google", "tiktoken", "@supabase/supabase-js",
    "firebase", "@aws-sdk", "axios", "@prisma/client", "mongoose", "pg", "ioredis", "nodemailer",
}  # fmt: skip
# Method names too common to infer a target from the name alone.
COMMON_METHODS = {
    "get", "set", "run", "add", "put", "pop", "close", "open", "commit", "update", "delete", "save",
    "json", "items", "keys", "values", "append", "extend", "remove", "clear", "copy", "load", "read",
    "write", "send", "call", "init", "start", "stop", "execute", "query", "filter", "first", "all",
    "count", "render", "create", "flush", "refresh", "search", "parse", "format", "validate", "then",
    "catch", "map", "join", "split", "strip", "lower", "upper", "replace", "find", "match", "test",
    "push", "emit", "on", "off", "next", "dispose", "reset", "scalar", "scalars", "list",
}  # fmt: skip
TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$"
    r"|(^|/)conftest\.py$|(^|/)(vitest|jest)\.setup\.[cm]?[jt]sx?$|(^|/)setupTests\.[jt]sx?$"
)
PARAM = re.compile(r"^(\{.*\}|:.+|\[.+\])$")


def is_test_path(path: str) -> bool:
    return bool(TEST_PATH.search(path))


def file_key(path: str) -> str:
    return f"file:{path}"


def sym_key(path: str, qualname: str) -> str:
    return f"sym:{path}#{qualname}"


@dataclass(frozen=True)
class Edge:
    kind: str
    source: str
    target: str
    confidence: Confidence
    path: str  # where the evidence is
    line: int
    detail: str | None = None


@dataclass(frozen=True)
class RouteNode:
    key: str
    method: str
    path: str
    file: str
    line: int
    handler: str | None  # symbol key


@dataclass(frozen=True)
class UnmatchedRequest:
    caller: str
    method: str
    url: str
    path: str
    line: int
    client: str


@dataclass
class CodeGraph:
    files: dict[str, str] = field(default_factory=dict)  # path -> language
    symbols: dict[str, tuple[str, Symbol]] = field(default_factory=dict)  # key -> (path, symbol)
    routes: dict[str, RouteNode] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    unmatched_requests: list[UnmatchedRequest] = field(default_factory=list)
    entry_points: list[tuple[str, str, int, str]] = field(default_factory=list)  # (path, kind, line, detail)
    models: dict[str, str | None] = field(default_factory=dict)  # symbol key -> table
    parse_errors: dict[str, str] = field(default_factory=dict)


# A name in a file is bound to one of these.
@dataclass(frozen=True)
class _File:
    path: str


@dataclass(frozen=True)
class _Sym:
    path: str
    qualname: str


@dataclass(frozen=True)
class _Ext:
    package: str


@dataclass(frozen=True)
class _Attr:  # a module-level variable that is not a definition (e.g. `router = APIRouter()`)
    path: str
    name: str


_Target = _File | _Sym | _Ext | _Attr


def _python_module_names(path: str) -> list[str]:
    """Every dotted name a file could be imported as, depending on the source root:
    backend/app/db/models.py -> backend.app.db.models, app.db.models, db.models, models."""
    parts = path[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return [".".join(parts[i:]) for i in range(len(parts))]


def _module_root(path: str, name: str) -> str:
    """The source root `path` is importable from as `name`: backend/app/main.py, app.main -> backend/."""
    stem = name.replace(".", "/")
    for suffix in (f"{stem}.py", f"{stem}/__init__.py"):
        if path == suffix or path.endswith("/" + suffix):
            return path[: len(path) - len(suffix)]
    return ""


def _common_prefix(a: str, b: str) -> int:
    return len(posixpath.commonpath([a, b])) if a and b else 0


def _norm_route(path: str) -> str:
    path = re.sub(r"/{2,}", "/", "/" + path.strip())
    path = re.sub(r":([A-Za-z_]\w*)", r"{\1}", path)  # Express :id -> {id}
    return path.rstrip("/") or "/"


def _request_path(url: str) -> str | None:
    """The path of a request URL, or None for a request to another host."""
    if re.match(r"^https?://", url):
        host = re.sub(r"^https?://", "", url).split("/", 1)
        if not host[0].startswith(("localhost", "127.0.0.1", "{}")):
            return None
        url = "/" + (host[1] if len(host) > 1 else "")
    url = re.sub(r"^(\{\})+", "", url)  # a base-URL variable: `${API_URL}/api/x`
    url = url.split("?", 1)[0].split("#", 1)[0]
    return _norm_route(url) if url.startswith("/") else None


def _segments_match(route: str, request: str) -> bool:
    r, q = route.strip("/").split("/"), request.strip("/").split("/")
    if len(r) != len(q):
        return False
    return all(
        a == b or (PARAM.match(a) and b) or (b == "{}" and PARAM.match(a)) for a, b in zip(r, q, strict=True)
    )


class _Linker:
    def __init__(
        self,
        facts: dict[str, FileFacts],
        aliases: list[tuple[str, str]],
        virtual: frozenset[str] = frozenset(),
    ) -> None:
        self.facts = facts
        # Package markers that are not real files here (empty __init__.py files are not indexed, and
        # namespace packages have none): imports resolve through them, but they are not graph nodes.
        self.virtual = virtual
        self.aliases = aliases  # (specifier prefix, repository directory), e.g. ("@/", "frontend/")
        self.graph = CodeGraph()
        self.by_file: dict[str, dict[str, Symbol]] = {
            p: {s.qualname: s for s in f.symbols} for p, f in facts.items()
        }
        self.py_modules: dict[str, list[str]] = defaultdict(list)
        for path, f in facts.items():
            if f.language == "python":
                for name in _python_module_names(path):
                    self.py_modules[name].append(path)
        self.bindings: dict[str, dict[str, _Target]] = {}
        self.method_index: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for path, symbols in self.by_file.items():
            for symbol in symbols.values():
                if symbol.kind == "method":
                    self.method_index[symbol.name].append((path, symbol.qualname))
        self.seen_edges: set[tuple[str, str, str]] = set()
        # Base-class expressions per class, as written: (path, class qualname) -> ["Serializer", ...]
        self.base_exprs: dict[tuple[str, str], list[str]] = defaultdict(list)
        self._bases: dict[tuple[str, str], list[_Sym]] = {}
        for path, f in facts.items():
            for call in f.calls:
                if call.kind == "inherit" and call.caller:
                    self.base_exprs[(path, call.caller)].append(call.callee)

    def edge(
        self,
        kind: str,
        source: str,
        target: str,
        confidence: Confidence,
        path: str,
        line: int,
        detail: str | None = None,
    ) -> None:
        if source == target:
            return
        if self.virtual and (source[5:] in self.virtual or target[5:] in self.virtual):
            return
        key = (kind, source, target)
        if key in self.seen_edges:  # one edge per relationship; the first occurrence is the evidence
            return
        self.seen_edges.add(key)
        self.graph.edges.append(Edge(kind, source, target, confidence, path, line, detail))

    # Module resolution
    def python_module(self, name: str, importer: str) -> str | None:
        candidates = self.py_modules.get(name)
        if not candidates:
            return None

        def rank(path: str) -> tuple[bool, int, int]:
            # Python finds a module under the source root on sys.path, which contains the code
            # importing it: prefer that root (the deepest, for nested projects such as test
            # fixtures), then the path sharing the longest prefix with the importer.
            root = _module_root(path, name)
            inside = importer.startswith(root)
            return inside, len(root) if inside else 0, _common_prefix(path, importer)

        return max(sorted(candidates), key=rank)

    def python_relative(self, module: str, level: int, importer: str) -> str | None:
        package = posixpath.dirname(importer).split("/") if posixpath.dirname(importer) else []
        base = package[: len(package) - (level - 1)] if level > 1 else package
        stem = "/".join([*base, *module.split(".")]) if module else "/".join(base)
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            if candidate in self.facts:
                return candidate
        return None

    def js_module(self, specifier: str, importer: str) -> str | None:
        stem: str | None = None
        if specifier.startswith("."):
            stem = posixpath.normpath(posixpath.join(posixpath.dirname(importer), specifier))
        else:
            for prefix, directory in self.aliases:
                if specifier.startswith(prefix):
                    stem = posixpath.normpath(posixpath.join(directory, specifier[len(prefix) :]))
                    break
        if stem is None:
            return None
        if stem not in self.facts:  # "./api.js" written for a TypeScript file api.ts
            stem = re.sub(r"\.(js|jsx|mjs)$", "", stem)
        for candidate in (
            stem,
            *(stem + e for e in JS_EXTENSIONS),
            *(f"{stem}/index{e}" for e in JS_EXTENSIONS),
        ):
            if candidate in self.facts:
                return candidate
        return None

    @staticmethod
    def js_package(specifier: str) -> str:
        parts = specifier.split("/")
        return "/".join(parts[:2]) if specifier.startswith("@") else parts[0]

    # Bindings
    def member(self, path: str, name: str, depth: int = 0) -> _Target | None:
        """What `name` means inside module `path`: a definition, a submodule, a variable, or a
        name the module itself imported (a re-export)."""
        if name in self.by_file.get(path, {}):
            return _Sym(path, name)
        f = self.facts.get(path)
        if f is None:
            return None
        if f.language == "python" and path.endswith("__init__.py"):
            sub = self.python_relative(name, 1, path)
            if sub is not None:
                return _File(sub)
        if depth < 3:
            bound = self.bind(path).get(name)
            if bound is not None and not (isinstance(bound, _Attr) and bound.path == path):
                return bound
        if any(r.name == name for r in f.routers) or f.language == "python":
            return _Attr(path, name)
        return None

    def bind(self, path: str) -> dict[str, _Target]:
        cached = self.bindings.get(path)
        if cached is not None:
            return cached
        bound: dict[str, _Target] = {}
        self.bindings[path] = bound  # set first: import cycles terminate
        f = self.facts[path]
        for symbol in f.symbols:
            if symbol.parent is None:
                bound[symbol.name] = _Sym(path, symbol.qualname)
        for router in f.routers:
            bound.setdefault(router.name, _Attr(path, router.name))
        for imp in f.imports:
            if f.language == "python":
                self._bind_python(path, imp.module, imp.level, imp.names, imp.alias, bound)
            else:
                self._bind_js(path, imp.module, imp.names, imp.alias, bound)
        return bound

    def _bind_python(
        self,
        path: str,
        module: str,
        level: int,
        names: tuple[tuple[str, str], ...],
        alias: str | None,
        bound: dict[str, _Target],
    ) -> None:
        if not names:  # import a.b.c [as x]
            target = self.python_module(module, path)
            local = alias or module.split(".")[0]
            if alias:
                bound[local] = _File(target) if target else _Ext(module.split(".")[0])
            else:
                top = self.python_module(module.split(".")[0], path)
                bound[local] = (
                    _File(top) if top else (_File(target) if target and "." not in module else _Ext(local))
                )
            return
        base = self.python_relative(module, level, path) if level else self.python_module(module, path)
        for name, local in names:
            if name == "*":
                continue
            if base is not None:
                submodule = self.python_relative(name, 1, base) if base.endswith("__init__.py") else None
                if submodule is None and not level:
                    submodule = self.python_module(f"{module}.{name}", path)
                if submodule is not None:
                    bound[local] = _File(submodule)
                    continue
                if base != path:
                    found = self.member(base, name, depth=1)
                    if found is not None:
                        bound[local] = found
                        continue
            elif not level:
                bound[local] = _Ext(module.split(".")[0])

    def _bind_js(
        self,
        path: str,
        specifier: str,
        names: tuple[tuple[str, str], ...],
        alias: str | None,
        bound: dict[str, _Target],
    ) -> None:
        target = self.js_module(specifier, path)
        if target is None:
            if specifier.startswith("."):
                return
            for _, local in names:
                bound[local] = _Ext(self.js_package(specifier))
            if alias:
                bound[alias] = _Ext(self.js_package(specifier))
            return
        if alias:
            bound[alias] = _File(target)
        for name, local in names:
            if name == "default":
                default = self.facts[target].exports_default
                resolved = self.member(target, default, depth=1) if default else None
                bound[local] = resolved or _File(target)
            else:
                resolved = self.member(target, name, depth=1)
                if resolved is not None:
                    bound[local] = resolved

    # Resolution of a dotted name used in a file
    def resolve(self, path: str, caller: str | None, callee: str) -> tuple[_Target | None, bool]:
        """(target, fully resolved). A partial resolution stops at the last definition reached."""
        parts = callee.split(".")
        symbols = self.by_file.get(path, {})
        if parts[0] in ("self", "this", "cls", "super") and caller:
            cls = self.enclosing_class(path, caller)
            if cls is None or len(parts) < 2:
                return None, False
            # self.m: the class's own method, else the nearest inherited one; super.m: inherited only.
            found = self.find_method(path, cls, parts[1], own=parts[0] != "super")
            return (found, len(parts) == 2) if found else (None, False)
        # Enclosing scopes first: a nested function, a sibling method.
        if caller:
            scope = caller
            while scope:
                qual = f"{scope}.{parts[0]}"
                if qual in symbols:
                    return self._walk(_Sym(path, qual), parts[1:])
                scope = scope.rpartition(".")[0]
        target = self.bind(path).get(parts[0])
        if target is None:
            return None, False
        return self._walk(target, parts[1:])

    def _walk(self, target: _Target, rest: list[str]) -> tuple[_Target | None, bool]:
        for i, part in enumerate(rest):
            if isinstance(target, _File):
                nxt = self.member(target.path, part)
                if nxt is None or isinstance(nxt, _Ext):
                    return target, False
                target = nxt
            elif isinstance(target, _Sym):
                qual = f"{target.qualname}.{part}"
                if qual in self.by_file.get(target.path, {}):
                    target = _Sym(target.path, qual)
                else:
                    return target, False
            elif isinstance(target, _Ext):
                return target, i == len(rest)
            else:
                return target, False
        return target, True

    def base_classes(self, path: str, cls: str) -> list[_Sym]:
        """The class's base classes defined in the repository, in declaration order."""
        cached = self._bases.get((path, cls))
        if cached is not None:
            return cached
        self._bases[(path, cls)] = []  # set first: a class listed as its own base terminates
        out = []
        for expr in self.base_exprs.get((path, cls), []):
            scope = cls.rpartition(".")[0] or None
            target, complete = self.resolve(path, scope, expr)
            if isinstance(target, _Sym) and complete:
                symbol = self.by_file[target.path].get(target.qualname)
                if symbol is not None and symbol.kind in ("class", "model"):
                    out.append(target)
        self._bases[(path, cls)] = out
        return out

    def find_method(
        self,
        path: str,
        cls: str,
        name: str,
        *,
        own: bool = True,
        seen: frozenset[tuple[str, str]] = frozenset(),
    ) -> _Sym | None:
        """Method lookup through in-repository base classes, depth first in declaration order (an
        approximation of Python's MRO that is exact for single inheritance)."""
        if (path, cls) in seen:
            return None
        if own and f"{cls}.{name}" in self.by_file.get(path, {}):
            return _Sym(path, f"{cls}.{name}")
        for base in self.base_classes(path, cls):
            found = self.find_method(base.path, base.qualname, name, seen=seen | {(path, cls)})
            if found is not None:
                return found
        return None

    def enclosing_class(self, path: str, qualname: str) -> str | None:
        symbols = self.by_file.get(path, {})
        scope = qualname
        while scope:
            symbol = symbols.get(scope)
            if symbol is not None and symbol.kind in ("class", "model"):
                return scope
            scope = scope.rpartition(".")[0]
        return None

    # Building
    def link(self) -> CodeGraph:
        g = self.graph
        for path, f in self.facts.items():
            if path in self.virtual:
                continue
            g.files[path] = f.language
            if f.error:
                g.parse_errors[path] = f.error
            for symbol in f.symbols:
                g.symbols[sym_key(path, symbol.qualname)] = (path, symbol)
                if symbol.parent:
                    self.edge(
                        "contains",
                        sym_key(path, symbol.parent),
                        sym_key(path, symbol.qualname),
                        "confirmed",
                        path,
                        symbol.start_line,
                    )
            for model in f.models:
                g.models[sym_key(path, model.qualname)] = model.table
            for entry in f.entry_points:
                g.entry_points.append((path, entry.kind, entry.line, entry.detail))
        for path in self.facts:
            self._imports(path)
            self._calls(path)
            self._env(path)
            self._relations(path)
        self._routes()
        for path, f in self.facts.items():
            for request in f.http_calls:
                self._request(path, request)
        self._tests()
        return g

    def _source(self, path: str, caller: str | None) -> str:
        return sym_key(path, caller) if caller and caller in self.by_file.get(path, {}) else file_key(path)

    def _imports(self, path: str) -> None:
        f = self.facts[path]
        stdlib = sys.stdlib_module_names
        for imp in f.imports:
            if f.language == "python":
                target = (
                    self.python_relative(imp.module, imp.level, path)
                    if imp.level
                    else self.python_module(imp.module, path)
                )
                if target is None and not imp.level and imp.names:
                    # `from app.db import repository` names a module, not a definition
                    found = False
                    for name, _ in imp.names:
                        sub = self.python_module(f"{imp.module}.{name}", path)
                        if sub is not None:
                            found = True
                            self.edge("imports", file_key(path), file_key(sub), "confirmed", path, imp.line)
                    top = imp.module.split(".")[0]
                    if not found and top and top not in stdlib and top != "__future__":
                        self.edge(
                            "imports_external", file_key(path), f"ext:{top}", "confirmed", path, imp.line
                        )
                    continue
                if target is not None:
                    self.edge("imports", file_key(path), file_key(target), "confirmed", path, imp.line)
                    for name, _ in imp.names:  # a submodule imported from its package
                        sub = (
                            self.python_relative(name, 1, target) if target.endswith("__init__.py") else None
                        )
                        if sub is not None:
                            self.edge("imports", file_key(path), file_key(sub), "confirmed", path, imp.line)
                elif not imp.level:
                    top = imp.module.split(".")[0]
                    if top and top not in stdlib and top != "__future__":
                        self.edge(
                            "imports_external", file_key(path), f"ext:{top}", "confirmed", path, imp.line
                        )
            else:
                target = self.js_module(imp.module, path)
                if target is not None:
                    self.edge("imports", file_key(path), file_key(target), "confirmed", path, imp.line)
                elif not imp.module.startswith(".") and not imp.module.startswith("node:"):
                    self.edge(
                        "imports_external",
                        file_key(path),
                        f"ext:{self.js_package(imp.module)}",
                        "confirmed",
                        path,
                        imp.line,
                    )

    def _calls(self, path: str) -> None:
        for call in self.facts[path].calls:
            self._call(path, call)

    def _call(self, path: str, call: Call) -> None:
        source = self._source(path, call.caller)
        target, complete = self.resolve(path, call.caller, call.callee)
        if isinstance(target, _Sym):
            symbol = self.by_file[target.path][target.qualname]
            key = sym_key(target.path, target.qualname)
            if call.kind == "inherit":
                kind = "inherits"
            elif call.kind == "render":
                kind = "renders"
            elif not complete or call.kind == "reference":
                kind = "uses_model" if symbol.kind == "model" else "references"
            else:
                kind = "calls"
            self.edge(kind, source, key, "confirmed", path, call.line, call.callee)
            return
        if isinstance(target, _File) and call.kind == "reference" and complete:
            self.edge("references", source, file_key(target.path), "confirmed", path, call.line, call.callee)
            return
        if isinstance(target, _Ext):
            package = target.package
            if call.kind == "call" and (
                package in SERVICE_PACKAGES or package.split("/")[0] in SERVICE_PACKAGES
            ):
                self.edge(
                    "external_call", source, f"ext:{package}", "confirmed", path, call.line, call.callee
                )
            return
        # obj.method() on an object whose type is unknown: infer only from a unique, specific name.
        parts = call.callee.split(".")
        if (
            target is None
            and call.kind == "call"
            and len(parts) >= 2
            and parts[0] not in ("self", "this", "cls", "super")
        ):
            name = parts[-1]
            matches = self.method_index.get(name, [])
            if (
                len(matches) == 1
                and name not in COMMON_METHODS
                and len(name) >= 4
                and not name.startswith("_")
            ):
                mpath, qual = matches[0]
                self.edge(
                    "calls",
                    source,
                    sym_key(mpath, qual),
                    "inferred",
                    path,
                    call.line,
                    f"{call.callee}: the only method named {name}",
                )

    def _env(self, path: str) -> None:
        for read in self.facts[path].env_reads:
            detail = "pydantic settings field" if read.via == "settings" else None
            self.edge(
                "reads_env",
                self._source(path, read.caller),
                f"env:{read.name}",
                "confirmed",
                path,
                read.line,
                detail,
            )

    def _relations(self, path: str) -> None:
        f = self.facts[path]
        for relation in f.relations:
            source = sym_key(path, relation.model)
            target: str | None = None
            if relation.kind == "foreign_key":
                owners = [k for k, table in self.graph.models.items() if table == relation.target]
                if len(owners) == 1:
                    target = owners[0]
            else:
                resolved, _ = self.resolve(path, None, relation.target)
                if isinstance(resolved, _Sym):
                    target = sym_key(resolved.path, resolved.qualname)
            if target is not None:
                self.edge("model_relation", source, target, "confirmed", path, relation.line, relation.kind)

    # Routes: apply router prefixes and mount prefixes.
    def _prefixes(self, path: str, router: str, depth: int = 0) -> list[str]:
        f = self.facts[path]
        decl = next((r for r in f.routers if r.name == router), None)
        if decl is None:
            return [""]
        if decl.kind == "app" or depth > 4:
            return [decl.prefix]
        mounted: list[str] = []
        for other, of in self.facts.items():
            for mount in of.mounts:
                target, _ = self.resolve(other, None, mount.target)
                if isinstance(target, _Attr) and target.path == path and target.name == router:
                    outer = (
                        self._prefixes(other, mount.mounted_on or "", depth + 1) if mount.mounted_on else [""]
                    )
                    mounted.extend(o + mount.prefix + decl.prefix for o in outer)
        return mounted or [decl.prefix]

    def _routes(self) -> None:
        for path, f in self.facts.items():
            for route in f.routes:
                prefixes = [""]
                if route.router:
                    if any(r.name == route.router for r in f.routers):
                        prefixes = self._prefixes(path, route.router)
                    else:
                        bound = self.bind(path).get(route.router)
                        if isinstance(bound, _Attr):
                            prefixes = self._prefixes(bound.path, bound.name)
                handler: str | None = None
                if route.handler:
                    target, complete = self.resolve(path, None, route.handler)
                    if isinstance(target, _Sym) and complete:
                        handler = sym_key(target.path, target.qualname)
                for prefix in prefixes:
                    full = _norm_route(prefix + route.path)
                    key = f"route:{route.method} {full}"
                    self.graph.routes.setdefault(
                        key, RouteNode(key, route.method, full, path, route.line, handler)
                    )
                    if handler is not None:
                        self.edge("handles", key, handler, "confirmed", path, route.line)

    def _request(self, path: str, request: HttpCall) -> None:
        source = self._source(path, request.caller)
        target_path = _request_path(request.url)
        if target_path is None:
            if request.url.startswith("http"):
                host = re.sub(r"^https?://", "", request.url).split("/", 1)[0]
                service = (
                    f"ext:{request.client}"
                    if request.client in ("httpx", "requests", "aiohttp")
                    else f"ext:{host}"
                )
                self.edge(
                    "external_call",
                    source,
                    service,
                    "confirmed",
                    path,
                    request.line,
                    f"{request.method} {request.url}",
                )
            return
        matches = [
            r
            for r in self.graph.routes.values()
            if (r.method == request.method or "ANY" in (r.method, request.method))
            and _segments_match(r.path, target_path)
        ]
        if matches:
            for route in matches:
                self.edge(
                    "http_request",
                    source,
                    route.key,
                    "inferred",
                    path,
                    request.line,
                    f"{request.method} {request.url}",
                )
        elif request.client == "testclient":
            pass  # tests request missing routes on purpose (404 checks)
        elif request.client != "wrapper" or target_path.startswith("/api"):
            self.graph.unmatched_requests.append(
                UnmatchedRequest(source, request.method, target_path, path, request.line, request.client)
            )

    def _tests(self) -> None:
        """A test file tests the definitions its tests call or reference (confirmed by resolution)."""
        for edge in list(self.graph.edges):
            if (
                edge.kind not in ("calls", "references", "renders", "uses_model")
                or edge.confidence != "confirmed"
            ):
                continue
            if not is_test_path(edge.path) or not edge.target.startswith("sym:"):
                continue
            target_path = edge.target[4:].split("#", 1)[0]
            if is_test_path(target_path):
                continue
            self.edge("tests", file_key(edge.path), edge.target, "confirmed", edge.path, edge.line)


def tsconfig_aliases(configs: dict[str, str]) -> list[tuple[str, str]]:
    """Path aliases from tsconfig/jsconfig `compilerOptions.paths`, e.g. "@/*": ["./src/*"]."""
    import json

    aliases: list[tuple[str, str]] = []
    for path, raw in configs.items():
        text = re.sub(r"//[^\n]*|/\*.*?\*/", "", raw, flags=re.S)
        text = re.sub(r",(\s*[}\]])", r"\1", text)
        try:
            options = json.loads(text).get("compilerOptions", {})
        except (json.JSONDecodeError, AttributeError):
            continue
        root = posixpath.dirname(path)
        base = posixpath.normpath(posixpath.join(root, options.get("baseUrl", ".")))
        for pattern, targets in (options.get("paths") or {}).items():
            if not targets or not isinstance(targets, list):
                continue
            prefix = pattern.rstrip("*")
            directory = posixpath.normpath(posixpath.join(base, str(targets[0]).rstrip("*")))
            aliases.append((prefix, directory + "/" if prefix.endswith("/") else directory))
    return sorted(aliases, key=lambda a: -len(a[0]))


def _package_markers(facts: dict[str, FileFacts]) -> dict[str, FileFacts]:
    """An empty __init__.py for every directory holding Python files that has none in `facts`."""
    markers: dict[str, FileFacts] = {}
    for path, f in facts.items():
        if f.language != "python":
            continue
        directory = posixpath.dirname(path)
        while directory:
            init = f"{directory}/__init__.py"
            if init in facts or init in markers:
                break
            markers[init] = FileFacts(path=init, language="python")
            directory = posixpath.dirname(directory)
    return markers


def build_graph(facts: dict[str, FileFacts], configs: dict[str, str] | None = None) -> CodeGraph:
    markers = _package_markers(facts)
    return _Linker({**facts, **markers}, tsconfig_aliases(configs or {}), frozenset(markers)).link()
