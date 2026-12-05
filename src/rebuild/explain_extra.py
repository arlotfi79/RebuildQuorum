"""Two explanations of a difference between a published sdist and a rebuild from git.

Every function here fails closed: it returns ``False`` or ``None`` on anything unexpected and
never raises. Standard library only.

- ``static_version_only``: the published ``pyproject.toml`` is the git one with ``project.version``
  written in as a static value and ``version`` taken out of ``project.dynamic``, and nothing else
  differs as data (rule ``pyproject_static_version``).
- ``description_pieces``, ``description_marker``, ``parse_description_marker``: the description
  body of a published ``PKG-INFO`` is the whole contents of 1 to 4 top-level files of the rebuild
  with a few line feeds in between (rule ``description_from_tracked_files``).
"""
from __future__ import annotations

import datetime
import hashlib
import math
import re
import tomllib

STATIC_VERSION_RULE = "pyproject_static_version"
DESCRIPTION_RULE = "description_from_tracked_files"
VERSION_PATTERN = r"^[0-9]+(\.[0-9]+)*((a|b|rc)[0-9]+)?(\.post[0-9]+)?(\.dev[0-9]+)?$"
DESCRIPTION_MIN_PIECE = 256
DESCRIPTION_MAX_PIECES = 4
DESCRIPTION_MAX_NEWLINES = 2
# Upper bound on the pieces tried by the search in ``description_pieces``; past it the answer is
# None (identical files under many names could otherwise multiply the work).
SEARCH_STEP_LIMIT = 5000

_SHA256_HEX = r"[0-9a-f]{64}"
# The marker is a line of the hunk that file content cannot produce: in an added-file hunk every
# content line starts with "+" (the comparison writes a missing final newline as the content line
# "\ No newline at end of file", so it gets a "+" too), and this one starts with a backslash and
# a space, as diff's own "\ No newline at end of file" line does.
MARKER_LEAD = "\\ "
_MARKER_PREFIX = MARKER_LEAD + "[description not shown: "
_MARKER_SUFFIX = " of the rebuild; rule " + DESCRIPTION_RULE + "]"
_MARKER_RE = re.compile(
    re.escape(MARKER_LEAD) + r"\[description not shown: ([0-9]+) bytes, sha256 (" + _SHA256_HEX + r"), "
    r"checked to be the whole contents of (.+) of the rebuild; rule "
    + re.escape(DESCRIPTION_RULE) + r"\]",
    re.DOTALL,
)
_SOURCE_RE = re.compile(r"(.+) \(sha256 (" + _SHA256_HEX + r")\)", re.DOTALL)


def same_data(a: object, b: object) -> bool:
    """True when two parsed TOML values are equal and of exactly the same types at every node.

    ``True`` is not ``1`` and ``1`` is not ``1.0``. Dicts need the same keys, lists the same
    length and order. A float NaN equals nothing, and ``0.0`` is not ``-0.0``. Dates, times and
    datetimes are compared with ``==`` after the type check; two datetimes must both have a
    ``tzinfo`` or both lack one, with the same UTC offset. Any other type is not equal.
    """
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():  # type: ignore[union-attr]
            return False
        return all(same_data(a[k], b[k]) for k in a)  # type: ignore[index]
    if isinstance(a, list):
        if len(a) != len(b):  # type: ignore[arg-type]
            return False
        return all(same_data(x, y) for x, y in zip(a, b))  # type: ignore[arg-type]
    if isinstance(a, (str, bool, int)):
        return bool(a == b)
    if isinstance(a, float):
        if math.isnan(a) or math.isnan(b):  # type: ignore[arg-type]
            return False
        same_sign = math.copysign(1.0, a) == math.copysign(1.0, b)  # type: ignore[arg-type]
        return bool(a == b and same_sign)
    if isinstance(a, datetime.datetime):
        if (a.tzinfo is None) != (b.tzinfo is None):  # type: ignore[attr-defined]
            return False
        if a.utcoffset() != b.utcoffset():  # type: ignore[attr-defined]
            return False
        return bool(a == b)
    if isinstance(a, (datetime.date, datetime.time)):
        return bool(a == b)
    return False


def _load_toml(raw: object) -> dict | None:
    if not isinstance(raw, bytes):
        return None
    try:
        doc = tomllib.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return doc if isinstance(doc, dict) else None


def _string_list(value: object) -> list[str] | None:
    if isinstance(value, list) and all(type(x) is str for x in value):
        return value
    return None


