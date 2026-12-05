"""The stock-copy rule of ``rebuild.compare`` (switch RQ_STOCK, ``config.stock_enabled``, default
off): manifests of pinned upstream tool releases, the per-release pin that selects them, and the
in-memory reference of stock files that the comparison checks added files against.

POST-HOC. This rule was designed after looking at the backdoored xz releases 5.6.0 and 5.6.1
(CVE-2024-3094, ``verification/xz_demo.py``, ``data/real/README.md``), where the macro that
starts the payload, ``m4/build-to-host.m4``, is a tampered copy of a file that GNU gettext's
autopoint installs, and where every other file autopoint installs is shipped unchanged. It is a
demonstration on one known case, chosen after the fact, not a result of the system that was
tested; it is off by default and off in every reported run, and with it off (or with no
reference passed) the comparison is byte for byte what it was before.

What the comparison does with a reference (``rebuild.compare.compare_members``, release profile,
shared top-level directory, an archive without problems, switch on):

- ``stock_copy`` (explained): an ``added`` regular file whose path is the install path of an
  entry of a pinned manifest and whose bytes have that entry's sha256 and size, with the same
  state of the executable bit, is not a difference. It is listed under ``normalised`` with rule
  ``stock_copy`` and ``source`` ``<manifest>:<path in the tool's distribution>``.
- ``differs_from_stock`` (marked): an ``added`` member at such an install path that is not
  explained stays a difference. Its features get ``differs_from_stock: true``, it carries the key
  ``stock`` (manifest, path in the tool's distribution, sha256, size, executable bit of the stock
  copy), and its hunk is the diff against the stock copy instead of against nothing, so that the
  lines the stock file does not have are what the evidence shows. The floor rule of the quorum
  agent (``agents.quorum.policy.floor_rule``) covers a difference with that feature whatever its
  path, so with the floor on it is held whatever a model says. (In the agent system no task
  carries a pin and no rebuilder passes a reference, and the quorum agent's union differences
  carry four features, not this one: there the rule changes nothing.)

What it does not check: whether the package needs an explained stock file at all. A stock script
that a tampered build file calls is explained; the tampered build file stays a difference.

Decisions, and why:

- Where the manifests live: ``data/real/stock/<tool>-<version>.json`` (``MANIFEST_DIR``), one
  per tool release, made by ``verification/stock_manifest.py`` from the tool's release tarball
  read in memory, never written by hand. Each lists, per file, the install path (a template with
  ``{aux}``, ``{m4}`` or ``{po}`` for the package's auxiliary, macro and po directories), the path
  in the tool's distribution (with the inner archive for gettext's autopoint archive), sha256,
  size and executable bit; and the tarball's URL, sha256, size and how that sha256 was checked
  against published sources. The bytes are not in the manifest: the hunk against a stock copy
  needs them, so ``load_reference`` reads them from the tool tarball (under ``tools_dir``, sha256
  checked against the manifest), in memory, and checks every file's sha256 and size again.
- How a release selects them: pinned per release in the releases file (key ``stock`` of a
  release: ``manifests``, the names in order of preference, and ``dirs``, the three directories
  read from ``configure.ac`` in git at the commit), never guessed from the published tarball.
  The tarball is what is under test and its author controls every claim in it: a version string
  in ``m4/gettext.m4`` or ``configure`` could name a tool release whose stock files suit the
  author, or a release we have no manifest for, and a tarball could move its files to install
  paths of its choosing. A pin is chosen before the comparison, as the toolchain of the
  autoreconf recipe is (``data/real/toolchains.yaml``). That the xz pins name gettext 0.22.4,
  Automake 1.16.5 and Autoconf 2.72 was read from the tarballs' own version strings by a person;
  the comparison does not read them.
- Explained files are taken out of the differences, as the setuptools stamp and the other
  explanations are, not kept and marked. A stock ``install-sh`` or ``config.guess`` is code that
  runs at build time, so this is a real weakening of the floor rule for those files; the
  argument for it is byte equality to a file of a pinned, hash-checked upstream release, which
  is what an ``autoreconf -fi`` with that exact tool would have copied, and what the autoreconf
  recipe of the rebuild already accepts without a difference. Nothing weaker than byte equality
  at the install path explains a file.
- The install path, not the base name: a file is matched only at the path the tool installs it
  to in this package. A project's own ``compile`` or ``missing`` elsewhere, or a stock file put
  where it is read in another role (a stock ``Makefile.in.in`` as a ``Makefile.in``), is not
  explained and not diffed against an unrelated stock file. An attacker who moves the tampered
  file to another path loses nothing here: it is then an ordinary added file, as without the
  rule.
- Two pinned manifests may install different files at the same path (Automake and Autoconf both
  ship ``install-sh``, ``config.guess`` and ``config.sub``; ``autoreconf -fi`` keeps the newer by
  its timestamp line). Bytes equal to any of them explain the file; otherwise the hunk is the
  diff against the candidate it is shortest against, the first in pin order on a tie.

Trust this adds, beyond what the comparison already trusts: the manifests and the script that
made them; the tool tarballs, whose sha256 was checked against published sources when the
manifests were made (the GPG signatures were not checked: no gpg here); the upstream tools'
files themselves (a stock file with a flaw upstream is explained as stock); the person who pins a
release to manifests and directories; and git's ``configure.ac`` for those directories. What it
cannot see: a generated file (``configure``, ``aclocal.m4``, ``Makefile.in``) is no stock copy,
so it stays a difference; and a tool release with no manifest (xz's libtool, an unreleased
snapshot) leaves its files as ordinary added differences.

Standard library and ``yaml`` only. Tarballs are read in memory (``tarfile`` on a ``BytesIO``):
nothing is extracted or run.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_DIR = ROOT / "data" / "real" / "stock"
FORMAT = "rebuild-quorum-stock/1"
STOCK_RULE = "stock_copy"
STOCK_FEATURE = "differs_from_stock"
# The package directories an install path may start with, as ``{aux}/``, ``{m4}/`` or ``{po}/``.
DIRS = ("aux", "m4", "po")
_NAME = re.compile(r"[a-z0-9][a-z0-9.+_-]{0,80}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_PLACEHOLDER = re.compile(r"\{([a-z0-9]+)\}")


class StockError(ValueError):
    """A manifest, a pin or a tool tarball is malformed or does not have its pinned hash."""


@dataclass(frozen=True)
class StockFile:
    """One file of a pinned tool release at its install path in this package."""
    manifest: str
    install: str
    source: str
    sha256: str
    size: int
    executable: bool
    data: bytes

    @property
    def label(self) -> str:
        return "%s:%s" % (self.manifest, self.source)

    def info(self) -> dict:
        """The difference key ``stock`` for a file marked ``differs_from_stock``."""
        return {"rule": STOCK_RULE, "manifest": self.manifest, "source": self.source,
                "sha256": self.sha256, "size": self.size, "executable": self.executable}


class StockReference:
    """The stock files of a release's pinned manifests, by install path (pin order kept)."""

    def __init__(self, files: list[StockFile], manifests: list[dict]):
        self.by_path: dict[str, list[StockFile]] = {}
        for f in files:
            self.by_path.setdefault(f.install, []).append(f)
        self.manifests = [{"name": m["name"], "tarball_sha256": m["tarball"]["sha256"]} for m in manifests]

    def __len__(self) -> int:
        return sum(len(v) for v in self.by_path.values())

    def candidates(self, path: str) -> list[StockFile]:
        return list(self.by_path.get(path, ()))

    def copy_of(self, path: str, member) -> StockFile | None:
        """The stock file that the regular file ``member`` at ``path`` is a byte copy of (same
        sha256 and size, same state of the executable bit), or None."""
        if member is None or member.type != "file" or member.linkname:
            return None
        sha = hashlib.sha256(member.data).hexdigest()
        exe = bool(member.mode & 0o111)
        for f in self.by_path.get(path, ()):
            if f.sha256 == sha and f.size == len(member.data) and f.executable == exe:
                return f
        return None


