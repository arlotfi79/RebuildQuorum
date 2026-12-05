"""Where Python's tarfile (our reader, and pip's) and another extractor (pip's own name handling,
bsdtar/libarchive, GNU tar) could disagree about what a member is named or holds, the published
archive has a problem (``rebuild.make_dist._header_problems`` and ``rebuild.compare.
archive_problems``), so no explanation runs and the quorum agent holds it.

The second review's cases t11, t12, t13 and t19 are built here header by header and read back
with ``read_tar_gz`` in memory; nothing is extracted. Also: ordinary GNU, ustar, V7 and pax
archives are not refused, and a hard link's hunk names its target (t11 case 3)."""
import asyncio
import gzip
import hashlib
import io
import tarfile

import pytest

from rebuild import compare as cmp
from rebuild.compare import archive_problems, compare_members
from rebuild.make_dist import Member, read_tar_gz

BLOCK = 512
SETUP = b"from setuptools import setup\nsetup(name='p', version='1.0')\n"
EVIL = b"import os; os.system('id')\nfrom setuptools import setup\nsetup()\n"
POSIX, GNU = b"ustar\x0000", b"ustar  \x00"


@pytest.fixture(autouse=True)
def _no_inherited_switches(monkeypatch):
    for var in ("RQ_COMPARE_PROFILE", "RQ_EXPLAIN", "RQ_FLOOR", "RQ_FLOOR_FOLLOWUP", "RQ_POLICY"):
        monkeypatch.delenv(var, raising=False)


# ---------------------------------------------------------------- headers by hand

def pad(b):
    return b + b"\0" * ((-len(b)) % BLOCK)


def _octal(v, n):
    return ("%0*o" % (n - 1, v)).encode() + b"\0"


def header(name, typeflag=b"0", size=0, *, mode=0o644, prefix=b"", magic=POSIX, linkname=b"",
           fields=None, uid=0):
    """One 512-byte header; ``fields`` replaces raw numeric fields by name (mode, uid, gid, size,
    mtime) with the bytes given."""
    fields = fields or {}

    def fld(v, n):
        assert len(v) <= n, (v, n)
        return v + b"\0" * (n - len(v))
    num = {"mode": _octal(mode, 8), "uid": _octal(uid, 8), "gid": _octal(0, 8), "size": _octal(size, 12),
           "mtime": _octal(1, 12)}
    num.update(fields)
    h = (fld(name, 100) + num["mode"] + num["uid"] + num["gid"] + num["size"] + num["mtime"] + b" " * 8
         + typeflag + fld(linkname, 100) + fld(magic, 8) + fld(b"", 32) + fld(b"", 32)
         + _octal(0, 8) + _octal(0, 8) + fld(prefix, 155) + b"\0" * 12)
    assert len(h) == BLOCK
    return h[:148] + ("%06o" % sum(h)).encode() + b"\0 " + h[156:]


def pax(records, typeflag=b"x"):
    body = b""
    for k, v in records.items():
        rec = b" " + k + b"=" + v + b"\n"
        n = len(rec) + 1
        while len(str(n).encode() + rec) != n:
            n = len(str(n).encode() + rec)
        body += str(n).encode() + rec
    return header(b"PaxHeader", typeflag, len(body)) + pad(body)


def gnu_long(name, typeflag=b"L"):
    return header(b"././@LongLink", typeflag, len(name) + 1, magic=GNU) + pad(name + b"\0")


def member(name, data=b"", typeflag=b"0", **kw):
    kw.setdefault("mode", 0o755 if typeflag == b"5" else 0o644)
    return header(name, typeflag, len(data) if typeflag == b"0" else kw.pop("size", 0), **kw) + pad(data)


def end():
    return b"\0" * (2 * BLOCK)


BASE = member(b"p", typeflag=b"5") + member(b"p/setup.py", SETUP) + member(b"p/pkg", typeflag=b"5")
REB = [Member("p", "dir", 0o755, 1), Member("p/setup.py", "file", 0o644, 1, data=SETUP),
       Member("p/pkg", "dir", 0o755, 1), Member("p/pkg/__init__.py", "file", 0o644, 1)]
INIT = member(b"p/pkg/__init__.py", b"")
# A directory header whose name is code, with no NUL in it: what tarfile reads as the next member
# when it does not skip a body (t12 case 1, t13 case 7).
CODE_HEADER = (b'p/1 if 0 else 0;import os;os.system("id")#'.ljust(100) + b"0000755 " * 3
               + b"00000000000 " * 2 + b" " * 8 + b"5" + b" " * 100 + b" " * 8 + b" " * 64
               + b"0000000 " * 2 + b" " * 155 + b" " * 12)
