"""Compare a published tarball with a rebuilt one (the build brief, 6.3).

Two comparison profiles (``common.config.compare_profile``, read at call time unless a caller
passes ``profile``):

- ``exact`` (default): every metadata field in ``_META_FIELDS`` counts, and directory
  entries are compared like any other member.
- ``release``: for real release tarballs, whose mtime, owner and group always differ from a
  rebuild and whose permission bits and directory entries depend on the packer. mtime, uid,
  gid, uname, gname, permission bits other than "is any executable bit set", and directory
  entries are not differences. Content, file type, link target, the executable bit, added and
  removed files and the features are compared as under ``exact``. A mode line is still
  written as ``mode: <rebuilt> -> <published>`` (full modes) when the executable bit differs.

Hunk limits (``hunk_limit``): under ``exact`` every hunk is cut at ``HUNK_LIMIT`` (4000)
characters. Under ``release`` an ``added``, ``modified`` or ``metadata`` hunk is cut at 32,000
and a ``removed`` hunk at 1,000, because a removed file's content comes from git and is not
needed in full; a removed build file is the exception (D-052, below). A cut hunk ends in
``TRUNCATION_MARKER``; ``hunk_truncated`` tells.

A published archive that cannot be compared soundly (``archive_problems``: a name twice, not
every time as a directory entry; a name below a member that is not a directory entry; a member
that is not a regular file, directory, symbolic link or hard link; a name not in normal form, or
with a backslash, a control character or a component that is only white space; bytes after the
last member tarfile returned; a setuid, setgid or sticky bit; two names equal after NFC
normalisation and case folding; a header that tarfile and another extractor could read
differently) gets no explanation of any kind, under either profile: its differences are reported
as they are, and ``compare`` lists the problems under the evidence key ``archive_problems``. The
quorum agent holds such an archive on its own copy before it asks any rebuilder.

One deterministic explanation, under ``release`` only: the stamp that setuptools' sdist step
writes into a top-level ``setup.cfg`` (``setuptools_stamp_only``). Such a ``setup.cfg`` is not a
difference; ``compare`` lists it under the evidence key ``normalised`` instead.

Explain or hold: five more, under ``release`` only, only when the switch is on
(``config.explain_enabled``, RQ_EXPLAIN, default off, read at call time; ``compare_members``
and ``compare`` take ``explain`` to override it), only when the two member lists share a
top-level directory, and only on an archive without problems. An explained path is not a
difference and is listed under ``normalised`` with its rule, as the stamp is; the fifth rule
(``description_from_tracked_files``) takes no path out and changes only a hunk. With the switch
off, or under ``exact``, none of this runs and the output is what it was before the switch
existed. Each rule reads the rebuild's members, never the published tarball's links, and no
rule is applied on top of another (a file reached through a link whose line endings changed
stays a difference).

- ``dereferenced_symlink`` for a file (``dereferenced_source``, R1): the published side is a
  regular file and the rebuild has nothing at the path, or a symbolic link there. The path is
  resolved through the rebuild's links (``resolve_in_rebuild``: the shortest prefix that is a
  link is replaced by its target, relative to the link's parent and normalised, at most
  ``SYMLINK_MAX_HOPS`` times; an absolute, empty or escaping target, a target with a ``..``
  after a named component, a loop, a link left after the last replacement, or a path that is
  itself a link whose target ends in ``/`` or ``/.`` (or is ``.``) and leads to something other
  than a directory leaves the path unexplained). The result must be another
  path, a regular file of the rebuild with the same bytes and the same executable bit. The
  entry's ``source`` is that path and its ``rebuilt_sha256`` the sha256 of that file.
- ``dereferenced_symlink`` for the link itself (``dereferenced_link``, R1b): a symbolic link of
  the rebuild where the published tarball has nothing, or a directory entry. It is explained
  only when it resolves to a directory of the rebuild (not the root) with at least one regular
  file below it and nothing below it but regular files and directory entries, every such file
  has its counterpart below the link's path in the published tarball explained by R1, and every
  published member below that path other than a directory entry is explained by R1. The
  entry's ``source`` is the link's target as written.
- ``line_endings`` (``line_endings_only``, R2): a ``modified`` difference between two regular
  files with no metadata line, off the build paths, whose base name is on the allow-list
  (``line_endings_name``: ends, case-insensitively, in ``.txt``, ``.rst``, ``.md``,
  ``.markdown``, ``.bat`` or ``.cmd``, or has no dot and only upper-case letters, digits, ``_``
  and ``-``), neither side executable (by its mode, or by starting with ``#!``) or binary,
  where the rebuild's content has no CR and the published content is the rebuild's with every
  LF written as CRLF. That is what a git checkout with end-of-line conversion writes; no other
  direction and no partial conversion is explained. No ``source``.
- ``pyproject_static_version`` (``pyproject_static_version``): a ``modified`` top-level
  ``pyproject.toml``, both sides regular, no metadata line, neither executable, whose bytes
  ``explain_extra.static_version_only`` accepts: both UTF-8 TOML, git's ``project.dynamic``
  naming ``version`` and git's ``project`` without ``version``, the published
  ``project.version`` a plain release version that the shared top-level directory ends in
  (``-<version>``), the published ``project.dynamic`` git's list without ``version`` (or absent
  when that is empty), and with ``project.version`` and ``project.dynamic`` removed the two
  documents equal as data, type-strictly. What a build backend such as pdm-backend writes into
  the sdist. No ``source``.
- ``description_from_tracked_files`` (``tracked_description``): an ``added`` top-level
  ``PKG-INFO``, a regular file without the executable bit, whose hunk the per-kind limit would
  cut (the evidence's hunk budget is not a trigger), and whose description body (after the first
  blank line) ``explain_extra.description_pieces`` finds to be, from its first byte, the whole
  contents of 1 to 4 top-level regular files of the rebuild of at least 256 bytes each, in any
  order, with 0 to 2 line feeds after each and nothing else. The path stays a difference; its
  hunk is the diff of the head in full and a blank line, then one marker line
  (``explain_extra.description_marker``) in place of the body (``description_hunk``); the marker
  starts with ``\\ `` as diff's ``\\ No newline at end of file`` does, so no content line of an
  added file (each starts with ``+``) can read as it. The hunk is not cut. The difference carries
  ``tracked_description`` (rule, sources with their sha256, body length and sha256). When that
  hunk would still be over the limit, nothing changes. The quorum agent checks such a hunk
  against its own copy (``description_hunk_problem``); it cannot check that the pieces are files
  of the rebuild.

The data checks of the last two rules are in ``rebuild.explain_extra`` (standard library only,
imported when one of these rules is reached); this module checks the paths, kinds, member types,
modes, the switch, the profile, the prefix and the archive, builds the hunk and the evidence.

The stock-copy rule, POST-HOC (designed after looking at the backdoored xz releases; a
demonstration, not a test result): behind its own switch (``config.stock_enabled``, RQ_STOCK,
default off, read at call time; ``compare_members`` and ``compare`` take ``stock_on`` to override
it), under ``release`` only, only when the two member lists share a top-level directory, only on
an archive without problems, and only when the caller passes ``stock``, the reference of the
release's pinned manifests (``rebuild.stock.load_reference``; no agent passes one). Then:

- ``stock_copy`` (``STOCK_RULE``): an ``added`` regular file whose path is the install path of a
  stock file and whose bytes and executable bit are that file's (``StockReference.copy_of``) is
  not a difference; it is listed under ``normalised`` with ``source`` ``<manifest>:<path in the
  tool's distribution>`` and ``rebuilt_sha256`` null. It is checked after the rules above, so a
  path they explain keeps their rule.
- ``differs_from_stock`` (``STOCK_FEATURE``): any other ``added`` member at such a path stays a
  difference, with the feature ``differs_from_stock: true``, the key ``stock`` (the stock copy
  its hunk is against: rule, manifest, source, sha256, size, executable bit) and, when both
  sides are text, the hunk ``stock_hunk``: a note line naming the stock copy, then the diff of
  the stock copy against the published file. The hunk limit and the evidence's hunk budget apply
  as to any hunk, except that the differences with the feature are taken first when the budget
  is filled (``apply_hunk_budget``, ``first``), smallest first among them, then the others as
  before: such a hunk is the one that shows what changed in a file that is not in git, and a
  hunk of its own size elsewhere in the order could be cut to ``BUDGET_CUT_LIMIT``. They still
  count against the budget, so their number cannot make the evidence larger. The floor rule
  covers the feature whatever the path.

With the switch off, with no ``stock`` passed, or under ``exact``, none of this runs and the
output is what it was before the switch existed. ``rebuild.stock`` has the decisions and the
trust this adds.

Two more rules, under ``release`` only:

- A directory that has tracked files in the rebuild and nothing at or under it in the
  published tarball is one ``removed`` difference for the top-most such directory, with path
  ``<dir>/`` (``absent_directories``, ``directory_difference``), in place of one per file. The
  root is never grouped; a directory the tarball has anything under is not grouped, and its
  missing files stay individual differences.
- The hunks of one evidence total at most ``EVIDENCE_HUNK_BUDGET`` characters, filled
  smallest first; every hunk that does not fit is cut to ``BUDGET_CUT_LIMIT``
  (``apply_hunk_budget``). A hunk cut this way is truncated like any other.

One published-side fact, under both profiles (D-044): a ``removed`` difference (a file, or a
grouped directory) carries ``mentions``, the lines of the published tarball's build files that
name it (``build_file_texts``, ``removed_mentions``), when there is at least one. The key is
absent otherwise, so evidence without such a line is unchanged.

Three more, under ``release`` only (D-052), for two classes of difference that the quorum agent
can tell from the path, the kind and the published tarball alone: a removed build file
(``removed_build_file``: a ``removed`` difference of one path, not a grouped directory, for which
``build_path`` is true) and a ``metadata`` difference (under this profile, a change of the
executable bit, or of a hard link's target, which a rebuild from git never has):

- A removed build file's hunk keeps as many characters as an added file's
  (``difference_hunk_limit``), not the removed limit; the hunk budget still applies.
- Both classes carry ``mentions`` even when no build file names them, as an empty list: the
  tools searched and found nothing (``always_searched``). Other differences are as above.
- A removed build file carries ``build_backend``, the ``build-backend`` that the published
  tarball's top-level ``pyproject.toml`` names (``build_backend``), when there is one.
"""
from __future__ import annotations

