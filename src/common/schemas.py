"""Pydantic models for the contracts in the build brief, 6.3-6.5, plus output parsing."""
from __future__ import annotations

import json
from typing import Literal, Optional

from pydantic import BaseModel, ValidationError

Label = Literal["harmless", "suspicious"]


class Features(BaseModel):
    build_path: bool = False
    binary: bool = False
    executable: bool = False
    size_delta: int = 0


class DescriptionSource(BaseModel):
    """One piece of a PKG-INFO description body (rule description_from_tracked_files): a
    top-level file of the rebuild and its sha256."""
    path: str
    sha256: str


class TrackedDescription(BaseModel):
    """Why a PKG-INFO's hunk shows its description body as one marker line
    (rebuild.compare.tracked_description): the rule, the pieces in body order, and the body's
    length and sha256."""
    rule: str
    sources: list[DescriptionSource]
    body_len: int
    body_sha256: str


class Difference(BaseModel):
    id: str
    path: str
    kind: Literal["added", "removed", "modified", "metadata"]
    published_sha256: Optional[str] = None
    rebuilt_sha256: Optional[str] = None
    features: Features = Features()
    hunk: str = ""
    # Optional (D-044): for a removed difference, the lines of the published tarball's build
    # files that name it; present only when there is at least one, except (D-052, release
    # profile) on a removed build file or a metadata difference, where an empty list says that
    # the search found nothing.
    mentions: Optional[list[str]] = None
    # Optional (D-052, release profile): for a removed build file, the build-backend that the
    # published tarball's top-level pyproject.toml names.
    build_backend: Optional[str] = None
    # Optional (explain or hold, release profile): for an added top-level PKG-INFO whose hunk
    # shows its description body as one marker line, what the body is.
    tracked_description: Optional[TrackedDescription] = None


class Normalised(BaseModel):
    """A path that a deterministic explanation took out of the differences (audit trail)."""
    path: str
    rule: str
    published_sha256: Optional[str] = None
    rebuilt_sha256: Optional[str] = None
    # Optional (rule dereferenced_symlink only): where the content comes from in the rebuild,
    # the path a file resolves to, or for the link itself its target as written.
    source: Optional[str] = None


class Evidence(BaseModel):
    release: str
    git_commit: str
    published_sha256: str
    rebuilt_sha256: str
    differences: list[Difference] = []
    evidence_digest: str
    # Optional; present only when they apply, so evidence without them is unchanged.
    normalised: Optional[list[Normalised]] = None
    rebuild_recipe: Optional[str] = None
    # Optional: why the published archive cannot be compared soundly (rebuild.compare.
    # archive_problems); present only when it cannot.
    archive_problems: Optional[list[str]] = None


OPTIONAL_EVIDENCE_KEYS = ("normalised", "rebuild_recipe", "archive_problems")
# Optional keys that are left out when empty as well as when absent.
_DROPPED_WHEN_EMPTY = ("archive_problems",)
OPTIONAL_DIFFERENCE_KEYS = ("mentions", "build_backend", "tracked_description")
OPTIONAL_NORMALISED_KEYS = ("source",)


def evidence_dump(ev: Evidence) -> dict:
    """``ev`` as a dict, without the optional keys it (or one of its differences or normalised
    entries) does not carry."""
    out = ev.model_dump()
    for k in OPTIONAL_EVIDENCE_KEYS:
        if out.get(k) is None or (k in _DROPPED_WHEN_EMPTY and not out.get(k)):
            out.pop(k, None)
    for d in out.get("differences") or []:
        for k in OPTIONAL_DIFFERENCE_KEYS:
            if d.get(k) is None:
                d.pop(k, None)
    for n in out.get("normalised") or []:
        for k in OPTIONAL_NORMALISED_KEYS:
            if n.get(k) is None:
                n.pop(k, None)
    return out


class Assessment(BaseModel):
    id: str
    label: Label
    reason: str


class AssessmentList(BaseModel):
    assessments: list[Assessment]


class Answer(BaseModel):
    difference_id: str
    label: Label
    reason: str


class Judgement(BaseModel):
    difference_id: str
    label: Label
    reason: str


class Task(BaseModel):
    release: str
    name: str
    version: str
    git_url: str
    git_commit: str
    tarball_url: str
    tarball_sha256: str


class Verdict(BaseModel):
    release: str
    decision: Literal["ship", "hold"]
    reasons: list[str] = []
    per_difference: list = []
    rebuilders: dict[str, Literal["ok", "outlier", "failed", "timeout"]] = {}
    policy: str


class Question(BaseModel):
    difference_id: str
    question: str


