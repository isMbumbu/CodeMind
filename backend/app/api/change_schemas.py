"""Request and response models of change analysis (pull requests and commit ranges)."""

import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.api.code_schemas import CoveringTestOut, EvidenceOut, ImpactNodeOut, NodeOut

REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


class ChangeRequest(BaseModel):
    """A pull request number, or two commits, branches or tags to compare (base...head)."""

    pull_request: int | None = Field(default=None, ge=1, le=10_000_000)
    base: str | None = Field(default=None, max_length=200)
    head: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _one_kind(self) -> "ChangeRequest":
        refs = (self.base, self.head)
        if self.pull_request is not None:
            if any(refs):
                raise ValueError("Give a pull request number, or base and head, not both.")
            return self
        if not all(refs):
            raise ValueError("Give a pull request number, or both base and head.")
        for ref in refs:
            assert ref is not None
            if not REF.match(ref) or ".." in ref:
                raise ValueError(f"Not a commit, branch or tag name: {ref!r}")
        return self


RiskLevel = Literal["high", "medium", "low"]


class ChangedFileOut(BaseModel):
    path: str
    status: Literal["added", "modified", "removed", "renamed"]
    previous_path: str | None
    additions: int
    deletions: int
    analysed: bool = Field(description="Definitions were extracted from it (a language CodeMind analyses)")
    test: bool


class ChangedSymbolOut(BaseModel):
    node: NodeOut = Field(description="At head; at base for removed definitions")
    change: Literal["added", "modified", "removed"]
    lines_changed: int
    signature_before: str | None
    signature_after: str | None
    signature_changed: bool
    dependents: int = Field(description="Definitions and files that depend on it, up to three steps away")
    direct_dependents: list[ImpactNodeOut]
    routes: list[str] = Field(description="Keys of API routes whose handler is it or depends on it")
    tests: list[CoveringTestOut]
    covered: bool = Field(description="Some test reaches it: directly, through callers, routes or imports")
    stale_callers: list[ImpactNodeOut] = Field(
        description="Direct dependents in files this change does not touch (removed or re-signed definitions)"
    )


class RouteChangeOut(BaseModel):
    key: str
    method: str
    path: str
    file: str
    line: int
    change: Literal["added", "removed", "handler_changed", "reaches_changed"]
    via: str | None
    callers: list[ImpactNodeOut]


class RiskOut(BaseModel):
    level: RiskLevel
    kind: str
    message: str
    nodes: list[NodeOut]
    evidence: list[EvidenceOut]


class EnvVarOut(BaseModel):
    name: str
    evidence: EvidenceOut


class ChangeReportOut(BaseModel):
    kind: Literal["pull_request", "compare"]
    number: int | None
    title: str | None
    url: str
    base_sha: str = Field(description="The merge base the diff is relative to")
    head_sha: str
    indexed_sha: str | None = Field(description="The indexed commit files outside the change are read at")
    level: RiskLevel | None = Field(description="The highest risk found; null when no rule matched")
    additions: int
    deletions: int
    files: list[ChangedFileOut]
    symbols: list[ChangedSymbolOut]
    module_changes: dict[str, int] = Field(description="Changed lines outside any definition, per file")
    routes: list[RouteChangeOut]
    frontend_callers: list[ImpactNodeOut]
    dependents: list[ImpactNodeOut]
    tests_changed: list[str]
    untested: list[str] = Field(
        description="Keys of changed code no test reaches (not tests, types or migrations)"
    )
    new_env: list[EnvVarOut]
    risks: list[RiskOut]
    notes: list[str]
    markdown: str = Field(description="The report as Markdown with links to the cited lines")