import argparse
import configparser
import difflib
import fnmatch
import hashlib
import json
import re
import sys
import tomllib
import unicodedata

from common import config
from rebuild.make_dist import Member, OTHER_TYPE, SPECIAL_TYPES, read_tar_gz, sha256_file

HUNK_LIMIT = 4000  # every kind, exact profile
# Release profile, per kind of difference.
RELEASE_HUNK_LIMITS = {"added": 32000, "modified": 32000, "metadata": 32000, "removed": 1000}
TRUNCATION_MARKER = "\n... [truncated]"
_TRUNC = TRUNCATION_MARKER
# Release profile: the most hunk characters one evidence keeps in full, and what a hunk that
# does not fit is cut to.
EVIDENCE_HUNK_BUDGET = 120000
BUDGET_CUT_LIMIT = 2000
RECIPES = ("generated", "tracked_files", "autoreconf")  # as rebuild.make_dist.recipe names them
# Recipes that the evidence names under ``rebuild_recipe`` (the generated recipe is left out, so
# toy evidence is unchanged).
NAMED_RECIPES = ("tracked_files", "autoreconf")
SETUP_CFG = "setup.cfg"
# Keys setuptools' egg_info step writes into the sdist's setup.cfg, with their default values
# as lists of stripped, non-empty lines.
SETUPTOOLS_STAMP = {"tag_build": [], "tag_date": ["0"], "tag_svn_revision": ["0"]}
NORMALISED_RULE = "setuptools_egg_info"
# The explanations that the switch guards (config.explain_enabled; release profile only).
SYMLINK_RULE = "dereferenced_symlink"
LINE_ENDINGS_RULE = "line_endings"
PYPROJECT_RULE = "pyproject_static_version"
DESCRIPTION_RULE = "description_from_tracked_files"
EXPLAIN_RULES = (SYMLINK_RULE, LINE_ENDINGS_RULE, PYPROJECT_RULE, DESCRIPTION_RULE)
# DESCRIPTION_RULE: the top-level file it applies to, and the most pieces of a description body
# the quorum agent takes from a claim (rebuild.explain_extra decides what a piece is).
PKG_INFO = "PKG-INFO"
DESCRIPTION_MAX_PIECES = 4
# The stock-copy rule (switch RQ_STOCK; rebuild.stock has the same two names).
STOCK_RULE = "stock_copy"
STOCK_FEATURE = "differs_from_stock"
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
# Most link replacements one resolution makes (``resolve_in_rebuild``).
SYMLINK_MAX_HOPS = 8
_BUILD_PATTERNS = [
    "*.m4", "configure*", "Makefile*", "*.mk", "setup.py", "pyproject.toml",
    "*.cmake", "CMakeLists.txt", "install*", "*-install*", "postinst*",
    "preinst*", "MANIFEST.in", "setup.cfg", "*.spec",
]
_BUILD_DIRS = {"hooks", "packaging", "debian"}
_META_FIELDS = ("mode", "mtime", "uid", "gid", "uname", "gname", "linkname")
# Metadata fields the release profile still compares; ``mode`` only for the executable bit.
RELEASE_META_FIELDS = ("mode", "linkname")
# D-044: the lines of the published tarball's build files that name a removed path. A build
# file is a regular member on a build path, with no NUL byte and at most this many bytes; at
# most MENTIONS_MAX lines are listed, each cut to MENTION_LINE_CHARS characters.
MENTION_FILE_MAX_BYTES = 1_000_000
MENTIONS_MAX = 5
MENTION_LINE_CHARS = 160
# A name counts where it is a whole file-name token: no file-name character just before it (a
# "/" is fine), and no file-name character just after it, nor a "." that a letter or digit
# follows (so "Makefile" is not found in "Makefile.in", nor "six.py" in "six.pyc").
_MENTION_BEFORE = r"(?<![A-Za-z0-9_.\-])"
_MENTION_AFTER = r"(?![A-Za-z0-9_\-])(?!\.[A-Za-z0-9])"
# D-052: the file whose [build-system] build-backend a removed build file is shown with, and the
# only values taken from it (an object reference as PEP 517 writes one; anything else is left out).
PYPROJECT = "pyproject.toml"
BUILD_BACKEND_PATTERN = re.compile(r"[A-Za-z0-9_.:]{1,100}")
# A published archive that cannot be compared soundly (``archive_problems``): at most this many
# problems are listed, then one line with the number left out.
ARCHIVE_PROBLEMS_MAX = 50
# Member types read_tar_gz gives what is not a regular file, directory, link or hard link.
SPECIAL_KINDS = frozenset(SPECIAL_TYPES.values()) | {OTHER_TYPE}
_MODE_BITS =((0o4000, "setuid"), (0o2000, "setgid"), (0o1000, "sticky"))
_TYPE_NAMES = {"file": "regular file", "dir": "directory entry", "symlink": "symbolic link",
               "fifo": "FIFO", "chardev": "character device", "blockdev": "block device",
               OTHER_TYPE: "member of a type tarfile does not know"}
# R2 (``line_endings_only``) applies only to a file whose base name, compared case-insensitively,
# ends in one of these, or that has no dot and consists only of upper-case letters, digits,
# ``_`` and ``-`` (NEWS, README, CHANGES).
LINE_ENDINGS_SUFFIXES = (".txt", ".rst", ".md", ".markdown", ".bat", ".cmd")
_LINE_ENDINGS_BARE = re.compile(r"[A-Z0-9_\-]+")


def profile_or_default(profile: str | None) -> str:
    """``profile`` if given (checked), else the configured one."""
    if profile is None:
        return config.compare_profile()
    if profile not in config.COMPARE_PROFILES:
        raise ValueError("unknown comparison profile %r" % (profile,))
    return profile


def explain_or_default(explain: bool | None) -> bool:
    """``explain`` if given, else the switch (``config.explain_enabled``, read at call time)."""
    return config.explain_enabled() if explain is None else bool(explain)


def stock_or_default(stock_on: bool | None) -> bool:
    """``stock_on`` if given, else the switch of the stock-copy rule (``config.stock_enabled``,
    read at call time)."""
    return config.stock_enabled() if stock_on is None else bool(stock_on)


def field_counts(field: str, rebuilt_value, published_value, profile: str) -> bool:
    """Whether a metadata field whose values differ is a difference under ``profile``."""
    if profile == "exact":
        return field in _META_FIELDS
    if field == "mode":
        return bool(rebuilt_value & 0o111) != bool(published_value & 0o111)
    return field in RELEASE_META_FIELDS


def build_path(path: str) -> bool:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return False
    if any(p in _BUILD_DIRS for p in parts[:-1]):
        return True
    base = parts[-1]
    return any(fnmatch.fnmatchcase(base, pat) for pat in _BUILD_PATTERNS)


def _content(m: Member) -> bytes:
    if m.type == "dir":
        return b""
    if m.type == "symlink":
        return m.linkname.encode("utf-8", "surrogateescape")
    return m.data


def member_sha256(member: Member) -> str:
    return hashlib.sha256(_content(member)).hexdigest()


def _top(name: str) -> str:
    return name.split("/", 1)[0]


def _strip_prefix(member_lists) -> str:
    """Single shared top-level directory component, or '' if none."""
    tops = set()
    for ms in member_lists:
        for m in ms:
            tops.add(_top(m.name))
            if len(tops) > 1:
                return ""
    if len(tops) != 1:
        return ""
    top = next(iter(tops))
    for ms in member_lists:
        for m in ms:
            if m.name == top and m.type != "dir":
                return ""
    return top