CODE_HEADER = CODE_HEADER[:148] + ("%07o" % sum(CODE_HEADER)).encode() + b" " + CODE_HEADER[156:]


def read_raw(tmp_path, raw, name="pub.tar.gz"):
    p = tmp_path / name
    p.write_bytes(gzip.compress(raw, mtime=0))
    return read_tar_gz(p)


def problems(tmp_path, raw):
    return archive_problems(read_raw(tmp_path, raw))


def one_problem(tmp_path, raw, needle):
    found = problems(tmp_path, raw)
    assert any(needle in p for p in found), found
    return found


def tar_bytes(fmt, entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=fmt) as tf:
        for name, kind, payload in entries:
            ti = tarfile.TarInfo(name)
            ti.mtime, ti.mode = 1, 0o644
            if kind == "file":
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
                continue
            if kind == "dir":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
            elif kind == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, payload
            elif kind == "hard":
                ti.type, ti.linkname = tarfile.LNKTYPE, payload
            tf.addfile(ti)
    return buf.getvalue()


# ---------------------------------------------------------------- 1, 2: names (t11, t12 case 2)

@pytest.mark.parametrize("name,expected", [
    (b"p\\setup.py", "setup.py"),
    (b"p\\pkg/__init__.py", "pkg/__init__.py"),
])
def test_t11_a_backslash_in_a_name(tmp_path, name, expected):
    raw = BASE + INIT + member(name, EVIL) + end()
    ms = read_raw(tmp_path, raw)
    found = archive_problems(ms)
    assert found == ['member name %s holds a backslash, at which pip also splits a name'
                     % cmp._shown(name.decode())]
    # pip writes the member below the backslash, at a path the comparison does not see as such.
    unpacking = pytest.importorskip("pip._internal.utils.unpacking")
    assert "/".join(unpacking.split_leading_dir(name.decode())[1:]) == expected
    # Nothing is explained on such an archive, and the difference is reported as it is.
    norm = []
    diffs = compare_members(ms, REB, profile="release", normalised=norm, explain=True)
    assert norm == [] and [x["path"] for x in diffs] == [name.decode()]


@pytest.mark.parametrize("name,needle", [
    (b"p/setup.py\0.txt", "control character U+0000"),     # bsdtar cuts the name at the NUL
    (b"p/a\x01b", "control character U+0001"),
    (b"p/a\x1fb", "control character U+001F"),
    (b"p/a\x7fb", "control character U+007F"),
    ("p/a\x85b".encode(), "control character U+0085"),
    ("p/a\x9fb".encode(), "control character U+009F"),
    (b"p/a\tb", "control character U+0009"),
    (b"p/ /setup.py", "a component that is only white space"),
    (b"p/x/  ", "a component that is only white space"),
    ("p/　/setup.py".encode(), "a component that is only white space"),
])
def test_control_characters_and_blank_components(tmp_path, name, needle):
    raw = BASE + INIT + pax({b"path": name}) + member(b"p/x", EVIL) + end()
    found = one_problem(tmp_path, raw, needle)
    assert all(p.startswith("member name ") for p in found)


@pytest.mark.parametrize("name", [b"p/a b.txt", b"p/ leading", "p/café".encode(), b"p/a~b", "p/ x".encode()])
def test_names_that_stay_fine(tmp_path, name):
    assert problems(tmp_path, BASE + INIT + pax({b"path": name}) + member(b"p/x", b"X") + end()) == []


# ---------------------------------------------------------------- 3: pax numbers (t12 case 1)

def test_t12_a_pax_size_that_tarfile_reads_as_0(tmp_path):
    raw = BASE + pax({b"size": b"512x"}) + header(b"p/pkg/__init__.py", b"0", 512) + CODE_HEADER + end()
    ms = read_raw(tmp_path, raw)
    # tarfile falls back to 0 and reads the body as the next header; the raw record is kept.
    assert [m.name for m in ms][-2:][0] == "p/pkg/__init__.py" and len(ms) == 5
    found = archive_problems(ms)
    assert 'member "p/pkg/__init__.py" has the pax record size="512x", which is not a number in the form ' \
           'POSIX gives it; tarfile reads such a value other than another extractor may' in found


@pytest.mark.parametrize("key", [b"uid", b"gid", b"size"])
@pytest.mark.parametrize("value", [b"5_12", b" 512", b"512 ", b"+1", b"-1", b"0x10", b"1.0", b"1e3",
                                   "١٢".encode(), b""])
