"""Make the stock manifests of ``rebuild.stock`` from the GNU tool release tarballs.

    python verification/stock_manifest.py [NAME ...] [--tools output/artifacts/xz/tools]
        [--out data/real/stock] [--check]

POST-HOC: the manifests serve the stock-copy rule (switch RQ_STOCK), which was designed after
looking at the backdoored xz releases. They are not inputs of any reported run.

For each tool release of ``TOOLS`` (all, or the NAMEs given):

1. the tarball is downloaded from ftp.gnu.org (https, ``testset.fetch_real.download_verified``)
   into ``--tools`` unless it is there, and kept only when it has the sha256 pinned below. That
   sha256 was taken from published sources, not from the download: ``checks`` lists them, and the
   script checks every value it can recompute (the base64 SHA-256 of a GNU announcement, a SHA-1,
   an MD5) against the downloaded bytes and stops on any mismatch. No GPG signature is checked
   (no gpg here);
2. the tarball is read in memory (``tarfile`` on the bytes; nothing is extracted or run), and the
   files the tool copies into a package are selected as ``files`` says, with the path the tool
   installs each to (``rebuild.stock`` templates ``{aux}/``, ``{m4}/``, ``{po}/``);
3. ``data/real/stock/<name>.json`` is written (sorted, the same bytes on every run), or with
   ``--check`` compared with the file there (exit 1 when it differs).

Which files each tool installs, and where, is read from the tool's own source (cited per tool in
``installer``). libtool is not here: the xz tarballs name ``2.4.7.4-1ec8f-dirty``, an unreleased
git snapshot with local changes, which no release tarball holds.

Exit 0 when done, 1 when ``--check`` finds a difference, 2 when a download or a check fails.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from rebuild import stock  # noqa: E402
from testset import fetch_real  # noqa: E402

DEFAULT_TOOLS = ROOT / "output" / "artifacts" / "xz" / "tools"
MAX_BYTES = 64 * 1024 * 1024
POST_HOC = ("POST-HOC: made for the stock-copy rule of rebuild.compare (switch RQ_STOCK), which was "
            "designed after looking at the backdoored xz releases 5.6.0 and 5.6.1; not an input of any "
            "reported run.")

# Automake 1.16.5, lib/local.mk: dist_script_DATA, the scripts "automake --add-missing" copies.
AUTOMAKE_SCRIPTS = ("config.guess", "config.sub", "install-sh", "mdate-sh", "missing", "mkinstalldirs",
                    "ylwrap", "depcomp", "compile", "py-compile", "ar-lib", "test-driver", "tap-driver.sh")
# Autoconf 2.72, lib/local.mk: AUXSCRIPTS, installed to $(pkgdatadir)/build-aux.
AUTOCONF_SCRIPTS = ("config.guess", "config.sub", "install-sh")

TOOLS = {
    "gettext-0.22.4": {
        "tool": "gettext", "version": "0.22.4",
        "url": "https://ftp.gnu.org/gnu/gettext/gettext-0.22.4.tar.xz",
        "sha256": "29217f1816ee2e777fa9a01f9956a14139c0c23cc1b20368f06b2888e8a34116",
        "checks": [
            {"what": "sha256", "value": "29217f1816ee2e777fa9a01f9956a14139c0c23cc1b20368f06b2888e8a34116",
             "source": "Buildroot 2024.02, package/gettext-gnu/gettext-gnu.hash (\"Locally calculated\"), "
                       "https://raw.githubusercontent.com/buildroot/buildroot/2024.02/package/gettext-gnu/gettext-gnu.hash"},
            {"what": "md5", "value": "2d8507d003ef3ddd1c172707ffa97ed8",
             "source": "Linux From Scratch 12.1, https://www.linuxfromscratch.org/lfs/view/12.1/chapter03/packages.html"},
        ],
        "unchecked": "No GNU announcement with checksums was found for this bug-fix release (the Savannah "
                     "news item of 2023-11-19 lists none); the .sig was not checked (no gpg).",
        "installer": "autopoint (gettext-tools/misc/autopoint.in, func_destfile) copies the files of its own "
                     "version's directory of gettext-tools/misc/archive.dir.tar when configure.ac has "
                     "AM_GNU_GETTEXT_REQUIRE_VERSION: config.rpath and mkinstalldirs to the auxiliary "
                     "directory, m4/* to the macro directory, po/* to each po directory, anything else at "
                     "its own path. func_compare does not replace an existing .m4 file whose serial "
                     "number is at least its own.",
        "archive": "gettext-0.22.4/gettext-tools/misc/archive.dir.tar",
        "inner": "gettext-0.22.4/",
    },
    "automake-1.16.5": {
        "tool": "automake", "version": "1.16.5",
        "url": "https://ftp.gnu.org/gnu/automake/automake-1.16.5.tar.xz",
        "sha256": "f01d58cd6d9d77fbdca9eb4bbd5ead1988228fdb73d6f7a201f5f8d6b118b469",
        "checks": [
            {"what": "sha256-base64", "value": "8B1YzW2dd/vcqetLvV6tGYgij9tz1veiAfX41rEYtGk",
             "source": "GNU announcement \"automake-1.16.5 released [stable]\", Jim Meyering, 2021-10-03, "
                       "https://lists.gnu.org/archive/html/autotools-announce/2021-10/msg00000.html"},
            {"what": "sha256", "value": "f01d58cd6d9d77fbdca9eb4bbd5ead1988228fdb73d6f7a201f5f8d6b118b469",
             "source": "Buildroot 2024.02, package/automake/automake.hash (\"Locally calculated\"), "
                       "https://raw.githubusercontent.com/buildroot/buildroot/2024.02/package/automake/automake.hash"},
            {"what": "md5", "value": "4017e96f89fca45ca946f1c5db6be714",
             "source": "Linux From Scratch 12.1, https://www.linuxfromscratch.org/lfs/view/12.1/chapter03/packages.html"},
        ],
        "unchecked": "The .sig was not checked (no gpg).",
        "installer": "automake --add-missing --copy copies the scripts of lib/local.mk's dist_script_DATA "
                     "(installed to its pkgvdatadir) into the auxiliary directory when the package needs "
                     "them (bin/automake.in, @common_files). Only those scripts are listed.",
        "prefix": "automake-1.16.5/lib/", "names": AUTOMAKE_SCRIPTS,
    },
    "autoconf-2.72": {
        "tool": "autoconf", "version": "2.72",
        "url": "https://ftp.gnu.org/gnu/autoconf/autoconf-2.72.tar.xz",
        "sha256": "ba885c1319578d6c94d46e9b0dceb4014caafe2490e437a0dbca3f270a223f5a",
        "checks": [
            {"what": "sha256-base64", "value": "uohcExlXjWyU1G6bDc60AUyq/iSQ5Deg28o/JwoiP1o=",
             "source": "GNU announcement \"autoconf-2.72 released [stable]\", Zack Weinberg, 2023-12-22, "
                       "https://lists.gnu.org/archive/html/info-gnu/2023-12/msg00002.html"},
            {"what": "sha1", "value": "1d082d999ff4506ec8f92c6ecb9732546f5204fb",
             "source": "the same announcement"},
            {"what": "sha256", "value": "ba885c1319578d6c94d46e9b0dceb4014caafe2490e437a0dbca3f270a223f5a",
             "source": "Buildroot 2024.02, package/autoconf/autoconf.hash (\"Locally calculated after "
                       "checking pgp signature\"), "
                       "https://raw.githubusercontent.com/buildroot/buildroot/2024.02/package/autoconf/autoconf.hash"},
            {"what": "md5", "value": "1be79f7106ab6767f18391c5e22be701",
             "source": "Linux From Scratch 12.1, https://www.linuxfromscratch.org/lfs/view/12.1/chapter03/packages.html"},
        ],
        "unchecked": "The .sig was not checked (no gpg).",
        "installer": "autoreconf --install --force (bin/autoreconf.in, try_install_aux_files after automake "
                     "has run) copies the AUXSCRIPTS of lib/local.mk (installed to $(pkgdatadir)/build-aux) "
                     "into the auxiliary directory when a file there has an older timestamp line "
                     "(our_aux_file_is_newer), keeping the executable bit.",
        "prefix": "autoconf-2.72/build-aux/", "names": AUTOCONF_SCRIPTS,
    },
}


class ManifestError(RuntimeError):
    pass


def _path(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def check_published(spec: dict, data: bytes) -> list[str]:
    """Each value of ``spec["checks"]`` recomputed from ``data``; ManifestError on a mismatch.
    Returns one line per check for the manifest's ``verified``."""
    out = []
    for c in spec["checks"]:
        if c["what"] == "sha256-base64":
            want = base64.b64decode(c["value"] + "=" * (-len(c["value"]) % 4)).hex()
            got, shown = hashlib.sha256(data).hexdigest(), "SHA-256 (base64 %s = hex %s)" % (c["value"], want)
        elif c["what"] in ("sha256", "sha1", "md5"):
            want, got = c["value"], hashlib.new(c["what"], data).hexdigest()
            shown = "%s %s" % (c["what"].upper().replace("SHA", "SHA-"), want)
        else:
            raise ManifestError("unknown check %r" % c["what"])
        if got != want or (c["what"].startswith("sha256") and want != spec["sha256"]):
            raise ManifestError("%s: %s from %s does not match (%s)" % (spec["url"], c["what"], c["source"], got))
        out.append("%s of the download = %s" % (shown, c["source"]))
    out.append(spec["unchecked"])
    return out