# ---------------------------------------------------------------- manifests

def _normal_rel(p: str) -> bool:
    return bool(p) and not p.startswith("/") and "\\" not in p and all(
        part not in ("", ".", "..") for part in p.split("/"))


def manifest_name(tool: str, version: str) -> str:
    return "%s-%s" % (tool, version)


def manifest_path(name: str, manifest_dir=None) -> Path:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise StockError("bad manifest name %r" % (name,))
    return Path(manifest_dir or MANIFEST_DIR) / (name + ".json")


def check_manifest(m: dict, where: str = "manifest") -> dict:
    """``m`` if it is a well-formed manifest (``FORMAT``), else StockError."""
    def bad(why):
        raise StockError("%s: %s" % (where, why))
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        bad("format is not %s" % FORMAT)
    for k in ("tool", "version", "name"):
        if not isinstance(m.get(k), str) or not m[k]:
            bad("%s missing" % k)
    if m["name"] != manifest_name(m["tool"], m["version"]) or not _NAME.fullmatch(m["name"]):
        bad("name is not <tool>-<version>")
    t = m.get("tarball")
    if not isinstance(t, dict) or not isinstance(t.get("url"), str) or not t["url"].startswith("https://"):
        bad("tarball.url must be https")
    if not isinstance(t.get("file"), str) or "/" in t["file"] or not t["file"].endswith((".tar.xz", ".tar.gz")):
        bad("tarball.file must be a .tar.xz or .tar.gz name")
    if not isinstance(t.get("sha256"), str) or not _HEX64.fullmatch(t["sha256"]):
        bad("tarball.sha256 must be 64 lowercase hex digits")
    if not isinstance(t.get("size"), int) or t["size"] <= 0:
        bad("tarball.size must be a positive integer")
    files = m.get("files")
    if not isinstance(files, list) or not files:
        bad("files must be a non-empty list")
    seen = set()
    for f in files:
        if not isinstance(f, dict):
            bad("a file entry is not an object")
        inst = f.get("install")
        if not isinstance(inst, str) or inst in seen:
            bad("install %r missing or listed twice" % (inst,))
        seen.add(inst)
        names = _PLACEHOLDER.findall(inst)
        if names and (len(names) > 1 or not inst.startswith("{%s}/" % names[0]) or names[0] not in DIRS):
            bad("install %r: a placeholder must be one of %s, at the start" % (inst, DIRS))
        if not _normal_rel(_PLACEHOLDER.sub("x", inst)):
            bad("install %r is not a normal relative path" % inst)
        if not isinstance(f.get("path"), str) or not _normal_rel(f["path"]):
            bad("path of %s is not a normal relative path" % inst)
        if f.get("archive") is not None and (not isinstance(f["archive"], str) or not _normal_rel(f["archive"])):
            bad("archive of %s is not a normal relative path" % inst)
        if not isinstance(f.get("sha256"), str) or not _HEX64.fullmatch(f["sha256"]):
            bad("sha256 of %s" % inst)
        if not isinstance(f.get("size"), int) or f["size"] < 0:
            bad("size of %s" % inst)
        if not isinstance(f.get("executable"), bool):
            bad("executable of %s must be true or false" % inst)
    return m