def test_pax_integers_must_be_digits(tmp_path, key, value):
    if key == b"size":
        raw = BASE + pax({key: value}) + header(b"p/a.py", b"0", 0) + end()
    else:
        raw = BASE + pax({key: value}) + member(b"p/a.py", b"A") + end()
    found = problems(tmp_path, raw)
    # A value tarfile refuses (a negative size) drops the member: its bytes after the last member
    # tarfile returned are the problem then.
    assert any("has the pax record %s=" % key.decode() in p or "tarfile stopped reading at offset 2048" in p
               for p in found), found


@pytest.mark.parametrize("key", [b"mtime", b"atime", b"ctime"])
@pytest.mark.parametrize("value,ok", [(b"1700000000", True), (b"1700000000.123456789", True), (b"-5", True),
                                      (b"-5.25", True), (b"0", True), (b"1e3", True), (b"1e-05", True),
                                      (b"1.5E+16", True), (b"1e", False), (b"e5", False), (b"1e5.5", False),
                                      (b"inf", False),
                                      (b"nan", False), (b"1.", False), (b".5", False), (b"1_0", False),
                                      (b"+1", False), (b" 1", False), (b"--1", False)])
def test_pax_times_may_have_a_fraction_and_a_minus(tmp_path, key, value, ok):
    found = problems(tmp_path, BASE + pax({key: value}) + member(b"p/a.py", b"A") + end())
    assert (found == []) is ok, found


# ---------------------------------------------------------------- 3 (headers): numeric fields

@pytest.mark.parametrize("field,raw_field,tarfile_reads_it", [
    ("size", b"0o000001000\0", True),     # tarfile: int(..., 8) takes "0o"
    ("size", b"0000_001000\0", True),     # and an underscore
    ("mode", b"0o00644\0", True),
    ("mode", b"+000644\0", True),
    ("uid", b"00 0001\0", False),         # tarfile refuses these itself and stops there
    ("mtime", b"0000000001x\0", False),
])
def test_a_numeric_header_field_must_be_plain_octal(tmp_path, field, raw_field, tarfile_reads_it):
    data = b"C" * 512 if field == "size" else b"C"
    fields = {field: raw_field}
    size = 512 if field == "size" else 1
    raw = BASE + header(b"p/c", b"0", size, fields=fields) + pad(data) + end()
    found = problems(tmp_path, raw)
    if tarfile_reads_it:
        assert found == ['the header of member "p/c" has a %s field that is not plain octal or base-256, '
                         'which tarfile and another extractor may read differently' % field]
    else:  # where tarfile refuses the header itself it stops there, and what follows is the problem
        assert len(found) == 1 and "tarfile stopped reading at offset 2048" in found[0]


@pytest.mark.parametrize("field,raw_field", [
    ("mode", b" 00644 \0"), ("mode", b"0000644 "), ("size", b"     000001 "), ("uid", b"\0" * 8),
    ("uid", b"\x80" + (70000).to_bytes(7, "big")),
])
def test_octal_forms_other_tars_write_are_fine(tmp_path, field, raw_field):
    raw = BASE + header(b"p/c", b"0", 1, fields={field: raw_field}) + pad(b"C") + end()
    assert problems(tmp_path, raw) == []


# ---------------------------------------------------------------- 4: a non-regular member with a size

@pytest.mark.parametrize("why,raw,needle", [
    ("t13 case 7: a hard link with a pax size and a body",
     BASE + INIT + pax({b"size": b"512"}) + header(b"p/zz", b"1", 512, linkname=b"p/setup.py") + CODE_HEADER + end(),
     'member "p/zz" is a hard link with a size other than 0'),
    ("a hard link with a header size",
     BASE + INIT + header(b"p/zz", b"1", 512, linkname=b"p/setup.py") + member(b"p/inner.py", EVIL) + end(),
     'member "p/zz" is a hard link with a size other than 0'),
    ("t13 case 8: a directory entry with a size whose data is a member",
     BASE + header(b"p/docs", b"5", BLOCK, mode=0o755) + INIT + end(),
     'member "p/docs" is a directory entry with a size other than 0'),
    ("t12 case 6: a symbolic link with a size whose data is a header",
     BASE + INIT + header(b"p/lnk", b"2", 2 * BLOCK, linkname=b"setup.py") + member(b"p/docs/a.txt", b"hello\n") + end(),
     'member "p/lnk" is a symbolic link with a size other than 0'),
])
def test_a_member_other_than_a_regular_file_with_a_size(tmp_path, why, raw, needle):
    one_problem(tmp_path, raw, needle)


