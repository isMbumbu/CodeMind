"""JavaScript and TypeScript facts from Tree-sitter syntax trees.

What is extracted: functions (declarations and named arrow functions, including ones nested in
components), classes and methods, interfaces and type aliases; imports and exports; calls and JSX
renders; HTTP requests made with fetch, axios or a wrapper called with an API path; Express and
Next.js routes; `process.env` reads; and entry points.

Request URLs are kept as written, with template substitutions as {}; matching them to backend
routes is inference and is labelled as such by the linker.
"""

from __future__ import annotations

import re
from functools import cache

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from app.analysis.facts import (
    HTTP_METHODS,
    Call,
    EntryPoint,
    EnvRead,
    FileFacts,
    HttpCall,
    Import,
    Route,
    Symbol,
)

MAX_SIGNATURE = 240
FUNCTION_NODES = {"arrow_function", "function_expression", "function", "generator_function"}
DECLARATION_NODES = {"function_declaration", "generator_function_declaration"}
# Where a bare identifier is a use of the value it names (not a declaration or a property key).
REFERENCE_PARENTS = {
    "arguments",
    "return_statement",
    "pair",
    "array",
    "jsx_expression",
    "binary_expression",
    "spread_element",
    "assignment_expression",
    "ternary_expression",
    "await_expression",
    "parenthesized_expression",
    "shorthand_property_identifier",
}
# Calls that take a path but do not make a request.
NOT_REQUESTS = {
    "push",
    "replace",
    "navigate",
    "redirect",
    "prefetch",
    "href",
    "route",
    "useRouter",
    "require",
    "use",
}
NEXT_ROUTE = re.compile(r"(?:^|/)app/(.*?)/?route\.(?:ts|tsx|js|jsx|mjs)$")
NEXT_PAGES_API = re.compile(r"(?:^|/)pages/(api/.*)\.(?:ts|tsx|js|jsx)$")
NEXT_PAGE = re.compile(
    r"(?:^|/)(?:app/(?:.*/)?(?:page|layout)|pages/(?!api/)[^/]+(?:/[^/]+)*)\.(?:tsx|jsx|ts|js)$"
)


@cache
def _parser(kind: str) -> Parser:
    if kind == "tsx":
        language = tree_sitter_typescript.language_tsx()
    elif kind == "ts":
        language = tree_sitter_typescript.language_typescript()
    else:
        language = tree_sitter_javascript.language()
    return Parser(Language(language))


def _grammar(path: str) -> str:
    if path.endswith((".tsx", ".jsx")):
        return "tsx"  # the TSX grammar also parses JSX in .jsx files
    if path.endswith((".ts", ".mts", ".cts")):
        return "ts"
    return "js"


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text is not None else ""


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _end_line(node: Node) -> int:
    return node.end_point.row + 1


def _string(node: Node | None) -> str | None:
    """A string literal's value, or a template string with substitutions written as {}."""
    if node is None:
        return None
    if node.type == "string":
        return "".join(
            _text(c) for c in node.named_children if c.type in ("string_fragment", "escape_sequence")
        )
    if node.type == "template_string":
        parts = []
        for child in node.named_children:
            parts.append("{}" if child.type == "template_substitution" else _text(child))
        return "".join(parts)
    return None