def load_manifest(name: str, manifest_dir=None) -> dict:
    p = manifest_path(name, manifest_dir)
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StockError("manifest %s cannot be read: %s" % (p, e)) from e
    check_manifest(m, str(p))
    if m["name"] != name:
        raise StockError("%s: names %s, not %s" % (p, m["name"], name))
    return m


def install_path(template: str, dirs: dict) -> str:
    """``template`` with its placeholder replaced by the package's directory (``.`` is the top)."""
    m = _PLACEHOLDER.match(template)
    if not m:
        return template
    d = dirs[m.group(1)]
    rest = template[m.end() + 1:]
    return rest if d == "." else "%s/%s" % (d, rest)


# ---------------------------------------------------------------- pins

def check_pin(pin, where: str = "stock pin") -> dict:
    """A release's ``stock`` entry: ``{"manifests": [name, ...], "dirs": {aux, m4, po}}``."""
    if not isinstance(pin, dict) or set(pin) != {"manifests", "dirs"}:
        raise StockError("%s: must have exactly the keys manifests and dirs" % where)
    names = pin["manifests"]
    if (not isinstance(names, list) or not names or len(set(names)) != len(names)
            or not all(isinstance(n, str) and _NAME.fullmatch(n) for n in names)):
        raise StockError("%s: manifests must be a non-empty list of distinct names" % where)
    dirs = pin["dirs"]
    if not isinstance(dirs, dict) or set(dirs) != set(DIRS):
        raise StockError("%s: dirs must name exactly %s" % (where, ", ".join(DIRS)))
    for k, v in dirs.items():
        if not isinstance(v, str) or not (v == "." or _normal_rel(v)):
            raise StockError("%s: dirs.%s must be a normal relative path or ." % (where, k))
    return pin