def _regular(tf: tarfile.TarFile) -> dict:
    """{name: (bytes, mode)} of every regular member, read in memory."""
    out = {}
    for m in tf:
        if m.isreg():
            if m.name in out:
                raise ManifestError("member %s occurs twice" % m.name)
            out[m.name] = (tf.extractfile(m).read(), m.mode)
    return out


def autopoint_install(rel: str) -> str:
    """Where autopoint 0.22.4 installs a file of its archive (func_destfile)."""
    if "/" not in rel:
        return "{aux}/" + rel if rel in ("config.rpath", "mkinstalldirs") else rel
    head, rest = rel.split("/", 1)
    if head == "m4":
        return "{m4}/" + rest
    if head == "po":
        return "{po}/" + rest
    return rel


def select_files(spec: dict, data: bytes) -> list[dict]:
    """The manifest's ``files`` from the tool tarball's bytes, read in memory."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        if spec.get("archive"):
            wanted = None
            for m in tf:
                if m.name == spec["archive"] and m.isreg():
                    wanted = tf.extractfile(m).read()
                    break
            if wanted is None:
                raise ManifestError("%s has no %s" % (spec["url"], spec["archive"]))
            with tarfile.open(fileobj=io.BytesIO(wanted), mode="r:") as inner:
                members = _regular(inner)
            picked = {n: v for n, v in members.items() if n.startswith(spec["inner"])}
            rows = [(n, autopoint_install(n[len(spec["inner"]):]), v) for n, v in picked.items()]
        else:
            members = _regular(tf)
            rows = []
            for name in spec["names"]:
                n = spec["prefix"] + name
                if n not in members:
                    raise ManifestError("%s has no %s" % (spec["url"], n))
                rows.append((n, "{aux}/" + name, members[n]))
    files = []
    for n, inst, (b, mode) in rows:
        f = {"install": inst, "path": n, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b),
             "executable": bool(mode & 0o111)}
        if spec.get("archive"):
            f["archive"] = spec["archive"]
        files.append(f)
    return sorted(files, key=lambda f: f["install"])


def make_manifest(name: str, data: bytes) -> dict:
    spec = TOOLS[name]
    verified = check_published(spec, data)
    m = {"format": stock.FORMAT, "name": name, "tool": spec["tool"], "version": spec["version"],
         "post_hoc": POST_HOC, "installer": spec["installer"],
         "generated_by": "python verification/stock_manifest.py %s" % name,
         "tarball": {"url": spec["url"], "file": spec["url"].rsplit("/", 1)[-1], "sha256": spec["sha256"],
                     "size": len(data), "verified": verified},
         "files": select_files(spec, data)}
    return stock.check_manifest(m, name)


def render(m: dict) -> str:
    return json.dumps(m, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def fetch(name: str, tools: Path) -> bytes:
    spec = TOOLS[name]
    dest = tools / spec["url"].rsplit("/", 1)[-1]
    status = fetch_real.download_verified(spec["url"], spec["sha256"], dest, name, "verification/stock_manifest.py",
                                          max_bytes=MAX_BYTES)
    print("stock_manifest: %s %s (%s)" % (name, status, dest), file=sys.stderr)
    return dest.read_bytes()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("names", nargs="*", help="tool releases (default: all of %s)" % ", ".join(TOOLS))
    ap.add_argument("--tools", default=str(DEFAULT_TOOLS))
    ap.add_argument("--out", default=str(stock.MANIFEST_DIR))
    ap.add_argument("--check", action="store_true", help="compare with the files there; write nothing")
    a = ap.parse_args(argv)
    names = a.names or list(TOOLS)
    bad = [n for n in names if n not in TOOLS]
    if bad:
        ap.error("unknown tool release(s): %s" % ", ".join(bad))
    tools, out = _path(a.tools), _path(a.out)
    differ = 0
    for name in names:
        try:
            text = render(make_manifest(name, fetch(name, tools)))
        except (ManifestError, fetch_real.FetchError, stock.StockError) as e:
            print("stock_manifest: %s" % e, file=sys.stderr)
            return 2
        dest = out / (name + ".json")
        n = len(json.loads(text)["files"])
        if a.check:
            same = dest.is_file() and dest.read_text(encoding="utf-8") == text
            differ += not same
            print("%s: %s (%d files)" % (dest.relative_to(ROOT) if dest.is_relative_to(ROOT) else dest,
                                         "the same" if same else "DIFFERS", n))
        else:
            out.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
            print("%s: written (%d files)" % (dest.relative_to(ROOT) if dest.is_relative_to(ROOT) else dest, n))
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
