"""Python facts from the standard-library `ast`: exact syntax, no guessing.

What is extracted: definitions with signatures and line ranges; imports; calls and references to
module-level names (attributed to the enclosing definition); web routes declared with decorators
(FastAPI, Flask); router declarations and mounts; outgoing HTTP calls (httpx, requests, aiohttp);
environment-variable reads, including pydantic `BaseSettings` fields; SQLAlchemy and Django models
and their relationships; and entry points.

Resolution (which file an import names, which definition a call reaches) is the linker's job.
"""

from __future__ import annotations

import ast

from app.analysis.facts import (
    HTTP_METHODS,
    Call,
    EntryPoint,
    EnvRead,
    FileFacts,
    HttpCall,
    Import,
    ModelDecl,
    ModelRelation,
    Route,
    RouterDecl,
    RouterMount,
    Symbol,
)
from app.analysis.graph import is_test_path

HTTP_CLIENTS = {"httpx", "requests", "aiohttp"}
ROUTER_FACTORIES = {"APIRouter": "router", "FastAPI": "app", "Flask": "app", "Blueprint": "router"}
MAX_SIGNATURE = 240


def dotted(node: ast.AST) -> str | None:
    """`a.b.c` for a chain of attribute accesses on a name, and `super.m` for `super().m`;
    None for anything else."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "super" and parts:
        node = node.func
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _template(node: ast.AST, constants: dict[str, str]) -> str | None:
    """A URL argument: a literal, a module-level string constant, or an f-string with {} holes."""
    if (literal := _str(node)) is not None:
        return literal
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.JoinedStr):
        return "".join(_str(v) or "{}" for v in node.values)
    return None


def _keyword(call: ast.Call, *names: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg in names), None)


def _annotation_target(node: ast.AST) -> str | None:
    """The model a `Mapped[...]` annotation points at: Mapped["Farmer"], Mapped[list[Farmer]]."""
    while isinstance(node, ast.Subscript):
        node = node.slice
    if isinstance(node, ast.Tuple) and node.elts:
        node = node.elts[0]
    if (literal := _str(node)) is not None:
        return literal.strip("\"'")
    return node.id if isinstance(node, ast.Name) else None


def _decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> tuple[str, ...]:
    names = []
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        name = dotted(target)
        if name:
            names.append(name)
    return tuple(names)


def _is_test_client(holder: str) -> bool:
    """`client`, `test_client`, `api_client`, `self.client`: the conventional names of a test client
    (FastAPI/Starlette TestClient, Flask's test_client, Django's Client)."""
    last = holder.rsplit(".", 1)[-1]
    return last == "client" or last.endswith("_client")


class _Extractor(ast.NodeVisitor):
    def __init__(self, facts: FileFacts, module_names: set[str], constants: dict[str, str]) -> None:
        self.facts = facts
        self.in_test = is_test_path(facts.path)
        self.module_names = module_names  # names bound at module level: imports and definitions
        self.constants = constants
        self.http_aliases: dict[str, str] = {}
        self.scope: list[tuple[str, str]] = []  # (qualname, kind) of enclosing definitions
        self.seen_symbols: set[str] = set()
        self.seen_refs: set[tuple[str | None, str, str]] = set()

    # Scope helpers
    @property
    def caller(self) -> str | None:
        return self.scope[-1][0] if self.scope else None

    def _qualname(self, name: str) -> str:
        return f"{self.scope[-1][0]}.{name}" if self.scope else name

    def _record(self, callee: str, line: int, kind: str = "call") -> None:
        key = (self.caller, callee, kind)
        if key not in self.seen_refs:
            self.seen_refs.add(key)
            self.facts.calls.append(Call(self.caller, callee, line, kind))

    def _add_symbol(self, symbol: Symbol) -> None:
        if symbol.qualname not in self.seen_symbols:  # a redefinition keeps the first
            self.seen_symbols.add(symbol.qualname)
            self.facts.symbols.append(symbol)

    # Imports
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.facts.imports.append(Import(alias.name, node.lineno, alias=alias.asname))
            root = alias.name.split(".")[0]
            if root in HTTP_CLIENTS:
                self.http_aliases[alias.asname or root] = root

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        names = tuple((a.name, a.asname or a.name) for a in node.names)
        self.facts.imports.append(Import(node.module or "", node.lineno, level=node.level, names=names))

    # Definitions
    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        qualname = self._qualname(node.name)
        in_class = bool(self.scope) and self.scope[-1][1] in ("class", "model")
        prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
        signature = f"{prefix} {node.name}({ast.unparse(node.args)})"
        if node.returns is not None:
            signature += f" -> {ast.unparse(node.returns)}"
        start = min([d.lineno for d in node.decorator_list] + [node.lineno])
        doc = ast.get_docstring(node)
        self._add_symbol(
            Symbol(
                name=node.name,
                qualname=qualname,
                kind="method" if in_class else "function",
                start_line=start,
                end_line=node.end_lineno or node.lineno,
                signature=signature[:MAX_SIGNATURE],
                exported=not node.name.startswith("_"),
                parent=self.caller,
                doc=doc.splitlines()[0] if doc else None,
                decorators=_decorator_names(node),
            )
        )
        for decorator in node.decorator_list:
            self._route_from_decorator(decorator, qualname)
        self.scope.append((qualname, "function"))
        self.visit(node.args)  # defaults such as Depends(get_db) belong to the function
        for statement in node.body:
            self.visit(statement)
        self.scope.pop()

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def _route_from_decorator(self, decorator: ast.expr, handler: str) -> None:
        if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)):
            return
        router = dotted(decorator.func.value)
        verb = decorator.func.attr.lower()
        path = _str(decorator.args[0]) if decorator.args else _str(_keyword(decorator, "path", "rule"))
        if path is None:
            return
        if verb in HTTP_METHODS:
            methods = [verb.upper()]
        elif verb in ("route", "api_route"):  # Flask / FastAPI: methods=[...], default GET
            listed = _keyword(decorator, "methods")
            elements = listed.elts if isinstance(listed, ast.List | ast.Tuple) else []
            methods = [m.upper() for e in elements if (m := _str(e))] or ["GET"]
        elif verb == "websocket":
            methods = ["WS"]
        else:
            return
        for method in methods:
            self.facts.routes.append(Route(method, path, handler, decorator.lineno, router))

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualname = self._qualname(node.name)
        bases = [b for b in (dotted(base) for base in node.bases) if b]
        table = next(
            (
                _str(stmt.value)
                for stmt in node.body
                if isinstance(stmt, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in stmt.targets)
            ),
            None,
        )
        django = any(b.endswith("models.Model") for b in bases)
        orm = "sqlalchemy" if table else "django" if django else None
        doc = ast.get_docstring(node)
        self._add_symbol(
            Symbol(
                name=node.name,
                qualname=qualname,
                kind="model" if orm else "class",
                start_line=min([d.lineno for d in node.decorator_list] + [node.lineno]),
                end_line=node.end_lineno or node.lineno,
                signature=f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}",
                exported=not node.name.startswith("_"),
                parent=self.caller,
                doc=doc.splitlines()[0] if doc else None,
                decorators=_decorator_names(node),
            )
        )
        if orm:
            self.facts.models.append(ModelDecl(qualname, table, node.lineno, orm))
        for base in node.bases:
            # Generic bases: Serializer[str], Generic[T] -> the class being subscripted.
            if (name := dotted(base.value if isinstance(base, ast.Subscript) else base)) is not None:
                self.scope.append((qualname, "class"))
                self._record(name, base.lineno, "inherit")
                self.scope.pop()
        settings = any(b.split(".")[-1] == "BaseSettings" for b in bases)
        self.scope.append((qualname, "model" if orm else "class"))
        for statement in node.body:
            if orm:
                self._relations(statement, qualname, orm)
            if settings and isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                name = statement.target.id
                if not name.startswith("_") and name != "model_config":
                    self.facts.env_reads.append(EnvRead(qualname, name.upper(), statement.lineno, "settings"))
            self.visit(statement)
        self.scope.pop()

    def _relations(self, statement: ast.stmt, model: str, orm: str) -> None:
        value = statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None
        for node in ast.walk(value) if value is not None else ():
            if not isinstance(node, ast.Call):
                continue
            func = (dotted(node.func) or "").split(".")[-1]
            first = node.args[0] if node.args else None
            if func == "relationship":
                target = _str(first) if first is not None else None
                if target is None and isinstance(statement, ast.AnnAssign):
                    target = _annotation_target(statement.annotation)
                if target:
                    self.facts.relations.append(ModelRelation(model, target, node.lineno, "relationship"))
            elif func == "ForeignKey" and first is not None:
                if orm == "sqlalchemy" and (ref := _str(first)):
                    self.facts.relations.append(
                        ModelRelation(model, ref.split(".")[0], node.lineno, "foreign_key")
                    )
                elif orm == "django":
                    target = _str(first) or dotted(first)
                    if target:
                        name = target.split(".")[-1]
                        self.facts.relations.append(ModelRelation(model, name, node.lineno, "relationship"))
            elif func in ("ManyToManyField", "OneToOneField") and first is not None:
                target = _str(first) or dotted(first)
                if target:
                    self.facts.relations.append(
                        ModelRelation(model, target.split(".")[-1], node.lineno, "relationship")
                    )

    # Module-level statements
    def visit_Assign(self, node: ast.Assign) -> None:
        if not self.scope and isinstance(node.value, ast.Call):
            factory = (dotted(node.value.func) or "").split(".")[-1]
            if factory in ROUTER_FACTORIES:
                prefix = _str(_keyword(node.value, "prefix", "url_prefix")) or ""
                kind = ROUTER_FACTORIES[factory]
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.facts.routers.append(RouterDecl(target.id, prefix, node.lineno, kind))
                if kind == "app":
                    self.facts.entry_points.append(EntryPoint("web_app", node.lineno, f"{factory}()"))
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        test = node.test
        if (
            not self.scope
            and isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
            and any(_str(c) == "__main__" for c in test.comparators)
        ):
            self.facts.entry_points.append(EntryPoint("main_guard", node.lineno, 'if __name__ == "__main__"'))
        self.generic_visit(node)

    # Expressions
    def visit_Call(self, node: ast.Call) -> None:
        callee = dotted(node.func)
        if callee is not None:
            self._record(callee, node.lineno)
            self._special_call(node, callee)
        else:
            self.visit(node.func)
        for argument in node.args:
            self.visit(argument)
        for keyword in node.keywords:
            self.visit(keyword.value)

    def _special_call(self, node: ast.Call, callee: str) -> None:
        root, _, rest = callee.partition(".")
        verb = callee.rsplit(".", 1)[-1].lower()
        # Outgoing HTTP: httpx.post(URL), requests.get(...), client.request("GET", URL)
        if root in self.http_aliases and verb in (*HTTP_METHODS, "request"):
            args = list(node.args)
            method = verb.upper()
            if verb == "request" and args:
                method = (_str(args.pop(0)) or "ANY").upper()
            url = (
                _template(args[0], self.constants)
                if args
                else _template(_keyword(node, "url") or ast.Constant(None), self.constants)
            )
            if url is not None:
                self.facts.http_calls.append(
                    HttpCall(self.caller, self.http_aliases[root], method, url, node.lineno)
                )
        # Test clients: client.post("/api/x") requests the app's own routes. In test files any
        # holder counts (fixtures are named browser, api, anon...): a path argument gives it away.
        elif (
            rest
            and (self.in_test or _is_test_client(callee.rsplit(".", 1)[0]))
            and verb in HTTP_METHODS
            and node.args
        ):
            url = _template(node.args[0], self.constants)
            if url is not None and url.startswith("/"):
                self.facts.http_calls.append(
                    HttpCall(self.caller, "testclient", verb.upper(), url, node.lineno)
                )
        # Environment: os.getenv("X"), os.environ.get("X"), getenv("X")
        getenv = callee in ("os.getenv", "os.environ.get", "getenv", "environ.get")
        if getenv and node.args and (name := _str(node.args[0])) is not None:
            self.facts.env_reads.append(EnvRead(self.caller, name, node.lineno))
        # Router mounts: app.include_router(farmers.router, prefix="/api")
        if verb in ("include_router", "register_blueprint") and node.args and rest:
            target = dotted(node.args[0])
            if target is not None:
                prefix = _str(_keyword(node, "prefix", "url_prefix")) or ""
                self.facts.mounts.append(RouterMount(target, prefix, node.lineno, callee.rsplit(".", 1)[0]))

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if dotted(node.value) in ("os.environ", "environ") and (name := _str(node.slice)) is not None:
            self.facts.env_reads.append(EnvRead(self.caller, name, node.lineno))
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        name = dotted(node)
        if name is not None and isinstance(node.ctx, ast.Load) and name.split(".")[0] in self.module_names:
            self._record(name, node.lineno, "reference")
            return
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and node.id in self.module_names:
            self._record(node.id, node.lineno, "reference")


def _module_bindings(tree: ast.Module) -> tuple[set[str], dict[str, str]]:
    """Names bound at module level (imports and definitions), and module-level string constants."""
    names: set[str] = set()
    constants: dict[str, str] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            names.update((a.asname or a.name.split(".")[0]) for a in statement.names)
        elif isinstance(statement, ast.ImportFrom):
            names.update((a.asname or a.name) for a in statement.names)
        elif isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(statement.name)
        elif isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
                    if (literal := _str(statement.value)) is not None:
                        constants[target.id] = literal
    # Imports inside functions (lazy imports) bind names too.
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update((a.asname or a.name) for a in node.names)
        elif isinstance(node, ast.Import):
            names.update((a.asname or a.name.split(".")[0]) for a in node.names)
    return names, constants


def python_facts(path: str, source: str) -> FileFacts:
    facts = FileFacts(path=path, language="python")
    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as exc:
        facts.error = f"Could not parse: {exc}"
        return facts
    names, constants = _module_bindings(tree)
    _Extractor(facts, names, constants).visit(tree)
    return facts