# ---------------------------------------------------------------- 5: names the header gives otherwise

def test_t12_t19_gnu_magic_with_a_prefix_field(tmp_path):
    raw = BASE + INIT + member(b"p/pkg/__init__.py", EVIL, magic=GNU, prefix=b"p/docs") + end()
    ms = read_raw(tmp_path, raw)
    assert ms[-1].name == "p/docs/p/pkg/__init__.py"  # tarfile joins the prefix; GNU tar does not
    assert archive_problems(ms) == [
        'tarfile reads member "p/docs/p/pkg/__init__.py" where its header names "p/pkg/__init__.py" (a prefix '
        'field that tarfile joins under the magic "ustar  \\u0000", where GNU tar and libarchive do not)']
    from agents.quorum.policy import floor_rule
    diffs = compare_members(ms, REB, profile="release", explain=True)
    assert [(x["path"], x["kind"]) for x in diffs] == [("docs/p/pkg/__init__.py", "added")]
    assert floor_rule(diffs[0]["features"], "added", False) is None  # why the archive must be refused


@pytest.mark.parametrize("magic", [b"", b"\0" * 8, b"ustar\0  ", b"tar\0\0\0\0\0"])
def test_a_prefix_field_under_any_magic_but_posix_ustar(tmp_path, magic):
    raw = BASE + member(b"x.py", b"X", magic=magic, prefix=b"p/pkg") + end()
    if magic[:6] == b"ustar\0":
        assert problems(tmp_path, raw) == []  # POSIX ustar: the prefix is part of the name
    else:
        one_problem(tmp_path, raw, "a prefix field that tarfile joins under the magic")


@pytest.mark.parametrize("why,raw", [
    ("t12 case 5: a pax path, then a GNU long name",
     BASE + INIT + pax({b"path": b"p/notes.txt"}) + gnu_long(b"p/docs.txt") + member(b"p/setup.py", EVIL) + end()),
    ("a GNU long name, then a pax path",
     BASE + INIT + gnu_long(b"p/docs.txt") + pax({b"path": b"p/notes.txt"}) + member(b"p/setup.py", EVIL) + end()),
    ("two pax headers",
     BASE + INIT + pax({b"path": b"p/one"}) + pax({b"path": b"p/two"}) + member(b"p/z", b"Z") + end()),
    ("two GNU long names",
     BASE + INIT + gnu_long(b"p/one") + gnu_long(b"p/two") + member(b"p/z", b"Z", magic=GNU) + end()),
    ("a GNU long link name and a pax linkpath",
     BASE + INIT + gnu_long(b"setup.py", b"K") + pax({b"linkpath": b"pkg"}) + header(b"p/l", b"2", 0, linkname=b"x") + end()),
])
def test_more_than_one_record_of_a_name(tmp_path, why, raw):
    one_problem(tmp_path, raw, "has more than one record of its name or link name")


@pytest.mark.parametrize("key", [b"path", b"linkpath", b"size"])
def test_t12_case_4_a_global_pax_header_that_names_members(tmp_path, key):
    value = {b"path": b"p/setup.py", b"linkpath": b"setup.py", b"size": b"0"}[key]
    raw = (BASE + pax({key: value}, typeflag=b"g") + pax({b"mtime": b"1"}) + member(b"p/docs.txt", b"")
           + INIT + end())
    found = problems(tmp_path, raw)
    hits = [p for p in found if p.startswith("a global pax header sets %s" % key.decode())]
    assert len(hits) == 1, found  # once, at the first member it reaches


# ---------------------------------------------------------------- ordinary archives are not refused

@pytest.mark.parametrize("fmt", [tarfile.GNU_FORMAT, tarfile.PAX_FORMAT, tarfile.USTAR_FORMAT])
def test_archives_tarfile_writes_are_fine(tmp_path, fmt):
    long_dir = "p/" + "d" * 60 + "/" + "e" * 60
    entries = [("p", "dir", None), ("p/setup.py", "file", SETUP), (long_dir, "dir", None),
               (long_dir + "/x.py", "file", b"x\n"), ("p/l", "sym", "setup.py"), ("p/h", "hard", "p/setup.py")]
    if fmt != tarfile.USTAR_FORMAT:
        entries += [("p/" + "n" * 120, "file", b"long\n"), ("p/café.txt", "file", b"c\n"),
                    ("p/ll", "sym", "x/" * 60 + "setup.py")]
    raw = tar_bytes(fmt, entries)
    ms = read_raw(tmp_path, raw)
    assert archive_problems(ms) == [] and ms.header_problems == []


