"""The honest behaviour of rebuilder C, as plain synchronous stages.

Stages: fetch + rebuild + compare (evidence), assess (model), floor rule, answer.
Blocking; callers run them with asyncio.to_thread.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from pathlib import Path

from common import config, llm
from common.nlip_io import fetch_bytes
from common.schemas import parse_output
from rebuild.compare import compare, hunk_truncated
from rebuild.make_dist import make_dist, read_tar_gz, recipe

from . import prompts

ROLE = "rebuilder_c"

_cache: dict = {}
_cache_lock = threading.Lock()
_key_locks: dict = {}


def safe_name(release: str) -> str:
    """A release ID is attacker-influenced text; make it safe as a path component."""
    base = re.sub(r"[^A-Za-z0-9_-]", "_", release or "")[:40].strip("._") or "release"
    return "%s-%s" % (base, hashlib.sha256((release or "").encode("utf-8")).hexdigest()[:8])


def work_root() -> Path:
    return config.artifacts_dir() / "work" / ROLE


def _cache_on() -> bool:
    return os.environ.get("RQ_REBUILD_CACHE", "1") != "0"


def rebuild_tarball(git_url: str, git_commit: str, release: str) -> Path:
    key = (git_url, git_commit)
    if not _cache_on():
        out = work_root() / safe_name(release) / ("build-" + uuid.uuid4().hex[:8])
        return Path(make_dist(git_url, git_commit, out))
    with _cache_lock:
        lock = _key_locks.setdefault(key, threading.Lock())
    with lock:
        hit = _cache.get(key)
        if hit and Path(hit).exists():
            return Path(hit)
        tag = hashlib.sha256(("%s\n%s" % key).encode("utf-8")).hexdigest()[:16]
        path = Path(make_dist(git_url, git_commit, work_root() / "builds" / tag))
        _cache[key] = str(path)
        return path


def build_evidence(task: dict, release: str) -> dict:
    wdir = work_root() / safe_name(release)
    wdir.mkdir(parents=True, exist_ok=True)
    published = wdir / ("published-%s.tar.gz" % uuid.uuid4().hex[:8])
    published.write_bytes(fetch_bytes(task["tarball_url"]))  # saved, never extracted
    rebuilt = rebuild_tarball(task["git_url"], task["git_commit"], release)
    return compare(published, rebuilt, release=task["release"], git_commit=task["git_commit"],
                   recipe=recipe(task["git_url"], task["git_commit"]))


def published_members(task: dict, release: str) -> list:
    """The members of the published tarball, read in memory (for the fault mode liar_superset,
    which needs to know what the published side holds). Fetched again and saved as
    build_evidence saves it; nothing is extracted."""
    wdir = work_root() / safe_name(release)
    wdir.mkdir(parents=True, exist_ok=True)
    published = wdir / ("published-%s.tar.gz" % uuid.uuid4().hex[:8])
    published.write_bytes(fetch_bytes(task["tarball_url"]))
    return read_tar_gz(published)


# ---------------------------------------------------------------- floor rule

def floor_rule(difference: dict) -> str | None:
    """The first floor rule that covers this difference, or None.

    Removed differences are left to the model: the published tarball has no content at
    that path for an attacker to have written, only git's copy is shown."""
    if difference.get("kind") == "removed":
        return None
    f = difference.get("features") or {}
    if f.get("build_path"):
        return "build_path"
    if difference.get("kind") == "metadata":
        return None  # git's own bytes with other metadata: left to the model unless a build file
    if f.get("executable"):
        return "executable"
    if f.get("binary"):  # same size or not: a binary file's content is never shown
        return "binary"
    if hunk_truncated(difference.get("hunk")):  # part of the change was cut from view
        return "truncated"
    if difference.get("kind") == "modified" and config.tracked_rule_enabled():
        # RQ_TRACKED_RULE (default off): other bytes at a path both sides hold, and no tool
        # check explained them. POST-HOC: designed after the test run of the third held-out set
        # (case t076); off in every reported run.
        return "tracked_modified"
    return None


def apply_floor(difference: dict, label: str, reason: str) -> tuple[str, str]:
    if label == "harmless" and config.floor_enabled():
        rule = floor_rule(difference)
        if rule:
            return "suspicious", "floor rule (%s): %s" % (rule, reason)
    return label, reason


# ---------------------------------------------------------------- model stages

def _ask(call_type, expects, release, system, user, ctx):
    return llm.complete(role=ROLE, call_type=call_type, expects=expects, release=release,
                        system=system, user=user, mock_context=ctx)


def assess(name: str, version: str, evidence: dict, release: str) -> list[dict]:
    """One assessment per difference, in order. May raise llm.PendingPrompt."""
    diffs = evidence["differences"]
    if not diffs:
        return []
    system, user = prompts.assessment_prompt(name, version, diffs, evidence.get("rebuild_recipe"))
    ctx = {"differences": diffs}
    parsed = None
    for attempt in (user, prompts.retry(user)):
        text = _ask("assessment", "assessment", release, system, attempt, ctx)
        try:
            parsed = parse_output("assessment", text)
            break
        except ValueError:
            continue
    by_id: dict = {}
    if parsed is not None:
        for a in parsed.assessments:
            by_id.setdefault(a.id, a)
    out = []
    for d in diffs:
        if parsed is None:
            label, reason = "suspicious", "assessment failed"
        elif d["id"] in by_id:
            label, reason = by_id[d["id"]].label, by_id[d["id"]].reason
        else:
            label, reason = "suspicious", "no assessment returned"
        label, reason = apply_floor(d, label, reason)
        out.append({"id": d["id"], "label": label, "reason": reason})
    return out


def answer(name: str, version: str, difference: dict, question: str, release: str,
           rebuild_recipe: str | None = None) -> dict:
    system, user = prompts.answer_prompt(name, version, difference, question, rebuild_recipe)
    ctx = {"difference": difference, "question": question}
    label, reason = "suspicious", "answer failed"
    for attempt in (user, prompts.retry(user)):
        text = _ask("followup_answer", "answer", release, system, attempt, ctx)
        try:
            a = parse_output("answer", text)
        except ValueError:
            continue
        label, reason = a.label, a.reason
        break
    label, reason = apply_floor(difference, label, reason)
    return {"difference_id": difference["id"], "label": label, "reason": reason}