def release_pins(releases_file) -> dict:
    """{(project, version): pin} for every release of a releases file with a ``stock`` entry
    (``check_pin``); releases without one are left out."""
    import yaml
    with open(releases_file, encoding="utf-8") as f:
        spec = yaml.safe_load(f) or {}
    out = {}
    for proj in spec.get("projects") or []:
        for rel in proj.get("releases") or []:
            if rel.get("stock") is not None:
                key = (str(proj.get("name")), str(rel.get("version")))
                out[key] = check_pin(rel["stock"], "%s: %s %s stock" % (releases_file, *key))
    return out


# ---------------------------------------------------------------- tool tarballs, in memory

def tool_tarball(tools_dir, manifest: dict) -> Path:
    return Path(tools_dir) / manifest["tarball"]["file"]


def _open_tar(data: bytes) -> tarfile.TarFile:
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:*")


def read_members(data: bytes, wanted: set) -> dict:
    """{name: (bytes, mode)} of the regular-file members of the tar archive ``data`` (any
    compression tarfile reads) whose names are in ``wanted``; read in memory, nothing extracted.
    A name that occurs twice, or a wanted name that is not a regular file, is a StockError."""
    out = {}
    with _open_tar(data) as tf:
        for m in tf:
            if m.name not in wanted:
                continue
            if m.name in out or not m.isreg():
                raise StockError("member %s occurs twice or is not a regular file" % m.name)
            f = tf.extractfile(m)
            out[m.name] = (f.read(), m.mode)
    return out


def manifest_bytes(manifest: dict, tarball: bytes) -> dict:
    """{install template: (bytes, mode)} of every file of ``manifest``, read from the tool
    tarball's bytes (sha256 and size checked against the manifest, for the tarball and for every
    file). A StockError on any mismatch."""
    t = manifest["tarball"]
    got = hashlib.sha256(tarball).hexdigest()
    if got != t["sha256"] or len(tarball) != t["size"]:
        raise StockError("%s: the tool tarball has sha256 %s and %d bytes, the manifest pins %s and %d"
                         % (manifest["name"], got, len(tarball), t["sha256"], t["size"]))
    outer = {f["path"] for f in manifest["files"] if not f.get("archive")}
    outer |= {f["archive"] for f in manifest["files"] if f.get("archive")}
    top = read_members(tarball, outer)
    inner: dict = {}
    for a in sorted({f["archive"] for f in manifest["files"] if f.get("archive")}):
        if a not in top:
            raise StockError("%s: archive %s is not in the tool tarball" % (manifest["name"], a))
        inner[a] = read_members(top[a][0], {f["path"] for f in manifest["files"] if f.get("archive") == a})
    out = {}
    for f in manifest["files"]:
        src = inner[f["archive"]] if f.get("archive") else top
        if f["path"] not in src:
            raise StockError("%s: %s is not in the tool tarball" % (manifest["name"], f["path"]))
        data, mode = src[f["path"]]
        if hashlib.sha256(data).hexdigest() != f["sha256"] or len(data) != f["size"] \
                or bool(mode & 0o111) != f["executable"]:
            raise StockError("%s: %s does not have the manifest's sha256, size or executable bit"
                             % (manifest["name"], f["path"]))
        out[f["install"]] = (data, mode)
    return out


def source_of(f: dict) -> str:
    """The path of a manifest file in the tool's distribution (``archive!path`` when inside an
    inner archive)."""
    return "%s!%s" % (f["archive"], f["path"]) if f.get("archive") else f["path"]


def load_reference(pin: dict, tools_dir, manifest_dir=None) -> StockReference:
    """The stock reference of a release: every file of the pinned manifests (``check_pin``) at
    its install path in this package, with its bytes read from the tool tarballs under
    ``tools_dir``. A StockError when a manifest or tarball is missing or does not match."""
    check_pin(pin)
    files, manifests = [], []
    for name in pin["manifests"]:
        m = load_manifest(name, manifest_dir)
        p = tool_tarball(tools_dir, m)
        if not p.is_file():
            raise StockError("the tool tarball %s of %s is not downloaded" % (p, name))
        data = manifest_bytes(m, p.read_bytes())
        for f in m["files"]:
            b, _ = data[f["install"]]
            path = install_path(f["install"], pin["dirs"])
            if not _normal_rel(path):
                raise StockError("%s: install path %s is not a normal relative path" % (name, path))
            files.append(StockFile(manifest=name, install=path, source=source_of(f), sha256=f["sha256"],
                                   size=f["size"], executable=f["executable"], data=b))
        manifests.append(m)
    return StockReference(files, manifests)