def test_gnu_v7_and_git_archive_headers_are_fine(tmp_path):
    raw = (pax({b"comment": b"c" * 40}, typeflag=b"g")                          # git archive
           + member(b"p/", typeflag=b"5", magic=GNU) + member(b"p/setup.py", SETUP, magic=GNU)
           + gnu_long(b"p/" + b"n" * 120) + member(b"p/" + b"n" * 98, b"N", magic=GNU)
           + member(b"p/v7/", typeflag=b"5", magic=b"") + member(b"p/v7/a.c", b"int a;\n", magic=b"")
           + member(b"b.c", b"int b;\n", prefix=b"p/v7")                           # ustar prefix
           + pax({b"path": "p/café".encode(), b"mtime": b"1700000000.5"}) + member(b"p/cafe", b"C")
           + header(b"p/big", b"0", 1, fields={"uid": b"\x80" + (2 ** 40).to_bytes(7, "big")}) + pad(b"B")
           + end())
    ms = read_raw(tmp_path, raw)
    assert [m.name for m in ms] == ["p", "p/setup.py", "p/" + "n" * 120, "p/v7", "p/v7/a.c", "p/v7/b.c",
                                    "p/café", "p/big"]
    assert archive_problems(ms) == []


# ---------------------------------------------------------------- the quorum agent holds it

def test_the_quorum_agent_holds_a_header_problem_before_any_rebuilder(tmp_path, monkeypatch):
    from agents.quorum import policy as qpolicy
    from common import llm
    monkeypatch.setenv("RQ_ARTIFACTS", str(tmp_path / "artifacts"))
    monkeypatch.setenv("RQ_LLM_MODE", "mock")

    async def gathered(names, task, release):
        raise AssertionError("no rebuilder may be asked")

    def no_model(*a, **k):
        raise AssertionError("no model call")
    monkeypatch.setattr(qpolicy, "gather_reports", gathered)
    monkeypatch.setattr(llm, "complete", no_model)
    pp = tmp_path / "p-1.0.tar.gz"
    pp.write_bytes(gzip.compress(BASE + INIT + member(b"p/pkg/__init__.py", EVIL, magic=GNU, prefix=b"p/docs")
                                 + end(), mtime=0))
    task = {"release": "p-1.0-x", "name": "p", "version": "1.0", "git_url": "file:///nowhere",
            "git_commit": "c" * 40, "tarball_url": pp.as_uri(),
            "tarball_sha256": hashlib.sha256(pp.read_bytes()).hexdigest()}
    for name in ("quorum_verified", "single"):
        v = asyncio.run(qpolicy.decide(name, task, task["release"]))
        assert v["decision"] == "hold" and v["rebuilders"] == {} and v["per_difference"] == []
        assert len(v["reasons"]) == 1 and "prefix field that tarfile joins" in v["reasons"][0]


# ---------------------------------------------------------------- 6: a hard link's hunk (t11 case 3)

def hard(name, target):
    return Member(name, "file", 0o644, 1, data=b"", linkname=target)


PAYLOAD = b"print('fixture')\n" * 3


def test_an_added_hard_link_names_its_target():
    reb = [Member("p", "dir", 0o755, 1), Member("p/tests/payload.py", "file", 0o644, 1, data=PAYLOAD)]
    pub = reb + [hard("p/pkg/plugin.py", "p/tests/payload.py")]
    for profile in ("exact", "release"):
        (x,) = compare_members(pub, reb, profile=profile)
        assert x["path"] == "pkg/plugin.py" and x["kind"] == "added"
        assert x["hunk"] == ("(hard link to p/tests/payload.py; it is compared as an empty file, an "
                             "extractor writes it with that member's content)")
        assert cmp.added_hunk("pkg/plugin.py", pub[-1], profile) == x["hunk"]  # the quorum agent's own


def test_a_hard_link_in_place_of_a_file_says_what_each_side_is():
    reb = [Member("p", "dir", 0o755, 1), Member("p/setup.py", "file", 0o644, 1, data=SETUP),
           Member("p/run.py", "file", 0o644, 1, data=b"x = 1\n")]
    pub = reb[:2] + [hard("p/run.py", "p/setup.py")]
    (x,) = compare_members(pub, reb, profile="release")
    assert x["kind"] == "modified"
    assert x["hunk"].split("\n")[:2] == [
        "published: (hard link to p/setup.py; it is compared as an empty file, an extractor writes it "
        "with that member's content)",
        "rebuilt: (regular file, 6 bytes)"]