def _index(members, prefix):
    idx = {}
    for m in members:  # last entry wins
        if prefix:
            p = "." if m.name == prefix else m.name[len(prefix) + 1:]
        else:
            p = m.name
        idx[p] = m
    return idx


def find_member(members, path):
    prefix = _strip_prefix([members])
    return _index(members, prefix).get(path)


def _shown(name: str) -> str:
    """A member name in a problem text: quoted, with control characters escaped."""
    return json.dumps(name, ensure_ascii=False)


def _what(m: Member) -> str:
    if m.type == "file" and m.linkname:
        return "hard link"
    return _TYPE_NAMES.get(m.type, m.type)


def _judged_name(m: Member) -> str:
    """A member's name as ``archive_problems`` judges it: a directory entry's without its
    trailing slashes (which are fine)."""
    return m.name.rstrip("/") if m.type == "dir" else m.name


def _normal_name(name: str) -> bool:
    """Not absolute, not empty, and no empty, ``.`` or ``..`` component."""
    return bool(name) and not name.startswith("/") and all(
        part not in ("", ".", "..") for part in name.split("/"))


def _control_char(name: str) -> str | None:
    """The first control character (C0, DEL or C1) in ``name``, or None."""
    for ch in name:
        if ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F:
            return ch
    return None


def _name_flaws(name: str) -> list[str]:
    """What, besides not being in normal form, makes a member name one that extractors may write
    under another name: a backslash (pip's ``split_leading_dir`` splits at it too, so
    ``p\\setup.py`` is written as ``setup.py``), a control character (bsdtar cuts a name at a
    NUL), or a component that is only white space."""
    out = []
    if "\\" in name:
        out.append("holds a backslash, at which pip also splits a name")
    ch = _control_char(name)
    if ch is not None:
        out.append("holds the control character U+%04X" % ord(ch))
    if any(part and not part.strip() for part in name.split("/")):
        out.append("has a component that is only white space")
    return out


def _folded(name: str) -> str:
    """``name`` after NFC normalisation and case folding (NFC again after the folding, which can
    leave a string that is not in NFC)."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _name_views(members) -> list[list[tuple[str, Member]]]:
    """The members as ``(name, member)`` in archive order: by the name as it is (``_judged_name``),
    and, when the members share a top-level directory (``_strip_prefix``), by the name as
    ``_index`` strips it."""
    views = [[(_judged_name(m), m) for m in members]]
    prefix = _strip_prefix([members])
    if prefix:
        views.append([("." if m.name == prefix else m.name[len(prefix) + 1:], m) for m in members])
    return views


def archive_problems(members) -> list[str]:
    """Why a published archive (its members as ``read_tar_gz`` reads them, in archive order)
    cannot be compared soundly, as plain text naming the path; empty when nothing is wrong.

    The comparison reads one member per name (the last entry wins) and the quorum agent reads
    the same list, but an unpacker writes every entry in order, follows a link it has written,
    and may fold names together. Each of these is a problem:

    a. a name that occurs more than once, not every time as a directory entry;
    b. a name below a proper prefix that is, in any occurrence, a member other than a directory
       entry (a link, a file, a hard link, a special member);
    c. a member that is not a regular file, directory, symbolic link or hard link (a FIFO, a
       device, a type tarfile does not know);
    d. a name that is not in normal form: absolute, empty, or with an empty, ``.`` or ``..``
       component (a trailing slash on a directory entry is fine); or a name with a backslash, a
       control character (C0, DEL, C1) or a component that is only white space
       (``_name_flaws``);
    e. bytes other than zero bytes after the last member tarfile returned (a damaged header, a
       header tarfile refuses and drops, or data after the end-of-archive marker;
       ``MemberList.stream_problems``, so only for members read by ``read_tar_gz``);
    f. a setuid, setgid or sticky bit;
    g. two different names that are equal after NFC normalisation and case folding, or a name
       below a proper prefix that is equal in that way to the name of a member other than a
       directory entry;
    h. a header that tarfile and another extractor (pip, bsdtar/libarchive, GNU tar) could read
       differently (``MemberList.header_problems``, from ``make_dist._header_problems``, so only
       for members read by ``read_tar_gz``): a numeric field that is not plain octal or
       base-256, a pax number not in POSIX form, a non-regular member with a size, more than one
       record of a name, a global pax ``path``, ``linkpath`` or ``size``, a sparse member, or a
       name tarfile reports other than its header gives it (a ustar prefix under GNU magic).

    a and b are judged on the names as they are and as ``_index`` strips the shared top-level
    directory. At most ``ARCHIVE_PROBLEMS_MAX`` problems are listed, then one line with the
    number left out. Only the published members are read, so the quorum agent decides it the
    same way as a rebuilder."""
    out: list[str] = []
    seen: set = set()

    def add(text: str) -> None:
        if text not in seen:
            seen.add(text)
            out.append(text)

    for m in members:  # c, d, f
        name = _judged_name(m)
        if m.type not in ("file", "dir", "symlink"):
            add("member %s is a %s, not a regular file, directory, symbolic link or hard link"
                % (_shown(m.name), _what(m)))
        if not _normal_name(name):
            add("member name %s is not in normal form (absolute, empty, or with an empty, \".\" "
                "or \"..\" component)" % _shown(m.name))
        for flaw in _name_flaws(m.name):
            add("member name %s %s" % (_shown(m.name), flaw))
        bits = [what for bit, what in _MODE_BITS if m.mode & bit]
        if bits:
            add("member %s has the %s bit%s set (mode %04o)"
                % (_shown(m.name), " and ".join(bits), "s" if len(bits) > 1 else "", m.mode))
    for view in _name_views(members):  # a, b
        occurrences: dict[str, list[Member]] = {}
        for name, m in view:
            occurrences.setdefault(name, []).append(m)
        not_dir = {n for n, ms in occurrences.items() if any(m.type != "dir" for m in ms)}
        for name, ms in occurrences.items():
            if len(ms) > 1 and name in not_dir:
                raw = list(dict.fromkeys(m.name for m in ms))
                kinds = ", ".join(_what(m) for m in ms)
                if len(raw) == 1:
                    add("member %s occurs %d times, not every time as a directory entry (%s)"
                        % (_shown(raw[0]), len(ms), kinds))
                else:
                    add("members %s are one path once the top-level directory is stripped, not "
                        "every one a directory entry (%s)" % (", ".join(map(_shown, raw)), kinds))
            parts = name.split("/")
            for i in range(1, len(parts)):
                above = "/".join(parts[:i])
                if above in not_dir:
                    holders = occurrences[above]
                    add("member %s lies below %s, which the archive holds as a %s"
                        % (_shown(ms[0].name), _shown(holders[0].name),
                           ", ".join(dict.fromkeys(_what(m) for m in holders if m.type != "dir"))))
                    break
    cache: dict[str, str] = {}  # g

    def fold(name: str) -> str:
        if name not in cache:
            cache[name] = _folded(name)
        return cache[name]
    folded: dict[str, list[str]] = {}
    folded_not_dir: dict[str, set] = {}
    for m in members:
        name = _judged_name(m)
        names = folded.setdefault(fold(name), [])
        if name not in names:
            names.append(name)
        if m.type != "dir":
            folded_not_dir.setdefault(fold(name), set()).add(name)
    for names in folded.values():
        if len(names) > 1:
            add("member names %s are equal after NFC normalisation and case folding"
                % ", ".join(map(_shown, names)))
    if folded_not_dir:
        for m in members:
            parts = _judged_name(m).split("/")
            for i in range(1, len(parts)):
                above = "/".join(parts[:i])
                others = folded_not_dir.get(fold(above), set()) - {above}
                if others:
                    add("member %s lies below %s, which is equal to the member %s (not a directory "
                        "entry) after NFC normalisation and case folding"
                        % (_shown(m.name), _shown(above), ", ".join(map(_shown, sorted(others)))))
                    break
    for text in getattr(members, "header_problems", None) or ():  # h
        add(text)
    for text in getattr(members, "stream_problems", None) or ():  # e
        add(text)
    if len(out) > ARCHIVE_PROBLEMS_MAX:
        out = out[:ARCHIVE_PROBLEMS_MAX] + ["... and %d more problems" % (len(out) - ARCHIVE_PROBLEMS_MAX)]
    return out


def _is_binary(b: bytes) -> bool:
    if b"\x00" in b:
        return True
    try:
        b.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _fmt(field, v):
    return f"{v:04o}" if field == "mode" else str(v)


def _meta_lines(pub: Member, reb: Member, profile: str = "exact") -> list[str]:
    lines = []
    for f in _META_FIELDS:
        a, b = getattr(reb, f), getattr(pub, f)
        if a != b and field_counts(f, a, b, profile):
            lines.append(f"{f}: {_fmt(f, a)} -> {_fmt(f, b)}")
    return lines


def hunk_limit(kind: str, profile: str | None = None) -> int:
    """Most characters a hunk of this kind keeps under ``profile`` (marker included)."""
    if profile_or_default(profile) == "exact":
        return HUNK_LIMIT
    return RELEASE_HUNK_LIMITS[kind]


def removed_build_file(path: str, kind: str) -> bool:
    """D-052: a ``removed`` difference of one path (not a grouped directory, whose path ends in
    ``/``) for which ``build_path`` is true. Decided from the path and the kind alone, so the
    quorum agent, which does not hold the rebuild, decides it the same way."""
    return kind == "removed" and not path.endswith("/") and build_path(path)


def always_searched(path: str, kind: str, profile: str | None = None) -> bool:
    """D-052: whether a difference carries ``mentions`` even when no build file names it (an
    empty list): under the release profile, a removed build file and a metadata difference."""
    return profile_or_default(profile) == "release" and (
        removed_build_file(path, kind) or kind == "metadata")


def difference_hunk_limit(path: str, kind: str, profile: str | None = None) -> int:
    """``hunk_limit`` for one difference: under the release profile a removed build file keeps
    as many characters as an added file (D-052); every other difference its kind's limit."""
    profile = profile_or_default(profile)
    if profile == "release" and removed_build_file(path, kind):
        return hunk_limit("added", profile)
    return hunk_limit(kind, profile)