def static_version_only(pub: bytes, reb: bytes, prefix: str) -> bool:
    """True only when the published ``pyproject.toml`` is git's with a static version written in.

    ``pub`` is the published file, ``reb`` the one from git and ``prefix`` the archive's top-level
    directory name (``fastapi-0.164.0``). All of these must hold, and nothing else is tolerated:

    - both files are strict UTF-8 and parse as TOML;
    - git's ``project`` is a table with no ``version`` and a ``dynamic`` list of strings that has
      ``"version"`` exactly once;
    - the published ``project`` is a table whose ``version`` is a string V that fully matches
      ``VERSION_PATTERN`` (a trailing newline does not), and ``prefix`` is some text, then ``-``,
      then V;
    - the published ``dynamic`` is git's list with ``"version"`` removed, in the same order, or is
      absent when that list is empty;
    - with ``version`` and ``dynamic`` removed from both ``project`` tables, the two documents are
      equal under ``same_data`` (types and list order count, key order does not).

    Whether the two files differ as bytes is not asked here.
    """
    try:
        return _static_version_only(pub, reb, prefix)
    except Exception:
        return False


def _static_version_only(pub: bytes, reb: bytes, prefix: str) -> bool:
    if not isinstance(prefix, str):
        return False
    pub_doc = _load_toml(pub)
    reb_doc = _load_toml(reb)
    if pub_doc is None or reb_doc is None:
        return False
    pub_project = pub_doc.get("project")
    reb_project = reb_doc.get("project")
    if not isinstance(pub_project, dict) or not isinstance(reb_project, dict):
        return False
    if "version" in reb_project:
        return False
    git_dynamic = _string_list(reb_project.get("dynamic"))
    if git_dynamic is None or git_dynamic.count("version") != 1:
        return False
    version = pub_project.get("version")
    if type(version) is not str or re.fullmatch(VERSION_PATTERN, version) is None:
        return False
    suffix = "-" + version
    if not prefix.endswith(suffix) or len(prefix) <= len(suffix):
        return False
    reduced = [x for x in git_dynamic if x != "version"]
    if "dynamic" in pub_project:
        pub_dynamic = _string_list(pub_project["dynamic"])
        if pub_dynamic is None or pub_dynamic != reduced:
            return False
    elif reduced:
        return False
    pub_rest = {k: v for k, v in pub_project.items() if k not in ("version", "dynamic")}
    reb_rest = {k: v for k, v in reb_project.items() if k not in ("version", "dynamic")}
    pub_whole = dict(pub_doc)
    reb_whole = dict(reb_doc)
    pub_whole["project"] = pub_rest
    reb_whole["project"] = reb_rest
    return same_data(pub_whole, reb_whole)


def _usable_path(name: object) -> bool:
    """A path the marker can carry without ambiguity: non-empty, printable, and free of ``, ``,
     `` (sha256 ``, ``)`` and line breaks."""
    return (
        type(name) is str
        and name != ""
        and name.isprintable()
        and ", " not in name
        and " (sha256 " not in name
        and ")" not in name
    )


def description_pieces(pkg_info: bytes, top_files: dict[str, bytes]) -> dict | None:
    """Split a published ``PKG-INFO`` into its head and a body made of whole files of the rebuild.

    ``pkg_info`` is the published file, ``top_files`` maps each top-level regular file name of
    the rebuild to its bytes. The answer is None unless all of this holds:

    - ``pkg_info`` is strict UTF-8 with no NUL and no CR, and has a ``\\n\\n``; the head (before
      the first one) is not empty;
    - the body (after it) is, from its first byte to its last, 1 to ``DESCRIPTION_MAX_PIECES``
      pieces, each the whole bytes of one entry of ``top_files`` of at least
      ``DESCRIPTION_MIN_PIECE`` bytes, no entry used twice, with 0 to ``DESCRIPTION_MAX_NEWLINES``
      line feeds after each piece and nothing else.

    The search backtracks over every candidate (one file may be a prefix of another, and a piece
    may end in line feeds). Of several decompositions the one with the smallest tuple of names
    is returned. If the search would take more than ``SEARCH_STEP_LIMIT`` steps the answer is
    None.

    A path that is empty, not printable, or contains ``, ``, `` (sha256 `` or ``)`` (or a line
    break) cannot be a source, so that the marker stays unambiguous: a body that needs such a
    file gives None.

    The result is ``{"head": bytes, "body_len": int, "body_sha256": hex, "sources": [{"path",
    "sha256"}, ...]}`` with the sources in body order; ``head`` is the published bytes before
    the first ``\\n\\n``, unchanged.
    """
    try:
        return _description_pieces(pkg_info, top_files)
    except Exception:
        return None


