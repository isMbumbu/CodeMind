"""Response models of the code-intelligence endpoints (graph, impact, trace)."""

from typing import Literal

from pydantic import BaseModel, Field

Confidence = Literal["confirmed", "inferred"]
NodeType = Literal["file", "symbol", "route", "external", "env"]


class NodeOut(BaseModel):
    key: str = Field(
        description="file:<path>, sym:<path>#<qualname>, route:<METHOD> <path>, ext:<name>, env:<NAME>"
    )
    type: NodeType
    name: str
    kind: str | None = Field(default=None, description="function, method, class, model... for definitions")
    path: str | None = None
    line: int | None = None
    end_line: int | None = None
    signature: str | None = None
    test: bool = False


class EvidenceOut(BaseModel):
    path: str
    line: int
    kind: str = Field(description="The relationship: calls, imports, handles, http_request...")
    detail: str | None = None


class ImpactNodeOut(BaseModel):
    node: NodeOut
    depth: int
    confidence: Confidence
    via: str = Field(description="The node this one depends on, one step closer to the target")
    evidence: EvidenceOut


class CoveringTestOut(BaseModel):
    test_file: str
    covers: NodeOut = Field(description="The definition the test calls, or the route it requests")
    direct: bool
    evidence: EvidenceOut
    confidence: Confidence


class SideEffectOut(BaseModel):
    node: NodeOut
    evidence: EvidenceOut


class ImpactOut(BaseModel):
    target: NodeOut
    contains: int = Field(description="Definitions inside the target (a file's or class's members)")
    dependents: list[ImpactNodeOut]
    routes: list[ImpactNodeOut]
    frontend_callers: list[ImpactNodeOut]
    tests: list[CoveringTestOut]
    untested_dependents: list[NodeOut]
    side_effects: list[SideEffectOut]
    entry_points: list[str]
    truncated: bool
    commit_sha: str | None


class TraceNodeOut(BaseModel):
    node: NodeOut
    confidence: Confidence
    evidence: EvidenceOut | None
    repeated: bool
    children: list["TraceNodeOut"]


class TraceOut(BaseModel):
    root: TraceNodeOut
    truncated: bool
    commit_sha: str | None


class FindingOut(BaseModel):
    kind: Literal["cycle", "unused", "untested", "unmatched_request", "parse_error"]
    confidence: Confidence
    message: str
    nodes: list[NodeOut]
    path: str | None
    line: int | None


class RouteOut(BaseModel):
    key: str
    method: str
    path: str
    file: str
    line: int
    handler: NodeOut | None
    callers: int = Field(description="Frontend functions matched to this route (inferred)")
    tested: bool = Field(description="A test requests this route (matched by URL)")


class GraphSummaryOut(BaseModel):
    analyzer_version: str
    commit_sha: str | None
    files_analyzed: int
    files_total: int
    symbols: int
    symbol_kinds: dict[str, int] = Field(
        default_factory=dict,
        description="Definitions of each kind (function, method, class, model...), largest first",
    )
    edges: dict[str, int] = Field(description="Number of relationships of each kind")
    inferred_edges: int
    routes: list[RouteOut]
    entry_points: list[NodeOut]
    findings: list[FindingOut]
    external_services: list[str]
    env_vars: list[str]
    imports: list[tuple[str, str]] = Field(
        description="File-level imports between non-test files [importer, imported], for module views"
    )