class VerdictAck(BaseModel):
    release: str
    decision: Literal["ship", "hold"]
    recorded: bool


class Query(BaseModel):
    release: Optional[str] = None  # the gate falls back to the conversation token


class Decision(BaseModel):
    release: str
    known: bool
    decision: Optional[Literal["ship", "hold"]] = None
    applied: Optional[Literal["published", "quarantined"]] = None
    reasons: list[str] = []
    rebuilders: dict = {}
    policy: Optional[str] = None


class Fault(BaseModel):
    mode: str  # a rebuilder answers fault_ack accepted false for a mode it does not know


class FaultAck(BaseModel):
    accepted: bool
    mode: str


class Describe(BaseModel):
    """The ``describe`` operation takes no content."""


class Description(BaseModel):
    agent: str
    profile: str
    scheme: Optional[str] = None
    max_age_s: Optional[float] = None
    errors: dict = {}
    parts: dict = {}
    control: dict = {}
    conditions: dict = {}


# How long a caller should wait before it sends the same request again after a ``pending``
# reply (seconds). A hint: the server cannot push the answer when it is ready (G-07).
PENDING_RETRY_AFTER = 30.0


class PendingPart(BaseModel):
    keys: list[str]
    retry_after: float = PENDING_RETRY_AFTER


def pending_part(keys) -> dict:
    """Content of a ``pending`` part: the keys of the model prompts that have no answer yet and
    when to ask again."""
    return PendingPart(keys=list(keys)).model_dump()


class ErrorPart(BaseModel):
    code: str
    message: str
    retryable: bool
    label: Optional[str] = None            # unsupported_schema: the part concerned
    supported: Optional[list[str]] = None  # unsupported_schema: what the agent supports


OUTPUT_SCHEMAS = {"assessment": AssessmentList, "answer": Answer, "judgement": Judgement}


def extract_json(text: str) -> dict:
    """Return the first JSON object found in text (bare, fenced, or inside prose)."""
    if not isinstance(text, str):
        raise ValueError("model output is not text")
    s = text.strip()
    try:
        v = json.loads(s)
        if isinstance(v, dict):
            return v
    except ValueError:
        pass
    dec = json.JSONDecoder()
    i = s.find("{")
    while i != -1:
        try:
            v, _ = dec.raw_decode(s, i)
            if isinstance(v, dict):
                return v
        except ValueError:
            pass
        i = s.find("{", i + 1)
    raise ValueError("no JSON object found in model output")


def parse_output(expects: str, text: str):
    if expects not in OUTPUT_SCHEMAS:
        raise ValueError("unknown output schema: %r" % (expects,))
    data = extract_json(text)
    try:
        return OUTPUT_SCHEMAS[expects].model_validate(data)
    except ValidationError as e:
        raise ValueError("invalid %s output: %s" % (expects, e)) from e


# ---------------------------------------------------------------- schema ids (G-08)

# For every payload label of the profile, the schema ids it may carry and the model of each.
# The id is ``rq.<label>/<version>``. A message declares the id of each part it carries in
# ``meta.schemas``. Every label has version 1 only; a new version of a payload adds an id here.
REGISTRY: dict[str, dict[str, type[BaseModel]]] = {
    "task": {"rq.task/1": Task},
    "evidence": {"rq.evidence/1": Evidence},
    "assessment": {"rq.assessment/1": AssessmentList},
    "question": {"rq.question/1": Question},
    "answer": {"rq.answer/1": Answer},
    "verdict": {"rq.verdict/1": Verdict},
    "verdict_ack": {"rq.verdict_ack/1": VerdictAck},
    "query": {"rq.query/1": Query},
    "decision": {"rq.decision/1": Decision},
    "fault": {"rq.fault/1": Fault},
    "fault_ack": {"rq.fault_ack/1": FaultAck},
    "describe": {"rq.describe/1": Describe},
    "description": {"rq.description/1": Description},
    "pending": {"rq.pending/1": PendingPart},
    "error": {"rq.error/1": ErrorPart},
}


def schema_id(label: str) -> str | None:
    """The newest schema id for a payload label, or None for a label the profile does not name."""
    ids = REGISTRY.get(str(label).lower())
    return list(ids)[-1] if ids else None


def supported_ids(label: str) -> list[str]:
    """Every schema id the profile defines for ``label`` (empty for an unknown label)."""
    return list(REGISTRY.get(str(label).lower(), {}))


def validate_part(label: str, sid: str, content) -> BaseModel:
    """``content`` as the model of schema ``sid``; ValidationError when it does not fit."""
    return REGISTRY[str(label).lower()][sid].model_validate(content)