def _description_pieces(pkg_info: bytes, top_files: dict[str, bytes]) -> dict | None:
    if not isinstance(pkg_info, bytes) or not isinstance(top_files, dict):
        return None
    if b"\x00" in pkg_info or b"\r" in pkg_info:
        return None
    try:
        pkg_info.decode("utf-8")
    except UnicodeDecodeError:
        return None
    cut = pkg_info.find(b"\n\n")
    if cut <= 0:
        return None
    head = pkg_info[:cut]
    body = pkg_info[cut + 2:]
    candidates: list[tuple[str, bytes]] = []
    for name in sorted(n for n in top_files if type(n) is str):
        content = top_files[name]
        if type(content) is not bytes or len(content) < DESCRIPTION_MIN_PIECE:
            continue
        if not _usable_path(name):
            continue
        candidates.append((name, content))
    steps = 0
    best: list[tuple[str, ...]] = []

    def search(offset: int, chosen: tuple[str, ...]) -> bool:
        nonlocal steps
        for name, content in candidates:
            if name in chosen or not body.startswith(content, offset):
                continue
            steps += 1
            if steps > SEARCH_STEP_LIMIT:
                return False
            end = offset + len(content)
            used = chosen + (name,)
            for newlines in range(DESCRIPTION_MAX_NEWLINES + 1):
                nxt = end + newlines
                if nxt > len(body) or body[end:nxt] != b"\n" * newlines:
                    break
                if nxt == len(body):
                    best.append(used)
                elif len(used) < DESCRIPTION_MAX_PIECES:
                    if not search(nxt, used):
                        return False
        return True

    if not body or not search(0, ()):
        return None
    if not best:
        return None
    names = min(best)
    return {
        "head": head,
        "body_len": len(body),
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "sources": [
            {"path": n, "sha256": hashlib.sha256(top_files[n]).hexdigest()} for n in names
        ],
    }


def description_marker(pieces: dict) -> str:
    """The one line (no line feed) that stands in for the description body in a hunk.

    ``\\ [description not shown: <body_len> bytes, sha256 <body_sha256>, checked to be the whole
    contents of <path1> (sha256 <sha1>), <path2> (sha256 <sha2>) of the rebuild; rule
    description_from_tracked_files]``. It starts with ``MARKER_LEAD`` (a backslash and a space),
    which no content line of an added-file hunk does, so a file cannot carry a line that reads as
    this marker; ``rebuild.compare.description_hunk`` puts it after the diff of the head.
    ``pieces`` is what ``description_pieces`` returned; only ``body_len``, ``body_sha256`` and
    ``sources`` are used. Paths that contain ``, ``,
    `` (sha256 ``, ``)``, a line break or a non-printable character never get here, because
    ``description_pieces`` refuses them.
    """
    listed = ", ".join(
        f"{s['path']} (sha256 {s['sha256']})" for s in pieces["sources"]
    )
    return (
        f"{_MARKER_PREFIX}{pieces['body_len']} bytes, sha256 {pieces['body_sha256']}, "
        f"checked to be the whole contents of {listed}{_MARKER_SUFFIX}"
    )


def parse_description_marker(line: str) -> dict | None:
    """Read a marker line back; None unless ``description_marker`` could have written it.

    The result is ``{"body_len": int, "body_sha256": str, "sources": [{"path", "sha256"}]}``.
    The line is rebuilt from what was read and must equal the input byte for byte, so a
    leading-zero length, upper-case hex, extra text, a line feed or a missing bracket gives None.
    """
    try:
        if type(line) is not str:
            return None
        found = _MARKER_RE.fullmatch(line)
        if found is None:
            return None
        sources = []
        for item in found.group(3).split(", "):
            one = _SOURCE_RE.fullmatch(item)
            if one is None or not _usable_path(one.group(1)):
                return None
            sources.append({"path": one.group(1), "sha256": one.group(2)})
        if not 1 <= len(sources) <= DESCRIPTION_MAX_PIECES:
            return None
        parsed = {
            "body_len": int(found.group(1)),
            "body_sha256": found.group(2),
            "sources": sources,
        }
        if description_marker(parsed) != line:
            return None
        return parsed
    except Exception:
        return None