def _dotted(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type in ("identifier", "this", "property_identifier", "super"):
        return _text(node)
    if node.type == "member_expression":
        obj = _dotted(node.child_by_field_name("object"))
        prop = node.child_by_field_name("property")
        if obj is not None and prop is not None:
            return f"{obj}.{_text(prop)}"
    if node.type in ("nested_identifier", "jsx_namespace_name"):
        return _text(node)
    return None


def _object_value(obj: Node | None, key: str) -> str | None:
    """The string value of `key` in an object literal: `{ method: "POST" }`."""
    if obj is None or obj.type != "object":
        return None
    for pair in obj.named_children:
        if pair.type == "pair" and _text(pair.child_by_field_name("key")).strip("\"'") == key:
            return _string(pair.child_by_field_name("value"))
    return None


def _signature(name: str, node: Node) -> str:
    params = node.child_by_field_name("parameters") or node.child_by_field_name("parameter")
    returns = node.child_by_field_name("return_type")
    prefix = "async " if _text(node).startswith("async") else ""
    text = f"{prefix}{name}{_text(params) if params is not None else '()'}{_text(returns)}"
    return " ".join(text.split())[:MAX_SIGNATURE]


def _next_route_path(path: str) -> str | None:
    match = NEXT_ROUTE.search(path) or NEXT_PAGES_API.search(path)
    if match is None:
        return None
    segments = []
    for segment in match.group(1).split("/"):
        if not segment or (segment.startswith("(") and segment.endswith(")")) or segment == "index":
            continue
        segments.append(re.sub(r"^\[+\.{0,3}(.+?)\]+$", r"{\1}", segment))
    return "/" + "/".join(segments)


def _object_literal(value: Node) -> Node | None:
    """The object literal a declaration assigns, also through `as const` and `satisfies T`."""
    while value.type in ("as_expression", "satisfies_expression", "parenthesized_expression"):
        if not value.named_children:
            return None
        value = value.named_children[0]
    return value if value.type == "object" else None


def _has_functions(obj: Node) -> bool:
    for child in obj.named_children:
        if child.type == "method_definition":
            return True
        if child.type == "pair":
            value = child.child_by_field_name("value")
            if value is not None and value.type in FUNCTION_NODES:
                return True
    return False


class _Extractor:
    def __init__(self, facts: FileFacts, source: bytes) -> None:
        self.facts = facts
        self.source = source
        self.scope: list[str] = []
        self.named: dict[int, tuple[str, str]] = {}  # function node id -> (qualname, display name)
        self.named_objects: set[int] = (
            set()
        )  # object literals assigned to a name: their functions are methods
        self.module_names: set[str] = set()
        self.exported: set[str] = set()
        self.axios: set[str] = set()
        self.express: set[str] = set()
        self.seen_symbols: set[str] = set()
        self.seen_calls: set[tuple[str | None, str, str]] = set()

    @property
    def caller(self) -> str | None:
        return self.scope[-1] if self.scope else None

    def _qualname(self, name: str) -> str:
        return f"{self.scope[-1]}.{name}" if self.scope else name

    def _symbol(self, name: str, kind: str, node: Node, signature: str, exported: bool = False) -> str:
        qualname = self._qualname(name)
        if qualname not in self.seen_symbols:
            self.seen_symbols.add(qualname)
            self.facts.symbols.append(
                Symbol(
                    name=name,
                    qualname=qualname,
                    kind=kind,
                    start_line=_line(node),
                    end_line=_end_line(node),
                    signature=signature,
                    exported=exported,
                    parent=self.caller,
                )
            )
        return qualname

    def _record(self, callee: str, line: int, kind: str = "call") -> None:
        key = (self.caller, callee, kind)
        if key not in self.seen_calls:
            self.seen_calls.add(key)
            self.facts.calls.append(Call(self.caller, callee, line, kind))

    # Module-level pre-pass: imports, bindings, exports, axios/express instances.
    def prepass(self, root: Node) -> None:
        for statement in root.named_children:
            exported = statement.type == "export_statement"
            target = statement.child_by_field_name("declaration") if exported else statement
            if statement.type == "import_statement":
                self._import(statement)
                continue
            if exported:
                self._export_statement(statement)
            if target is None:
                continue
            name_node = target.child_by_field_name("name")
            if name_node is not None:
                self.module_names.add(_text(name_node))
                if exported:
                    self.exported.add(_text(name_node))
            if target.type in ("lexical_declaration", "variable_declaration"):
                for declarator in target.named_children:
                    if declarator.type != "variable_declarator":
                        continue
                    name = _text(declarator.child_by_field_name("name"))
                    self.module_names.add(name)
                    if exported:
                        self.exported.add(name)
                    value = declarator.child_by_field_name("value")
                    callee = (
                        _dotted(value.child_by_field_name("function"))
                        if value is not None and value.type == "call_expression"
                        else None
                    )
                    if callee is not None:
                        if callee.split(".")[0] in self.axios and callee.endswith(".create"):
                            self.axios.add(name)
                        head = callee.split(".")[0]
                        is_router = callee == "Router" or callee.endswith(".Router")
                        if (
                            callee in self.express
                            or (head in self.express and is_router)
                            or callee == "express"
                        ):
                            self.express.add(name)

    def _import(self, node: Node) -> None:
        source = _string(node.child_by_field_name("source"))
        if source is None:
            return
        names: list[tuple[str, str]] = []
        alias = None
        clause = next((c for c in node.named_children if c.type == "import_clause"), None)
        for child in clause.named_children if clause is not None else ():
            if child.type == "identifier":
                names.append(("default", _text(child)))
            elif child.type == "namespace_import":
                alias = _text(child.named_children[-1]) if child.named_children else None
            elif child.type == "named_imports":
                for spec in child.named_children:
                    if spec.type == "import_specifier":
                        imported = _text(spec.child_by_field_name("name"))
                        local = _text(spec.child_by_field_name("alias")) or imported
                        names.append((imported, local))
        for _, local in names:
            self.module_names.add(local)
        if alias:
            self.module_names.add(alias)
        if source == "axios":
            self.axios.update(local for imported, local in names if imported == "default")
            if alias:
                self.axios.add(alias)
        if source == "express":
            self.express.update(local for imported, local in names if imported in ("default", "Router"))
        self.facts.imports.append(Import(source, _line(node), names=tuple(names), alias=alias))

    def _export_statement(self, node: Node) -> None:
        is_default = any(c.type == "default" for c in node.children)
        declaration = node.child_by_field_name("declaration")
        value = node.child_by_field_name("value")
        if is_default:
            named = declaration.child_by_field_name("name") if declaration is not None else None
            if named is not None:
                self.facts.exports_default = _text(named)
            elif value is not None and value.type == "identifier":
                self.facts.exports_default = _text(value)
        source = node.child_by_field_name("source")
        for clause in node.named_children:
            if clause.type != "export_clause":
                continue
            reexports: list[tuple[str, str]] = []
            for spec in clause.named_children:
                name = _text(spec.child_by_field_name("name"))
                alias = _text(spec.child_by_field_name("alias")) or name
                self.exported.add(alias)
                reexports.append((name, alias))
            if source is not None and (specifier := _string(source)):  # export { a } from "./x"
                self.facts.imports.append(Import(specifier, _line(node), names=tuple(reexports)))

    # Main walk
    def walk(self, node: Node) -> None:
        handler = getattr(self, f"_on_{node.type}", None)
        if handler is not None and handler(node):
            return  # the handler walked the children itself
        named = self.named.get(node.id)
        if named is not None:
            self.scope.append(named[0])
        for child in node.named_children:
            self.walk(child)
        if named is not None:
            self.scope.pop()

    def _walk_body(self, qualname: str, node: Node) -> None:
        self.scope.append(qualname)
        for child in node.named_children:
            if child.type not in ("identifier", "property_identifier"):  # the name itself
                self.walk(child)
        self.scope.pop()

    def _exported(self, node: Node, name: str) -> bool:
        return (not self.scope) and (
            name in self.exported or (node.parent is not None and node.parent.type == "export_statement")
        )

    def _on_function_declaration(self, node: Node) -> bool:
        name = _text(node.child_by_field_name("name"))
        qualname = self._symbol(name, "function", node, _signature(name, node), self._exported(node, name))
        self._walk_body(qualname, node)
        return True

    _on_generator_function_declaration = _on_function_declaration

    def _on_class_declaration(self, node: Node) -> bool:
        name = _text(node.child_by_field_name("name"))
        heritage = next((c for c in node.named_children if c.type == "class_heritage"), None)
        signature = f"class {name} {_text(heritage)}".strip()
        qualname = self._symbol(
            name, "class", node, " ".join(signature.split())[:MAX_SIGNATURE], self._exported(node, name)
        )
        if heritage is not None:
            for base in heritage.named_children:
                target = (
                    base.named_children[0] if base.type == "extends_clause" and base.named_children else None
                )
                if target is not None and (text := _dotted(target)):
                    self.scope.append(qualname)
                    self._record(text, _line(base), "inherit")
                    self.scope.pop()
        self._walk_body(qualname, node)
        return True

    _on_abstract_class_declaration = _on_class_declaration

    def _on_method_definition(self, node: Node) -> bool:
        name = _text(node.child_by_field_name("name"))
        qualname = self._symbol(name, "method", node, _signature(name, node))
        self._walk_body(qualname, node)
        return True

    def _on_interface_declaration(self, node: Node) -> bool:
        name = _text(node.child_by_field_name("name"))
        self._symbol(name, "type", node, f"interface {name}", self._exported(node, name))
        return True

    def _on_type_alias_declaration(self, node: Node) -> bool:
        name = _text(node.child_by_field_name("name"))
        self._symbol(name, "type", node, f"type {name}", self._exported(node, name))
        return True

    def _on_variable_declarator(self, node: Node) -> bool:
        name_node = node.child_by_field_name("name")
        value = node.child_by_field_name("value")
        if name_node is not None and name_node.type == "identifier" and value is not None:
            # const f = () => ..., const C = memo(() => ...), const f = function () {...}
            function = value if value.type in FUNCTION_NODES else None
            if function is None and value.type == "call_expression":
                args = value.child_by_field_name("arguments")
                function = next(
                    (a for a in (args.named_children if args else ()) if a.type in FUNCTION_NODES), None
                )
            if function is not None:
                name = _text(name_node)
                exported = self._exported(node.parent, name) if node.parent is not None else False
                qualname = self._symbol(name, "function", function, _signature(name, function), exported)
                # Span the whole declaration (`export const f = ...`) for citations.
                self.named[function.id] = (qualname, name)
            # const api = { get: (id) => ..., save() {...} }: the object is a namespace of functions.
            obj = _object_literal(value)
            if obj is not None and _has_functions(obj):
                name = _text(name_node)
                exported = self._exported(node.parent, name) if node.parent is not None else False
                qualname = self._symbol(name, "variable", node, f"const {name} = {{...}}", exported)
                self.named[obj.id] = (qualname, name)
                self.named_objects.add(obj.id)
        if value is not None:
            if value.type == "identifier" and _text(value) in self.module_names:
                self._record(_text(value), _line(value), "reference")
            else:
                self.walk(value)
        return True

    def _on_pair(self, node: Node) -> bool:
        """`key: () => ...` in a named object literal defines the method `object.key`."""
        key = node.child_by_field_name("key")
        value = node.child_by_field_name("value")
        parent = node.parent
        if (
            parent is not None
            and parent.id in self.named_objects
            and key is not None
            and key.type in ("property_identifier", "string", "identifier")
            and value is not None
            and value.type in FUNCTION_NODES
        ):
            name = _text(key).strip("\"'")
            qualname = self._symbol(name, "method", node, _signature(name, value))
            self.named[value.id] = (qualname, name)
        if value is not None:
            self.walk(value)
        return True

    def _on_call_expression(self, node: Node) -> bool:
        function = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        arguments = [a for a in (args.named_children if args is not None else ()) if a.type != "comment"]
        callee = _dotted(function)
        if callee is not None:
            self._record(callee, _line(node))
            self._special_call(node, callee, arguments)
        elif function is not None:
            self.walk(function)
        if args is not None:
            self.walk(args)
        return True

    def _on_new_expression(self, node: Node) -> bool:
        constructor = _dotted(node.child_by_field_name("constructor"))
        if constructor is not None:
            self._record(constructor, _line(node))
        args = node.child_by_field_name("arguments")
        if args is not None:
            self.walk(args)
        return True

    def _special_call(self, node: Node, callee: str, arguments: list[Node]) -> None:
        root, _, rest = callee.partition(".")
        verb = callee.rsplit(".", 1)[-1]
        first = arguments[0] if arguments else None
        url = _string(first)
        # Express: app.get("/path", handler)
        if (
            root in self.express
            and rest
            and verb.lower() in (*HTTP_METHODS, "all")
            and url is not None
            and len(arguments) >= 2
        ):
            method = "ANY" if verb == "all" else verb.upper()
            handler: str | None = None
            last = arguments[-1]
            if last.type in FUNCTION_NODES:
                handler = self._symbol(f"{method} {url}", "function", last, f"{method} {url} handler")
                self.named[last.id] = (handler, handler)
            elif last.type == "identifier":
                handler = _text(last)
            self.facts.routes.append(Route(method, url, handler, _line(node), root))
            return
        if root in self.express and verb == "listen":
            self.facts.entry_points.append(EntryPoint("server", _line(node), f"{callee}()"))
            return
        # Requests
        if callee == "fetch" and url is not None:
            options = arguments[1] if len(arguments) > 1 else None
            method = (_object_value(options, "method") or "GET").upper()
            self.facts.http_calls.append(HttpCall(self.caller, "fetch", method, url, _line(node)))
        elif root in self.axios and verb.lower() in HTTP_METHODS and url is not None:
            self.facts.http_calls.append(HttpCall(self.caller, "axios", verb.upper(), url, _line(node)))
        elif (
            url is not None
            and verb not in NOT_REQUESTS
            and url.lstrip("{}").startswith("/")
            and " " not in url
        ):
            options = arguments[1] if len(arguments) > 1 else None
            method = (_object_value(options, "method") or "GET").upper()
            self.facts.http_calls.append(HttpCall(self.caller, "wrapper", method, url, _line(node)))
        # Entry: createRoot(el).render(<App />), ReactDOM.render(...)
        if callee in (
            "createRoot",
            "ReactDOM.createRoot",
            "ReactDOM.render",
            "hydrateRoot",
            "ReactDOM.hydrateRoot",
        ):
            self.facts.entry_points.append(EntryPoint("dom_render", _line(node), f"{callee}()"))

    def _jsx(self, node: Node) -> bool:
        name = _dotted(node.child_by_field_name("name"))
        if name and name[0].isupper():
            self._record(name, _line(node), "render")
        for child in node.named_children:
            if child.type != "identifier" and child.type != "member_expression":
                self.walk(child)
        return True

    _on_jsx_opening_element = _jsx
    _on_jsx_self_closing_element = _jsx

    def _on_member_expression(self, node: Node) -> bool:
        text = _dotted(node)
        if text is not None:
            if text.startswith(("process.env.", "import.meta.env.")):
                self.facts.env_reads.append(EnvRead(self.caller, text.rsplit(".", 1)[-1], _line(node)))
                return True
            if text.split(".")[0] in self.module_names:
                self._record(text, _line(node), "reference")
                return True
        return False

    def _on_subscript_expression(self, node: Node) -> bool:
        obj = _dotted(node.child_by_field_name("object"))
        index = _string(node.child_by_field_name("index"))
        if obj in ("process.env", "import.meta.env") and index:
            self.facts.env_reads.append(EnvRead(self.caller, index, _line(node)))
            return True
        return False

    def _on_identifier(self, node: Node) -> bool:
        parent = node.parent
        is_key = parent is not None and parent.type == "pair" and parent.child_by_field_name("key") == node
        if (
            parent is not None
            and parent.type in REFERENCE_PARENTS
            and _text(node) in self.module_names
            and not is_key
        ):
            self._record(_text(node), _line(node), "reference")
        return True

    def _on_shorthand_property_identifier(self, node: Node) -> bool:
        if _text(node) in self.module_names:
            self._record(_text(node), _line(node), "reference")
        return True

    def _on_import_statement(self, node: Node) -> bool:
        return True  # handled in the pre-pass


def ts_facts(path: str, source: str) -> FileFacts:
    language = "typescript" if _grammar(path) in ("ts", "tsx") else "javascript"
    facts = FileFacts(path=path, language=language)
    raw = source.encode("utf-8")
    tree = _parser(_grammar(path)).parse(raw)
    extractor = _Extractor(facts, raw)
    extractor.prepass(tree.root_node)
    extractor.walk(tree.root_node)
    if tree.root_node.has_error:
        # Tree-sitter recovers from syntax errors; facts from the valid parts are still kept.
        facts.error = "Parsed with syntax errors; some definitions may be missing."

    # Next.js: app/**/route.ts exports GET/POST...; pages/api/** default-exports a handler.
    route_path = _next_route_path(path)
    if route_path is not None:
        top = {s.name for s in facts.symbols if s.parent is None}
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            if method in top:
                facts.routes.append(
                    Route(
                        method,
                        route_path,
                        method,
                        next(s.start_line for s in facts.symbols if s.name == method),
                        None,
                    )
                )
        if "/pages/" in f"/{path}" and facts.exports_default:
            facts.routes.append(Route("ANY", route_path, facts.exports_default, 1, None))
    elif NEXT_PAGE.search(path):
        facts.entry_points.append(EntryPoint("next_page", 1, path.rsplit("/", 1)[-1]))
    return facts