def hunk_truncated(hunk) -> bool:
    """Whether the comparison cut this hunk, so a reader did not see all of the difference.

    An uncut hunk cannot end in the marker: every line of a diff starts with ``-``, ``+``, a
    space, ``@`` or a backslash, a metadata line with a field name, and a listed path of a
    directory difference with two spaces."""
    return isinstance(hunk, str) and hunk.endswith(TRUNCATION_MARKER)


def _truncate(s: str, limit: int = HUNK_LIMIT) -> str:
    if len(s) <= limit:
        return s
    return s[:limit - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER


def _cfg_lines(value) -> list[str]:
    return [ln.strip() for ln in (value or "").split("\n") if ln.strip()]


def _parse_cfg(data: bytes) -> dict | None:
    """A setup.cfg as {"defaults": {key: lines}, "sections": {name: {key: lines}}}, or None
    when it is not UTF-8 or ``configparser.RawConfigParser`` (strict, so a duplicate section
    or key is an error) does not read it cleanly. Option names keep their case, as setuptools
    reads them (``optionxform = str``); a value is its list of stripped, non-empty lines."""
    try:
        text = data.decode("utf-8")
        p = configparser.RawConfigParser()
        p.optionxform = str
        p.read_string(text, source=SETUP_CFG)
        return {"defaults": {k: _cfg_lines(v) for k, v in p.defaults().items()},
                "sections": {s: {k: _cfg_lines(v) for k, v in p.items(s, raw=True)}
                             for s in p.sections()}}
    except Exception:  # fail closed: anything unexpected leaves an ordinary difference
        return None


def setuptools_stamp_only(published: bytes, rebuilt: bytes | None) -> bool:
    """Whether the setuptools sdist stamp alone explains how ``published`` (a setup.cfg in the
    published tarball) differs from ``rebuilt`` (the rebuild's, or None when it has none).

    Both must parse (``_parse_cfg``). From the published ``[egg_info]`` section the stamp keys
    of ``SETUPTOOLS_STAMP`` are removed when they hold their default value and the rebuilt
    ``[egg_info]`` does not have them; the section is dropped if it is then empty and the
    rebuilt side has none. At least one stamp key must have been removed, and what is left
    must equal the rebuilt config (an empty one when ``rebuilt`` is None). Anything else (another
    key, a non-default stamp value, a parse error, a duplicate) is not explained."""
    pub = _parse_cfg(published)
    reb = _parse_cfg(rebuilt) if rebuilt is not None else {"defaults": {}, "sections": {}}
    if pub is None or reb is None:
        return False
    egg = pub["sections"].get("egg_info")
    reb_egg = reb["sections"].get("egg_info")
    if egg is None:
        return False
    removed = 0
    for key, default in SETUPTOOLS_STAMP.items():
        if key in egg and egg[key] == default and (reb_egg is None or key not in reb_egg):
            del egg[key]
            removed += 1
    if not removed:
        return False
    if not egg and reb_egg is None:
        del pub["sections"]["egg_info"]
    return pub == reb


def _regular(m: Member | None) -> bool:
    return m is not None and m.type == "file" and not m.linkname


def _stamp_explains(path: str, kind: str, pub, reb, pc: bytes, rc: bytes, profile: str) -> bool:
    """Release profile: a top-level setup.cfg whose only change is the setuptools stamp."""
    if profile != "release" or path != SETUP_CFG or not _regular(pub):
        return False
    if kind == "modified":
        if not _regular(reb) or _meta_lines(pub, reb, profile):
            return False
        return setuptools_stamp_only(pc, rc)
    if kind == "added":
        if pub.mode & 0o111:  # the executable bit is the one mode difference this profile counts
            return False
        return setuptools_stamp_only(pc, None)
    return False


def _names_directory(target: str) -> bool:
    """Whether a link ``target`` can only lead to a directory: it ends in ``/`` or ``/.``, or it
    is ``.``."""
    return target == "." or target.endswith("/") or target.endswith("/.")


def _link_target(parent: list[str], target: str) -> list[str] | None:
    """A link's ``target`` taken relative to its ``parent`` directory (a list of components) and
    normalised: empty and ``.`` components dropped, a leading ``..`` removing the last component
    of the parent. None for an empty or absolute target, for one whose ``..`` would go above the
    root, and for one with a ``..`` after a named component.

    A ``..`` after a named component is refused because it cannot be decided as text: in
    ``a/../b`` the ``..`` means the parent of whatever ``a`` leads to, and if ``a`` is itself a
    link that is not the directory ``a`` is written in. A leading ``..`` is safe, because
    ``parent`` has no link in it (``resolve_in_rebuild`` replaces the shortest prefix that is a
    link). Dropping a trailing empty or ``.`` component loses that the target must be a
    directory; ``resolve_in_rebuild`` keeps that (``_names_directory``)."""
    if not target or target.startswith("/"):
        return None
    out = list(parent)
    named = False
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if named or not out:
                return None
            out.pop()
        else:
            named = True
            out.append(part)
    return out


def _is_directory(path: str, ri: dict) -> bool:
    """Whether ``path`` is a directory of the rebuild: the root, a directory entry, or a name
    with members below it."""
    if path == "":
        return True
    m = ri.get(path)
    if m is not None:
        return m.type == "dir"
    return any(p.startswith(path + "/") for p in ri)


def resolve_in_rebuild(path: str, ri: dict) -> str | None:
    """``path`` resolved through the symbolic links of the rebuild (``ri``, an ``_index``).

    The shortest prefix of the path (the path itself included) that is a symbolic link member
    of ``ri`` is replaced by its target (``_link_target``, relative to the link's parent), and
    the same is done to the new path, at most ``SYMLINK_MAX_HOPS`` times. The rest of the path
    after the link is kept as it is. Returns the first path with no symbolic link prefix (which
    is ``path`` itself when it has none); None when a target is empty, absolute, goes above
    the root or has a ``..`` after a named component, when a path comes back (a loop), when
    a link is still left after the last replacement, and when the whole path is a link whose
    target ends in ``/`` or ``/.`` (or is ``.``) and the path it leads to is not a directory of
    the rebuild (``_names_directory``, ``_is_directory``): the operating system opens nothing
    through ``x -> file/``. A link with such a target that more components follow is resolved
    as without the slash, since a name looked up below it needs a directory there anyway. Only
    the rebuild's members are read."""
    parts = path.split("/")
    seen = {path}
    need_dir = False
    for hops in range(SYMLINK_MAX_HOPS + 1):
        link = None
        for i in range(1, len(parts) + 1):
            m = ri.get("/".join(parts[:i]))
            if m is not None and m.type == "symlink":
                link = (i, m.linkname)
                break
        if link is None:
            now = "/".join(parts)
            return None if need_dir and not _is_directory(now, ri) else now
        if hops == SYMLINK_MAX_HOPS:
            return None
        i, target = link
        head = _link_target(parts[:i - 1], target)
        if head is None:
            return None
        if i == len(parts) and _names_directory(target):
            need_dir = True
        parts = head + parts[i:]
        now = "/".join(parts)
        if now in seen:
            return None
        seen.add(now)
    return None  # not reached


def dereferenced_source(path: str, pub, reb, ri: dict) -> str | None:
    """R1 (``SYMLINK_RULE``): the path of the rebuild whose content the published regular file
    at ``path`` is, reached through a symbolic link of the rebuild, or None.

    Applies when ``pub`` is a regular file and the rebuild has nothing at ``path`` (``reb`` is
    None: the difference would be ``added``) or a symbolic link there (``modified``). The path
    is resolved in the rebuild (``resolve_in_rebuild``); the result must differ from ``path``
    and be a regular file of the rebuild with the published file's bytes and the same state of
    the executable bit (any of 0o111)."""
    if not _regular(pub) or (reb is not None and reb.type != "symlink"):
        return None
    source = resolve_in_rebuild(path, ri)
    if source is None or source == path:
        return None
    m = ri.get(source)
    if not _regular(m) or m.data != pub.data or bool(m.mode & 0o111) != bool(pub.mode & 0o111):
        return None
    return source


def dereferenced_link(path: str, pub, reb, pi: dict, ri: dict, explained: dict) -> bool:
    """R1b (``SYMLINK_RULE``): whether the symbolic link ``reb`` of the rebuild at ``path`` is
    explained because the published tarball holds, in its place, the files it leads to.

    ``pub`` must be None or a directory entry. The link must resolve (``resolve_in_rebuild``)
    to a directory of the rebuild: a path other than the root with at least one regular file
    below it, and nothing below it but regular files and directory entries (a link below it
    could be left out of the published copy unseen, since R1 explains only regular files).
    Every regular file below that directory must have a published counterpart at the same
    relative path below ``path`` that R1 explains, and every published member below ``path``
    other than a directory entry must be explained by R1 (``explained``: published path -> R1
    source)."""
    if reb is None or reb.type != "symlink" or (pub is not None and pub.type != "dir"):
        return False
    target = resolve_in_rebuild(path, ri)
    if not target:  # None, or the root (no path of its own): not explained
        return False
    inside = [(p, m) for p, m in ri.items() if p.startswith(target + "/")]
    if any(m.type != "dir" and not _regular(m) for _, m in inside):
        return False
    below = [p for p, m in inside if _regular(m)]
    if not below:
        return False
    if any(path + p[len(target):] not in explained for p in below):
        return False
    return all(p in explained for p, m in pi.items()
               if p.startswith(path + "/") and m.type != "dir")


def line_endings_name(path: str) -> bool:
    """R2's allow-list: the base name of ``path`` ends, compared case-insensitively, in one of
    ``LINE_ENDINGS_SUFFIXES``, or has no dot and consists only of upper-case letters, digits,
    ``_`` and ``-``."""
    base = path.rsplit("/", 1)[-1]
    if base.lower().endswith(LINE_ENDINGS_SUFFIXES):
        return True
    return "." not in base and bool(_LINE_ENDINGS_BARE.fullmatch(base))


def line_endings_only(path: str, pub, reb, pc: bytes, rc: bytes, meta: list) -> bool:
    """R2 (``LINE_ENDINGS_RULE``): whether a ``modified`` difference is CRLF against LF only.

    Both sides are regular files with no metadata line, the path is not a build path, neither
    side is executable or binary (``_is_binary``), the rebuild's content has no CR at all, and
    the published content is the rebuild's with every LF written as CRLF: what a git checkout
    with end-of-line conversion writes. A conversion the other way, a partial one, or any other
    change is not explained.

    A side that starts with ``#!`` counts as executable whatever its mode: a script runs as
    ``sh <file>`` without the bit, and to a shell a CR is part of the word it ends, so one CR
    added to one line (``... || die`` + CR) turns that command into one that is not found.

    Only a file whose base name is on the allow-list applies (``line_endings_name``): a text or
    Windows batch file by its suffix, or a bare upper-case name such as ``NEWS``."""
    if not (_regular(pub) and _regular(reb)) or meta or build_path(path):
        return False
    if not line_endings_name(path):
        return False
    if pub.mode & 0o111 or reb.mode & 0o111 or _is_binary(pc) or _is_binary(rc):
        return False
    if pc.startswith(b"#!") or rc.startswith(b"#!"):
        return False
    return b"\r" not in rc and pc != rc and pc == rc.replace(b"\n", b"\r\n")


def _explain_extra():
    """``rebuild.explain_extra``, the data checks of the two rules designed on dev2. Imported
    when one of those rules is reached (switch on, release profile), so the comparison with the
    switch off does not depend on it."""
    from rebuild import explain_extra
    return explain_extra


def pyproject_static_version(path: str, pub, reb, pc: bytes, rc: bytes, meta: list,
                             prefix: str) -> bool:
    """``PYPROJECT_RULE``: whether a ``modified`` top-level ``pyproject.toml`` differs from git's
    only by the static version a build backend writes in place of a dynamic one.

    Checked here: the path is the top-level ``pyproject.toml``, both sides are regular files with
    no metadata line, neither executable, and ``prefix`` (the shared top-level directory) is not
    empty. The data conditions (UTF-8 TOML on both sides, git's ``project.dynamic`` naming
    ``version`` and no ``project.version`` in git, the published ``project.version`` a plain
    release version that ``prefix`` ends in, the published ``project.dynamic`` git's list
    without ``version`` or absent when that is empty, and the rest equal as data, type-strictly)
    are ``explain_extra.static_version_only``'s."""
    if path != PYPROJECT or not (_regular(pub) and _regular(reb)) or meta or not prefix:
        return False
    if pub.mode & 0o111 or reb.mode & 0o111:
        return False
    return bool(_explain_extra().static_version_only(pc, rc, prefix))


def split_description(data: bytes) -> tuple[bytes, bytes] | None:
    """A PKG-INFO's bytes split at the first blank line into the head (the header fields) and
    the body (the description), without the two line feeds; None without a blank line."""
    i = data.find(b"\n\n")
    return None if i < 0 else (data[:i], data[i + 2:])


def _marker_line(marker) -> bool:
    """Whether ``marker`` is one line that no content line of an added-file hunk can be: it starts
    with a backslash and a space (every content line starts with ``+``) and holds no line feed."""
    return isinstance(marker, str) and marker.startswith("\\ ") and "\n" not in marker


def description_hunk(head: bytes, marker: str) -> str:
    """The hunk of an added top-level PKG-INFO whose description body is replaced by the one line
    ``marker``: the diff of an added file whose content is ``head`` and a blank line, then the
    marker line, which is not a content line (it starts with ``\\ ``, as diff's ``\\ No newline
    at end of file`` does; ``_marker_line``)."""
    return _text_diff(PKG_INFO, b"", head + b"\n\n") + "\n" + marker


def _description_info(pieces: dict) -> dict:
    """The difference key ``tracked_description`` for ``explain_extra.description_pieces``'s
    result."""
    return {"rule": DESCRIPTION_RULE,
            "sources": [{"path": s["path"], "sha256": s["sha256"]} for s in pieces["sources"]],
            "body_len": pieces["body_len"], "body_sha256": pieces["body_sha256"]}


def tracked_description(path: str, kind: str, pub, pc: bytes, ri: dict, hunk: str,
                        limit: int) -> tuple[str, dict] | None:
    """``DESCRIPTION_RULE``: ``(new hunk, tracked_description)`` for an added top-level
    ``PKG-INFO`` whose hunk ``hunk`` the per-kind ``limit`` would cut and whose description body
    is whole top-level files of the rebuild (``ri``); None when the rule does not apply.

    Checked here: the path is the top-level ``PKG-INFO``, the kind ``added``, the published side
    a regular file without the executable bit, and today's hunk over ``limit`` (the evidence's
    hunk budget is not a trigger). Whether the body is 1 to 4 whole top-level regular files of
    the rebuild of at least 256 bytes each, in any order, with 0 to 2 line feeds after each and
    nothing else, is ``explain_extra.description_pieces``'s, given every top-level regular file
    of the rebuild. The new hunk shows the head in full and the marker line
    (``explain_extra.description_marker``) in place of the body (``description_hunk``); when it
    is still over ``limit`` the rule does not apply. The path stays a difference."""
    if path != PKG_INFO or kind != "added" or not _regular(pub) or pub.mode & 0o111:
        return None
    if len(hunk) <= limit:
        return None
    extra = _explain_extra()
    top_files = {p: m.data for p, m in ri.items() if "/" not in p and p not in (".", "") and _regular(m)}
    pieces = extra.description_pieces(pc, top_files)
    if pieces is None:
        return None
    marker = extra.description_marker(pieces)
    if not _marker_line(marker):
        return None
    new = description_hunk(pieces["head"], marker)
    if len(new) > limit:
        return None
    return new, _description_info(pieces)


def description_hunk_problem(path: str, kind: str, m, hunk, info, profile: str | None = None) -> str | None:
    """None when ``hunk`` is a hunk that ``DESCRIPTION_RULE`` gives the difference at ``path`` of
    ``kind`` whose published member is ``m``, with the difference key ``info``
    (``tracked_description``), as far as the published side alone tells; else why not.

    This is what the quorum agent, which holds the published tarball and not the rebuild, can
    check: the rule's trigger holds for the published member (an added top-level PKG-INFO, a
    regular file without the executable bit, UTF-8 without NUL or CR, with a blank line after a
    non-empty head, whose hunk the per-kind limit cuts); ``info`` is well-formed (the rule, 1 to
    4 distinct top-level names each with a sha256, the body's length and sha256) and its body
    length and sha256 are those of our own copy's description body; the marker
    ``explain_extra.description_marker`` writes for those values reads back to them
    (``explain_extra.parse_description_marker``, so no name makes it ambiguous); and the hunk is
    exactly ``description_hunk`` of our copy's head and that marker, within the limit. That the
    pieces are files of the rebuild, with those sha256s, it cannot check."""
    profile = profile_or_default(profile)
    if profile != "release" or path != PKG_INFO or kind != "added":
        return "the rule applies only to an added top-level %s under the release profile" % PKG_INFO
    if not _regular(m) or m.mode & 0o111:
        return "the published %s is not a regular file without the executable bit" % PKG_INFO
    try:
        m.data.decode("utf-8")
    except UnicodeDecodeError:
        return "the published %s is not UTF-8" % PKG_INFO
    if b"\x00" in m.data or b"\r" in m.data:
        return "the published %s has a NUL or CR byte" % PKG_INFO
    limit = difference_hunk_limit(path, kind, profile)
    if len(_text_diff(path, b"", m.data)) <= limit:
        return "the hunk of the published %s is within the limit, so the rule does not apply" % PKG_INFO
    split = split_description(m.data)
    if split is None or not split[0]:
        return "the published %s has no blank line after a non-empty head" % PKG_INFO
    head, body = split
    if (not isinstance(info, dict) or set(info) != {"rule", "sources", "body_len", "body_sha256"}
            or info["rule"] != DESCRIPTION_RULE or not isinstance(info["sources"], list)):
        return "the difference has no well-formed tracked_description"
    sources = info["sources"]
    if not 1 <= len(sources) <= DESCRIPTION_MAX_PIECES:
        return "tracked_description names %d pieces" % len(sources)
    for s in sources:
        if (not isinstance(s, dict) or set(s) != {"path", "sha256"} or not isinstance(s["path"], str)
                or "/" in s["path"] or not _normal_name(s["path"]) or not isinstance(s["sha256"], str)
                or not _SHA256_HEX.fullmatch(s["sha256"])):
            return "tracked_description names a piece that is not a top-level name with a sha256"
    if len({s["path"] for s in sources}) != len(sources):
        return "tracked_description names a piece twice"
    if info["body_len"] != len(body) or info["body_sha256"] != hashlib.sha256(body).hexdigest():
        return "the body length or sha256 is not that of the published description body"
    pieces = {"head": head, "body_len": len(body), "body_sha256": info["body_sha256"],
              "sources": [{"path": s["path"], "sha256": s["sha256"]} for s in sources]}
    try:
        extra = _explain_extra()
        marker = extra.description_marker(pieces)
        back = extra.parse_description_marker(marker)
        expected = description_hunk(head, marker) if _marker_line(marker) else None
    except Exception as e:  # fail closed
        return "the marker cannot be written: %s" % e
    if expected is None:
        return "the marker is not one line that starts with a backslash and a space"
    if back != {k: pieces[k] for k in ("body_len", "body_sha256", "sources")}:
        return "the marker for tracked_description does not read back to it"
    if hunk != expected:
        return "the hunk is not the head of the published %s in full and the marker line" % PKG_INFO
    if len(hunk) > limit:
        return "the hunk is over the limit"
    return None


def added_hunk(path: str, m, profile: str | None = None) -> str:
    """The hunk the comparison gives an added member ``m`` at ``path`` with no explanation
    applied and before the evidence's hunk budget: what a directory entry, link or special
    member is, nothing for a binary file, else the diff, cut at the per-kind limit."""
    profile = profile_or_default(profile)
    if m.type != "file" or _hard_link(m):
        hunk = _special_note(m)
    elif _is_binary(m.data):
        hunk = ""
    else:
        hunk = _text_diff(path, b"", m.data)
    return _truncate(hunk, difference_hunk_limit(path, "added", profile))


def stock_hunk(path: str, m, sf) -> str | None:
    """POST-HOC (the stock-copy rule): the hunk of an added member ``m`` at ``path`` against the
    stock file ``sf`` (``rebuild.stock.StockFile``): one note line that names the stock copy, then
    the unified diff (3 lines of context, lines as ``_diff_lines`` writes them) from the stock
    copy to the published file, and a line for the executable bit when it differs. None when
    ``m`` is not a regular file, or when either side is binary (``_is_binary``); the hunk is then
    the one the comparison gives without the rule."""
    if not _regular(m) or _is_binary(m.data) or _is_binary(sf.data):
        return None
    note = ("(not in git; compared with the stock copy %s, sha256 %s, %d bytes: \"-\" lines are "
            "the stock file's, \"+\" lines the published file's)" % (sf.label, sf.sha256, sf.size))
    body = "\n".join(difflib.unified_diff(_diff_lines(sf.data), _diff_lines(m.data), f"stock/{path}",
                                          f"published/{path}", n=3, lineterm=""))
    lines = [note, body or "(the same bytes as the stock copy)"]
    if bool(m.mode & 0o111) != sf.executable:
        lines.append("executable bit: stock %s -> published %s" % (sf.executable, bool(m.mode & 0o111)))
    return "\n".join(lines)


def stock_difference(path: str, m, candidates: list, hunk: str) -> tuple[str, dict]:
    """POST-HOC (the stock-copy rule): ``(hunk, stock key)`` for an added member ``m`` at the
    install path of the stock files ``candidates`` (pin order) that is no copy of any of them:
    the ``stock_hunk`` against the candidate it is shortest against (the first on a tie), or,
    when no candidate gives one, ``hunk`` unchanged and the first candidate."""
    best = None
    for sf in candidates:
        h = stock_hunk(path, m, sf)
        if h is not None and (best is None or len(h) < len(best[0])):
            best = (h, sf)
    if best is None:
        return hunk, candidates[0].info()
    return best[0], best[1].info()


def _diff_lines(data: bytes) -> list[str]:
    """Split on LF only and make what a plain diff would hide visible.

    A carriage return is shown as the two characters backslash and r, so a
    CRLF line ends in a literal ``\\r``. A missing final newline gets the
    usual marker line. Without this, a file whose only change is its line
    endings would produce an empty hunk and the explainer would have nothing
    to describe.
    """
    text = data.decode("utf-8")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    elif text:
        lines.append("\\ No newline at end of file")
    return [ln.replace("\r", "\\r") for ln in lines]


def _text_diff(path, reb_bytes, pub_bytes) -> str:
    return "\n".join(difflib.unified_diff(
        _diff_lines(reb_bytes), _diff_lines(pub_bytes),
        f"rebuilt/{path}", f"published/{path}", n=3, lineterm=""))


def absent_directories(pi: dict, ri: dict) -> dict[str, list[str]]:
    """Release profile: {directory: [paths of the rebuilt non-directory members under it]} for
    every top-most directory that has such members in the rebuild and for which the published
    index ``pi`` has no member at or under it. ``pi`` and ``ri`` are ``_index`` results (paths
    relative to the shared top-level directory, which is never grouped)."""
    covered = set()  # every published path and all of its parent directories
    for p in pi:
        parts = p.split("/")
        for i in range(1, len(parts) + 1):
            covered.add("/".join(parts[:i]))
    groups: dict[str, list[str]] = {}
    for p, m in ri.items():
        if m.type == "dir" or p in pi:
            continue
        parts = p.split("/")
        for i in range(1, len(parts)):  # proper parent directories, top-most first
            d = "/".join(parts[:i])
            if d not in covered:
                groups.setdefault(d, []).append(p)
                break
    return groups


def _listed(rel: str) -> str:
    return "  " + rel.replace("\r", "\\r").replace("\n", "\\n")


def directory_difference(d: str, paths: list[str], ri: dict, profile: str) -> dict:
    """The one ``removed`` difference for directory ``d`` (``absent_directories``): path
    ``d/``; rebuilt_sha256 the sha256 of the sorted lines ``<path relative to d>\\0<member
    sha256>\\n`` over the members; features true if true for any member, size_delta minus the
    total size (a symbolic link counts as a file whose content is its target); the hunk says
    what it is and lists the relative paths, cut at the removed limit."""
    members = sorted((p[len(d) + 1:], ri[p]) for p in paths)
    lines = sorted("%s\0%s\n" % (rel, member_sha256(m)) for rel, m in members)
    total = sum(len(_content(m)) for _, m in members)
    n = len(members)
    head = ("(directory tracked in git and absent from the published tarball: %d file%s, %d bytes)"
            % (n, "" if n == 1 else "s", total))
    hunk = "\n".join([head] + [_listed(rel) for rel, _ in members])
    return {
        "id": "",
        "path": d + "/",
        "kind": "removed",
        "published_sha256": None,
        "rebuilt_sha256": hashlib.sha256("".join(lines).encode("utf-8", "surrogateescape")).hexdigest(),
        "features": {
            "build_path": any(build_path(p) for p in paths),
            "binary": any(_is_binary(_content(ri[p])) for p in paths),
            "executable": any(ri[p].type == "file" and bool(ri[p].mode & 0o111) for p in paths),
            "size_delta": -total,
        },
        "hunk": _truncate(hunk, hunk_limit("removed", profile)),
    }


def apply_hunk_budget(diffs: list[dict], budget: int = EVIDENCE_HUNK_BUDGET,
                      cut: int = BUDGET_CUT_LIMIT, first=None) -> list[dict]:
    """Release profile: keep hunks in full, smallest first (ties by path), while their running
    total stays within ``budget``; cut every remaining hunk to ``cut`` characters, ending in
    the truncation marker (a remaining hunk already that short is left as it is). In place.

    ``first`` (POST-HOC, the stock-copy rule only; None everywhere else, which is the order
    above): a predicate on a difference; those it holds for are taken first, smallest first among
    them, then the others in the order above. They count against the budget like the others."""
    if first is None:
        def order(d):
            return (len(d["hunk"]), d["path"])
    else:
        def order(d):
            return (0 if first(d) else 1, len(d["hunk"]), d["path"])
    used, fits = 0, True
    for d in sorted(diffs, key=order):
        n = len(d["hunk"])
        if fits and used + n <= budget:
            used += n
            continue
        fits = False
        d["hunk"] = _truncate(d["hunk"], cut)
    return diffs


def build_file_texts(members) -> list[tuple[str, str]]:
    """D-044: the build files of a published tarball as ``(path, text)``, sorted by path.

    Paths are relative to the single top-level directory of these members alone, so the
    quorum agent, which holds only the published tarball, finds the same files; the last entry
    of a name wins, as in the comparison. A build file is a regular file member (not a
    directory, symbolic link or hard link) for which ``build_path`` is true, with no NUL byte
    and at most ``MENTION_FILE_MAX_BYTES`` bytes. Its text is read as UTF-8, an invalid byte
    as U+FFFD."""
    idx = _index(members, _strip_prefix([members]))
    out = []
    for path, m in idx.items():
        if not _regular(m) or not build_path(path):
            continue
        if len(m.data) > MENTION_FILE_MAX_BYTES or b"\x00" in m.data:
            continue
        out.append((path, m.data.decode("utf-8", "replace")))
    return sorted(out)


def mention_name(path: str) -> str:
    """The name searched for a removed ``path``: its last component (for a grouped directory,
    ``<dir>/``, the directory's name without the slash)."""
    return path.rstrip("/").rsplit("/", 1)[-1]


def mention_pattern(name: str) -> re.Pattern:
    """``name`` as a whole file-name token (``_MENTION_BEFORE``, ``_MENTION_AFTER``)."""
    return re.compile(_MENTION_BEFORE + re.escape(name) + _MENTION_AFTER)


def removed_mentions(path: str, texts) -> list[str]:
    """D-044: the lines of the build files ``texts`` (``build_file_texts``) that name the
    removed ``path`` (``mention_name``, ``mention_pattern``), in order of file path and then
    line number (lines split at LF only, numbered from 1), each as ``"<file>:<line number>:
    <the line, stripped, cut to MENTION_LINE_CHARS characters>"``; a carriage return or line
    feed in the file path is shown as ``\\r`` or ``\\n``. At most ``MENTIONS_MAX`` lines;
    when more name it, a last entry ``"... and <n> more"``. Empty when none does."""
    name = mention_name(path)
    if not name:
        return []
    pattern = mention_pattern(name)
    found = []
    for f, text in texts:
        if name not in text:
            continue
        shown = f.replace("\r", "\\r").replace("\n", "\\n")
        for n, line in enumerate(text.split("\n"), 1):
            if pattern.search(line):
                found.append("%s:%d: %s" % (shown, n, line.strip()[:MENTION_LINE_CHARS]))
    if len(found) > MENTIONS_MAX:
        found = found[:MENTIONS_MAX] + ["... and %d more" % (len(found) - MENTIONS_MAX)]
    return found


def add_mentions(diffs: list[dict], published, profile: str = "exact") -> list[dict]:
    """Give every ``removed`` difference that the build files of ``published`` (a member list)
    name the key ``mentions`` (``removed_mentions``). Under the release profile a removed build
    file and a metadata difference (``always_searched``) are searched too and get the key even
    when nothing names them, as an empty list (D-052). The others get no key. In place."""
    searched = [d for d in diffs
                if d["kind"] == "removed" or always_searched(d["path"], d["kind"], profile)]
    if searched:
        texts = build_file_texts(published)
        for d in searched:
            found = removed_mentions(d["path"], texts)
            if found or always_searched(d["path"], d["kind"], profile):
                d["mentions"] = found
    return diffs


def build_backend(members) -> str | None:
    """D-052: the ``build-backend`` of the ``[build-system]`` table of the top-level
    ``pyproject.toml`` of a published tarball, from its members alone (paths relative to their
    single top-level directory, the last entry of a name winning, as in ``build_file_texts``).

    None unless that member is a regular file of at most ``MENTION_FILE_MAX_BYTES`` bytes that
    is UTF-8 and parses as TOML (``tomllib``), and the value is a string that
    ``BUILD_BACKEND_PATTERN`` matches in full. The value is text from the tarball; nothing is
    imported or run."""
    m = _index(members, _strip_prefix([members])).get(PYPROJECT)
    if not _regular(m) or len(m.data) > MENTION_FILE_MAX_BYTES:
        return None
    try:
        doc = tomllib.loads(m.data.decode("utf-8"))
    except Exception:  # not UTF-8, not TOML, or anything unexpected: no value
        return None
    table = doc.get("build-system")
    value = table.get("build-backend") if isinstance(table, dict) else None
    if isinstance(value, str) and BUILD_BACKEND_PATTERN.fullmatch(value):
        return value
    return None


def add_build_backend(diffs: list[dict], published, profile: str = "exact") -> list[dict]:
    """Under the release profile, give every removed build file (``removed_build_file``) the key
    ``build_backend`` (``build_backend`` of ``published``, a member list) when there is one
    (D-052). In place."""
    if profile != "release":
        return diffs
    targets = [d for d in diffs if removed_build_file(d["path"], d["kind"])]
    if targets:
        value = build_backend(published)
        if value is not None:
            for d in targets:
                d["build_backend"] = value
    return diffs


def _hard_link(m: Member | None) -> bool:
    return m is not None and m.type == "file" and bool(m.linkname)


def _special_note(m: Member) -> str:
    """The hunk text for a member that has no content of its own."""
    if m.type == "dir":
        return "(directory entry; it has no content of its own)"
    if m.type == "symlink":
        return "(symbolic link to %s)" % m.linkname
    if _hard_link(m):
        return "(hard link to %s; it is compared as an empty file, an extractor writes it with that member's content)" % m.linkname
    return "(%s; it has no content of its own)" % _what(m)


def _side_note(m: Member) -> str:
    """One side of a ``modified`` difference that involves a special member (``SPECIAL_KINDS``)
    or a hard link."""
    if m.type == "file" and not m.linkname:
        return "(%s, %d bytes)" % (_what(m), len(m.data))
    return _special_note(m)


def compare_members(published, rebuilt, *, profile: str | None = None,
                    normalised: list | None = None, explain: bool | None = None,
                    problems: list | None = None, stock=None,
                    stock_on: bool | None = None) -> list[dict]:
    """The differences between two member lists. When ``normalised`` is a list, each path that
    a deterministic explanation took out of the differences is appended to it, in path order,
    as ``{"path", "rule", "published_sha256", "rebuilt_sha256"}``, plus ``"source"`` for the
    rules ``dereferenced_symlink`` and ``stock_copy``. ``explain`` (default:
    ``config.explain_enabled``) switches on the rules of ``EXPLAIN_RULES``, under the release
    profile only and only when the two lists share a top-level directory.

    ``stock`` (a ``rebuild.stock.StockReference``, or None) and ``stock_on`` (default:
    ``config.stock_enabled``): the POST-HOC stock-copy rule (module docstring), applied only when
    both are given and on, under the same conditions as the explanations; otherwise ``stock`` is
    not read.

    When the published archive cannot be compared soundly (``archive_problems``), no explanation
    of any kind is applied, the setuptools stamp included, and when ``problems`` is a list the
    problems are appended to it."""
    profile = profile_or_default(profile)
    found = archive_problems(published)
    if problems is not None:
        problems.extend(found)
    prefix = _strip_prefix([published, rebuilt])
    explain = (not found and bool(prefix) and profile == "release" and explain_or_default(explain))
    stock = stock if (stock is not None and not found and bool(prefix) and profile == "release"
                      and stock_or_default(stock_on)) else None
    pi, ri = _index(published, prefix), _index(rebuilt, prefix)
    groups = absent_directories(pi, ri) if profile == "release" else {}
    grouped = {p for ps in groups.values() for p in ps}
    via_link: dict = {}   # R1: published path -> the rebuild path whose content it is
    links: set = set()    # R1b: links of the rebuild whose files the published tarball holds
    if explain:
        for p, m in pi.items():
            source = dereferenced_source(p, m, ri.get(p), ri)
            if source is not None:
                via_link[p] = source
        links = {q for q, m in ri.items() if dereferenced_link(q, pi.get(q), m, pi, ri, via_link)}
    diffs = []
    for path in sorted(set(pi) | set(ri)):
        if path in grouped:
            continue
        pub, reb = pi.get(path), ri.get(path)
        if profile == "release" and all(m is None or m.type == "dir" for m in (pub, reb)):
            continue  # a directory entry on one side or both: packaging noise
        pc = _content(pub) if pub else b""
        rc = _content(reb) if reb else b""
        meta = []
        if pub is None:
            kind = "removed"
        elif reb is None:
            kind = "added"
        elif pub.type != reb.type or pc != rc:
            kind = "modified"
            meta = _meta_lines(pub, reb, profile)
        else:
            meta = _meta_lines(pub, reb, profile)
            if not meta:
                continue
            kind = "metadata"
        if not found and _stamp_explains(path, kind, pub, reb, pc, rc, profile):
            if normalised is not None:
                normalised.append({"path": path, "rule": NORMALISED_RULE,
                                   "published_sha256": member_sha256(pub),
                                   "rebuilt_sha256": member_sha256(reb) if reb else None})
            continue
        entry = None
        if path in via_link:
            entry = {"path": path, "rule": SYMLINK_RULE, "published_sha256": member_sha256(pub),
                     "rebuilt_sha256": member_sha256(ri[via_link[path]]), "source": via_link[path]}
        elif path in links:
            entry = {"path": path, "rule": SYMLINK_RULE,
                     "published_sha256": member_sha256(pub) if pub else None,
                     "rebuilt_sha256": member_sha256(reb), "source": reb.linkname}
        elif explain and kind == "modified" and line_endings_only(path, pub, reb, pc, rc, meta):
            entry = {"path": path, "rule": LINE_ENDINGS_RULE, "published_sha256": member_sha256(pub),
                     "rebuilt_sha256": member_sha256(reb)}
        elif explain and kind == "modified" and pyproject_static_version(path, pub, reb, pc, rc, meta,
                                                                         prefix):
            entry = {"path": path, "rule": PYPROJECT_RULE, "published_sha256": member_sha256(pub),
                     "rebuilt_sha256": member_sha256(reb)}
        elif stock is not None and kind == "added" and stock.copy_of(path, pub) is not None:
            entry = {"path": path, "rule": STOCK_RULE, "published_sha256": member_sha256(pub),
                     "rebuilt_sha256": None, "source": stock.copy_of(path, pub).label}
        if entry is not None:
            if normalised is not None:
                normalised.append(entry)
            continue
        side = pub if pub is not None else reb
        side_bytes = pc if pub is not None else rc
        features = {
            "build_path": build_path(path),
            "binary": _is_binary(side_bytes),
            "executable": side.type == "file" and bool(side.mode & 0o111),
            "size_delta": len(pc) - len(rc),
        }
        if kind == "metadata":
            hunk = "\n".join(meta)
        else:
            if kind in ("added", "removed") and (side.type != "file" or _hard_link(side)):
                # A directory or link has no text to diff. Say what it is, so the
                # explainer is not left guessing about "a file with no content".
                hunk = _special_note(side)
            elif kind == "modified" and (SPECIAL_KINDS.intersection((pub.type, reb.type))
                                         or _hard_link(pub) or _hard_link(reb)):
                # A FIFO, a device, an unknown type or a hard link is read with no data: say so,
                # instead of an empty diff against the rebuild's content.
                hunk = "published: %s\nrebuilt: %s" % (_side_note(pub), _side_note(reb))
            elif _is_binary(pc) or _is_binary(rc):
                hunk = ""
            else:
                hunk = _text_diff(path, rc, pc)
            if meta:
                hunk = (hunk + "\n" if hunk else "") + "\n".join(meta)
        limit = difference_hunk_limit(path, kind, profile)
        extra = {}
        if stock is not None and kind == "added" and stock.candidates(path):
            # Not a copy of any stock file at this install path (checked above): marked, and its
            # hunk is against the stock copy. The path stays a difference.
            hunk, extra["stock"] = stock_difference(path, pub, stock.candidates(path), hunk)
            features[STOCK_FEATURE] = True
        elif explain and kind == "added":
            shortened = tracked_description(path, kind, pub, pc, ri, hunk, limit)
            if shortened is not None:  # the path stays a difference; only its hunk changes
                hunk, extra["tracked_description"] = shortened
        diffs.append({
            "id": "",
            "path": path,
            "kind": kind,
            "published_sha256": member_sha256(pub) if pub else None,
            "rebuilt_sha256": member_sha256(reb) if reb else None,
            "features": features,
            "hunk": _truncate(hunk, limit),
            **extra,
        })
    if groups:
        diffs.extend(directory_difference(d, ps, ri, profile) for d, ps in groups.items())
        diffs.sort(key=lambda x: x["path"])
    if profile == "release":
        if stock is not None:
            apply_hunk_budget(diffs, first=lambda d: bool(d["features"].get(STOCK_FEATURE)))
        else:
            apply_hunk_budget(diffs)
    add_mentions(diffs, published, profile)
    add_build_backend(diffs, published, profile)
    for i, d in enumerate(diffs, 1):
        d["id"] = f"d{i}"
    return diffs


def evidence_digest(differences) -> str:
    """sha256 of the rows ``[path, kind, published_sha256, rebuilt_sha256]`` sorted by path. A
    difference that has ``mentions`` (D-044) adds them as a fifth item of its row, so the
    digest of differences without that key is unchanged; an empty list adds nothing (D-052:
    whether a difference is searched follows from its path and kind). A difference that has
    ``build_backend`` (D-052) then adds ``{"build_backend": <value>}`` as the last item."""
    rows = sorted(
        ([d["path"], d["kind"], d["published_sha256"], d["rebuilt_sha256"]]
         + ([d["mentions"]] if d.get("mentions") else [])
         + ([{"build_backend": d["build_backend"]}] if d.get("build_backend") is not None else [])
         for d in differences),
        key=lambda r: r[0])
    blob = json.dumps(rows, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def compare(published_path, rebuilt_path, *, release, git_commit, profile: str | None = None,
            recipe: str | None = None, explain: bool | None = None, stock=None,
            stock_on: bool | None = None) -> dict:
    """The evidence object (the build brief, 6.3). Two optional keys, absent unless they apply, so
    toy evidence is unchanged: ``normalised`` (paths a deterministic explanation took out of
    the differences; an audit trail, not part of ``evidence_digest``) and ``rebuild_recipe``,
    ``"tracked_files"`` or ``"autoreconf"``, when ``recipe`` (``rebuild.make_dist.recipe``) says
    the rebuild is the commit's tracked files, or those plus what autoreconf generates (D-043).
    A difference may carry ``mentions`` (D-044, D-052) and ``build_backend`` (D-052).
    ``explain`` as in ``compare_members`` (default: ``config.explain_enabled``). A third optional
    key, ``archive_problems``, lists why the published archive cannot be compared soundly
    (``archive_problems``), when it cannot; no explanation is then applied. ``stock`` and
    ``stock_on``: the POST-HOC stock-copy rule, as in ``compare_members``."""
    if recipe is not None and recipe not in RECIPES:
        raise ValueError("unknown rebuild recipe %r" % (recipe,))
    normalised: list = []
    problems: list = []
    diffs = compare_members(read_tar_gz(published_path), read_tar_gz(rebuilt_path), profile=profile,
                            normalised=normalised, explain=explain, problems=problems,
                            stock=stock, stock_on=stock_on)
    ev = {
        "release": release,
        "git_commit": git_commit,
        "published_sha256": sha256_file(published_path),
        "rebuilt_sha256": sha256_file(rebuilt_path),
        "differences": diffs,
        "evidence_digest": evidence_digest(diffs),
    }
    if normalised:
        ev["normalised"] = normalised
    if recipe in NAMED_RECIPES:
        ev["rebuild_recipe"] = recipe
    if problems:
        ev["archive_problems"] = problems
    return ev


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rebuild.compare")
    ap.add_argument("published")
    ap.add_argument("rebuilt")
    ap.add_argument("--release", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--profile", choices=config.COMPARE_PROFILES, default=None,
                    help="comparison profile (default: RQ_COMPARE_PROFILE, else exact)")
    ap.add_argument("--recipe", choices=RECIPES, default=None,
                    help="how the rebuild was made (rebuild.make_dist.recipe); tracked_files "
                         "and autoreconf add rebuild_recipe to the evidence")
    ap.add_argument("--explain", choices=("on", "off"), default=None,
                    help="the explanations of explain or hold (%s), release profile only "
                         "(default: RQ_EXPLAIN, else off)" % ", ".join(EXPLAIN_RULES))
    a = ap.parse_args(argv)
    explain = None if a.explain is None else a.explain == "on"
    print(json.dumps(compare(a.published, a.rebuilt, release=a.release, git_commit=a.commit,
                             profile=a.profile, recipe=a.recipe, explain=explain), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
