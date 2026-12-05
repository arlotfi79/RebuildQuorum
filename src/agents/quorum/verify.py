"""Evidence checks for the quorum agent (the build brief, 6.6 steps 3 and 4).

The published tarball is read in memory with ``make_dist.read_tar_gz``; nothing from it is
extracted to disk or executed. The bytes are written once under
``config.artifacts_dir()/"work"/"quorum"/"published"`` because ``read_tar_gz`` takes a path.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from common import config
from common.nlip_io import fetch_bytes
from rebuild import compare, make_dist

KINDS = ("added", "removed", "modified", "metadata")
_META_FIELDS = ("mode", "mtime", "uid", "gid", "uname", "gname", "linkname")


def work_dir() -> Path:
    return config.artifacts_dir() / "work" / "quorum"


def member_content(m) -> bytes:
    """Content as compare.member_sha256 hashes it."""
    if m.type == "dir":
        return b""
    if m.type == "symlink":
        return m.linkname.encode("utf-8", "surrogateescape")
    return m.data


def _is_binary(b: bytes) -> bool:  # same rule as rebuild.compare
    if b"\x00" in b:
        return True
    try:
        b.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


@dataclass
class Published:
    sha256: str
    path: Path
    members: list
    _found: dict = field(default_factory=dict)
    _raw: dict | None = None
    _names: list | None = None
    _build_texts: list | None = None
    _backend: tuple | None = None

    def build_texts(self) -> list:
        """The published tarball's build files as ``rebuild.compare.build_file_texts`` gives
        them (computed once)."""
        if self._build_texts is None:
            self._build_texts = compare.build_file_texts(self.members)
        return self._build_texts

    def build_backend(self) -> str | None:
        """The published tarball's build backend as ``rebuild.compare.build_backend`` gives it
        (computed once; D-052)."""
        if self._backend is None:
            self._backend = (compare.build_backend(self.members),)
        return self._backend[0]

    def has_under(self, directory: str) -> bool:
        """Whether any member is at or under ``directory`` (a trailing slash is ignored),
        taken relative to the single top-level directory as compare reports paths, or by its
        full member name. The root, or an empty path, has everything under it."""
        d = directory.rstrip("/")
        if d in ("", "."):
            return True
        if self._names is None:
            prefix = compare._strip_prefix([self.members])
            names = set(compare._index(self.members, prefix))
            names.update(m.name.rstrip("/") for m in self.members)
            self._names = sorted(names)
        return any(n == d or n.startswith(d + "/") for n in self._names)

    def member(self, path: str):
        """Member at ``path`` relative to the single top-level directory (as compare reports
        paths), falling back to the full member name; None when absent."""
        if path not in self._found:
            m = compare.find_member(self.members, path)
            if m is None:
                if self._raw is None:
                    self._raw = {}
                    for mm in self.members:  # last entry wins, as in compare
                        self._raw[mm.name.rstrip("/") if mm.type == "dir" else mm.name] = mm
                m = self._raw.get(path)
            self._found[path] = m
        return self._found[path]


def load_published(tarball_url: str) -> Published:
    """Fetch and parse the published tarball (blocking; call through asyncio.to_thread)."""
    data = fetch_bytes(tarball_url)
    sha = hashlib.sha256(data).hexdigest()
    d = work_dir() / "published"
    d.mkdir(parents=True, exist_ok=True)
    path = d / ("%s.tar.gz" % sha)
    if not path.exists():
        tmp = d / (".%s.%d.%d.tmp" % (sha, os.getpid(), threading.get_ident()))
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return Published(sha, path, make_dist.read_tar_gz(path))


def _fmt(fld: str, v) -> str:  # as rebuild.compare formats metadata lines
    return "%04o" % v if fld == "mode" else str(v)


def _counts_under(profile: str, fld: str, rebuilt_value: str, m) -> bool:
    """Whether a ``field: rebuilt -> published`` line names a difference under ``profile``
    (as ``rebuild.compare.field_counts``; the rebuilt mode is read from the claim)."""
    if profile == "exact":
        return True
    if fld == "mode":
        try:
            return bool(int(rebuilt_value, 8) & 0o111) != bool(m.mode & 0o111)
        except ValueError:
            return False
    return fld in compare.RELEASE_META_FIELDS


def _check_metadata_hunk(m, hunk, profile: str = "exact") -> str | None:
    """A metadata claim's hunk lists ``field: rebuilt -> published``; check the published side.

    Under the ``release`` profile a line about a field that profile ignores (mtime, owner,
    group, permission bits that leave the executable bit alone) does not count, so a claim
    made only of such lines does not verify."""
    seen = 0
    for line in (hunk or "").splitlines():
        fld, sep, rest = line.partition(": ")
        if not sep or fld not in _META_FIELDS or " -> " not in rest:
            continue
        rebuilt_value, published_value = rest.rsplit(" -> ", 1)
        if not _counts_under(profile, fld, rebuilt_value, m):
            continue
        seen += 1
        if _fmt(fld, getattr(m, fld)) != published_value:
            return "published %s of the member is %s, claim says %s" % (
                fld, _fmt(fld, getattr(m, fld)), published_value)
    if not seen:
        if profile != "exact":
            return "metadata claim lists no field the %s comparison profile compares" % profile
        return "metadata claim lists no changed field"
    return None


def check_claim(pub: Published, claim) -> str | None:
    """None when the claim verifies against the published tarball, else the reason it does not.

    A claim verifies when the published member at its path has the claimed published_sha256,
    or, for ``removed``, when the path is absent and the claimed published_sha256 is null. A
    ``removed`` claim whose path ends in ``/`` is about a whole directory (the release
    profile's grouping in ``rebuild.compare``): it verifies when the published tarball has no
    member at or under that path and the claimed published_sha256 is null.
    The claim must also be self-consistent (an ``added`` claim has no rebuilt hash, a
    ``metadata`` claim has equal hashes and its listed published fields match the member).

    The comparison profile (``config.compare_profile``) is read at call time, as
    ``rebuild.compare`` reads it: under ``release`` an ``added`` or ``metadata`` claim about a
    published directory entry does not verify, because that profile does not compare
    directory entries, and a metadata claim must list a field the profile compares.
    """
    if not isinstance(claim, dict):
        return "claim is not an object"
    path, kind = claim.get("path"), claim.get("kind")
    ps, rs = claim.get("published_sha256"), claim.get("rebuilt_sha256")
    if not isinstance(path, str) or not path:
        return "claim has no path"
    if kind not in KINDS:
        return "unknown kind %r" % (kind,)
    profile = config.compare_profile()
    m = pub.member(path)
    if (profile == "release" and m is not None and m.type == "dir"
            and kind in ("added", "metadata")):
        return ("%s is a directory entry, which the release comparison profile does not compare"
                % path)
    if kind == "removed":
        if path.endswith("/"):
            if pub.has_under(path):
                return "the published tarball has a member at or under %s" % path
        elif m is not None:
            return "%s is present in the published tarball" % path
        if ps is not None:
            return "removed claim for %s carries a published hash" % path
        if rs is None:
            return "removed claim for %s carries no rebuilt hash" % path
        return None
    if m is None:
        return "%s is not in the published tarball" % path
    actual = compare.member_sha256(m)
    if ps != actual:
        return "published %s has sha256 %s, claim says %s" % (path, actual[:12], str(ps)[:12])
    if kind == "added" and rs is not None:
        return "added claim for %s carries a rebuilt hash" % path
    if kind in ("modified", "metadata") and rs is None:
        return "%s claim for %s carries no rebuilt hash" % (kind, path)
    if kind == "metadata":
        if rs != ps:
            return "metadata claim for %s has different content hashes" % path
        why = _check_metadata_hunk(m, claim.get("hunk"), profile)
        if why:
            return "%s: %s" % (path, why)
    return None


def description_form(claim: dict) -> bool:
    """Whether a claim says its hunk has the form of the rule ``description_from_tracked_files``
    (``rebuild.compare.tracked_description``): it carries the key ``tracked_description``. A claim
    without the key is taken as hunks always were, so evidence from before the rule is read as
    it was."""
    return claim.get("tracked_description") is not None


def claim_hunk(pub: Published, claim: dict) -> tuple[str, bool]:
    """The hunk of a trusted claim as the union takes it, and whether it counts as cut.

    A claim without ``tracked_description`` (``description_form``) is taken as it is, cut when
    ``rebuild.compare.hunk_truncated`` says so. One with it is checked against the published
    tarball we hold (``rebuild.compare.description_hunk_problem``: the rule's trigger holds for
    our copy, the key is well-formed, the body's length and sha256 are our copy's, and the hunk
    is exactly our copy's head in full and the marker line for those values; that the pieces are
    files of the rebuild cannot be checked here). When it verifies it is taken as it is, not cut.
    When it does not, the claim is treated as before the rule existed: for an added member the
    hunk is the one the comparison gives it with no explanation applied
    (``rebuild.compare.added_hunk``, computed from our copy), and any other claim counts as cut."""
    hunk = claim.get("hunk") or ""
    if not description_form(claim):
        return hunk, compare.hunk_truncated(claim.get("hunk"))
    path, kind = claim.get("path"), claim.get("kind")
    m = pub.member(path) if isinstance(path, str) else None
    if compare.description_hunk_problem(path, kind, m, hunk, claim.get("tracked_description"),
                                        config.compare_profile()) is None:
        return hunk, False
    if kind == "added" and m is not None:
        own = compare.added_hunk(path, m, config.compare_profile())
        return own, compare.hunk_truncated(own)
    return hunk, True


def claim_key(claim: dict) -> tuple:
    return (claim["path"], claim["kind"], claim.get("published_sha256"), claim.get("rebuilt_sha256"))


def published_features(pub: Published, path: str, kind: str) -> dict:
    """Features the quorum agent can compute itself from the published tarball.

    build_path always; for a difference with a published member also binary and executable
    (rebuild.compare takes them from the published side), and size_delta for ``added``
    (nothing on the rebuilt side) and ``metadata`` (equal content).

    So for every difference the floor rule can cover (added, modified, metadata: a published
    member exists) the three features it reads are the quorum agent's own, and no rebuilder
    can switch them off. ``binary`` counts whatever the size change. A removed difference
    gets only build_path here; the floor rule never covers it. The fourth condition of the
    floor rule, a truncated hunk, is not a feature: policy takes it from the trusted claims'
    hunks. For a removed directory (path ending in ``/``) the published tarball has nothing,
    so all three booleans are false here."""
    if kind == "removed" and path.endswith("/"):
        return {"build_path": False, "binary": False, "executable": False}
    f = {"build_path": compare.build_path(path)}
    m = pub.member(path) if kind != "removed" else None
    if m is not None:
        content = member_content(m)
        f["binary"] = _is_binary(content)
        f["executable"] = m.type == "file" and bool(m.mode & 0o111)
        if kind == "added":
            f["size_delta"] = len(content)
        elif kind == "metadata":
            f["size_delta"] = 0
    return f


def published_mentions(pub: Published, path: str, kind: str) -> list[str]:
    """For a ``removed`` difference, and under the release profile also a metadata difference
    (D-052), the lines of the published tarball's build files that name it, computed here from
    the tarball the quorum agent holds (``rebuild.compare.removed_mentions``, D-044); empty for
    any other difference. The judge is shown these, never the lines a rebuilder claims, and the
    union digest covers them, so a rebuilder that reports other lines has a digest that differs
    from the union's."""
    if kind != "removed" and not compare.always_searched(path, kind, config.compare_profile()):
        return []
    return compare.removed_mentions(path, pub.build_texts())


def published_facts(pub: Published, path: str, kind: str) -> dict:
    """The published-side facts of a union difference, computed here from the published tarball
    and the difference's path and kind, as ``rebuild.compare`` gives them to an honest rebuilder
    under the profile in force (``config.compare_profile``): ``mentions`` (``published_mentions``)
    when there is at least one line, or, under the release profile, always for a removed build
    file and a metadata difference (D-052, ``compare.always_searched``), as an empty list when
    nothing names it; and ``build_backend`` for a removed build file under the release profile
    when the published ``pyproject.toml`` names one (``compare.build_backend``). The judge is shown
    these and the union digest covers them; nothing a rebuilder claims enters them."""
    profile = config.compare_profile()
    out = {}
    found = published_mentions(pub, path, kind)
    if found or compare.always_searched(path, kind, profile):
        out["mentions"] = found
    if profile == "release" and compare.removed_build_file(path, kind):
        value = pub.build_backend()
        if value is not None:
            out["build_backend"] = value
    return out


def git_tracked_files(git_url: str, commit: str, paths) -> dict[str, tuple[str, bytes]]:
    """For the switch RQ_PAIR_TRUST only (``policy.pair_trust``): the files git tracks at
    ``commit`` at each of ``paths`` (relative to the repository's root, which is where the
    tracked-files recipe packs them below the tarball's top-level directory), as
    ``path -> (mode, content)`` with ``mode`` as ``git ls-tree`` gives it (``100644``,
    ``100755``, ``120000``). A path git does not track as a blob is left out. The repository is
    cloned without a checkout into a temporary directory under ``work_dir()``, as
    ``rebuild.make_dist`` clones it, and read with ``git ls-tree`` and ``git cat-file --batch``:
    nothing is checked out, built or run. Blocking; raises RuntimeError when git fails.
    POST-HOC (with the switch): the quorum agent did not read git before."""
    want = {p for p in paths if isinstance(p, str) and p}
    if not want:
        return {}
    repo = str(git_url)
    if "://" not in repo:
        repo = str(Path(repo).resolve())
    base = work_dir() / "git"
    base.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="pair-", dir=base))
    env = make_dist._git_env()
    try:
        checkout = tmp / "checkout"
        make_dist._run(make_dist._GIT + ["clone", "-q", "--no-checkout", repo, str(checkout)],
                       str(tmp), env, "git clone")
        listing = make_dist._run_bytes(make_dist._GIT + ["ls-tree", "-r", "-z", "--full-tree", commit],
                                       str(checkout), env, "git ls-tree")
        found = {}
        for rec in listing.split(b"\0"):
            if not rec:
                continue
            head, _, raw = rec.partition(b"\t")
            mode, typ, oid = head.decode("ascii").split(" ")
            path = raw.decode("utf-8", "surrogateescape")
            if typ == "blob" and path in want:
                found[path] = (mode, oid)
        if not found:
            return {}
        oids = sorted({oid for _, oid in found.values()})
        out = make_dist._run_bytes(make_dist._GIT + ["cat-file", "--batch"], str(checkout), env,
                                   "git cat-file", stdin=("\n".join(oids) + "\n").encode("ascii"))
        blobs, pos = {}, 0
        for oid in oids:
            nl = out.index(b"\n", pos)
            got, typ, size = out[pos:nl].decode("ascii").split(" ")
            if got != oid or typ != "blob":
                raise RuntimeError("git cat-file returned %s %s for %s" % (got, typ, oid))
            blobs[oid] = out[nl + 1:nl + 1 + int(size)]
            pos = nl + 1 + int(size) + 1
        return {p: (mode, blobs[oid]) for p, (mode, oid) in found.items()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def same_as_git(pub: Published, claim: dict, tracked: dict) -> str | None:
    """For the switch RQ_PAIR_TRUST only (``policy.pair_trust``): None when the published member
    that a verified ``claim`` names is the file git tracks at that path (``tracked``, from
    ``git_tracked_files``), else why it is not. It is when the claim's kind is ``modified``,
    ``added`` or ``metadata`` (a published member exists), the member is a regular file and no
    hard link, git tracks a regular file there (mode ``100644`` or ``100755``, not a link), the
    bytes are equal, and so is the executable bit. Then the file a release would ship at that
    path is the committed source, whatever any rebuilder says about the rebuild."""
    path, kind = claim.get("path"), claim.get("kind")
    if kind not in ("modified", "added", "metadata") or not isinstance(path, str) or path.endswith("/"):
        return "a %s claim is never discarded" % kind
    m = pub.member(path)
    if m is None or m.type != "file" or m.linkname:
        return "the published member is not a regular file"
    got = tracked.get(path)
    if got is None:
        return "git does not track a file at this path at the release commit"
    mode, data = got
    if mode not in ("100644", "100755"):
        return "git tracks no regular file at this path (mode %s)" % mode
    if data != m.data:
        return "the published bytes are not those git tracks at the release commit"
    if (mode == "100755") != bool(m.mode & 0o111):
        return "the published executable bit is not the one git records"
    return None


@dataclass
class ReportCheck:
    name: str
    verified: list = field(default_factory=list)      # claims that verified
    unverified: list = field(default_factory=list)    # (claim, reason)
    problems: list = field(default_factory=list)      # reasons this rebuilder is an outlier
    own_digest: str = ""                              # digest recomputed from its own list


def check_report(pub: Published, name: str, evidence: dict) -> ReportCheck:
    rc = ReportCheck(name)
    if evidence.get("published_sha256") != pub.sha256:
        rc.problems.append("its evidence names published tarball %s, but the tarball is %s"
                           % (str(evidence.get("published_sha256"))[:12], pub.sha256[:12]))
    diffs = evidence.get("differences") or []
    for c in diffs:
        why = check_claim(pub, c)
        if why is None:
            rc.verified.append(c)
        else:
            rc.unverified.append((c, why))
    if rc.unverified:
        rc.problems.append("%d claimed difference(s) do not verify against the published "
                           "tarball (%s)" % (len(rc.unverified), rc.unverified[0][1]))
    try:
        rc.own_digest = compare.evidence_digest(diffs)
    except (KeyError, TypeError):
        rc.own_digest = ""
        rc.problems.append("its difference list cannot be digested")
    if rc.own_digest and evidence.get("evidence_digest") != rc.own_digest:
        rc.problems.append("its stated evidence_digest does not match its own difference list")
    return rc
