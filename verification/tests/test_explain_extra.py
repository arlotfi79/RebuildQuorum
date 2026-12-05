"""Tests of rebuild.explain_extra: the static-version and tracked-description explanations.

Synthetic bytes only. Every condition has a positive case and the negatives.
"""
from __future__ import annotations

import hashlib

from rebuild import explain_extra as ex

PREFIX = "fastapi-0.164.0"

GIT = b"""\
[build-system]
requires = ["pdm-backend"]
build-backend = "pdm.backend"

[project]
name = "fastapi"
# a comment
dynamic = ["version"]
dependencies = ["starlette>=0.40", "pydantic>=2"]
requires-python = ">=3.8"

[project.optional-dependencies]
all = ["httpx"]

[tool.pdm]
distribution = true
"""

PUB = b"""\
[build-system]
requires = ["pdm-backend"]
build-backend = "pdm.backend"

[project]
name = "fastapi"
version = "0.164.0"
dynamic = []
dependencies = [
    "starlette>=0.40",
    "pydantic>=2",
]
requires-python = ">=3.8"

[project.optional-dependencies]
all = ["httpx"]

[tool.pdm]
distribution = true
"""


def sv(pub: bytes = PUB, reb: bytes = GIT, prefix: str = PREFIX) -> bool:
    return ex.static_version_only(pub, reb, prefix)


def test_static_version_real_shape():
    assert sv() is True


def test_static_version_key_order_changed_is_still_true():
    pub = b"""\
[tool.pdm]
distribution = true

[project]
requires-python = ">=3.8"
dependencies = ["starlette>=0.40", "pydantic>=2"]
dynamic = []
version = "0.164.0"
name = "fastapi"

[project.optional-dependencies]
all = ["httpx"]

[build-system]
build-backend = "pdm.backend"
requires = ["pdm-backend"]
"""
    assert sv(pub=pub) is True


def test_static_version_dynamic_absent_when_nothing_else_dynamic():
    pub = PUB.replace(b"dynamic = []\n", b"")
    assert sv(pub=pub) is True


def test_static_version_other_dynamic_kept_in_order():
    git = GIT.replace(b'["version"]', b'["readme", "version", "urls"]')
    pub = PUB.replace(b"dynamic = []", b'dynamic = ["readme", "urls"]')
    assert sv(pub=pub, reb=git) is True
    pub_swapped = PUB.replace(b"dynamic = []", b'dynamic = ["urls", "readme"]')
    assert sv(pub=pub_swapped, reb=git) is False


def test_static_version_one_extra_dependency():
    pub = PUB.replace(b'    "pydantic>=2",\n', b'    "pydantic>=2",\n    "evil",\n')
    assert sv(pub=pub) is False


def test_static_version_build_requires_changed():
    pub = PUB.replace(b'requires = ["pdm-backend"]', b'requires = ["pdm-backend", "evil"]')
    assert sv(pub=pub) is False


def test_static_version_prefix_mismatch():
    assert sv(prefix="fastapi-0.164.1") is False
    assert sv(prefix="fastapi-0.164.0-extra") is False
    assert sv(prefix="fastapi") is False


def test_static_version_prefix_must_have_text_before_suffix():
    assert sv(prefix="-0.164.0") is False
    assert sv(prefix="x-0.164.0") is True


def test_static_version_prefix_not_a_string():
    assert ex.static_version_only(PUB, GIT, None) is False  # type: ignore[arg-type]


def test_static_version_dynamic_still_has_version_on_published_side():
    pub = PUB.replace(b"dynamic = []", b'dynamic = ["version"]')
    assert sv(pub=pub) is False


def test_static_version_another_dynamic_field_dropped():
    git = GIT.replace(b'["version"]', b'["readme", "version"]')
    pub = PUB.replace(b"dynamic = []", b"dynamic = []")
    assert sv(pub=pub, reb=git) is False


def test_static_version_dynamic_absent_while_git_has_two_entries():
    git = GIT.replace(b'["version"]', b'["readme", "version"]')
    pub = PUB.replace(b"dynamic = []\n", b"")
    assert sv(pub=pub, reb=git) is False


def test_static_version_duplicate_key_is_invalid_toml():
    pub = PUB.replace(b'name = "fastapi"\n', b'name = "fastapi"\nname = "fastapi"\n')
    assert sv(pub=pub) is False


def test_static_version_int_turned_into_string():
    git = GIT + b"\n[tool.x]\nlevel = 3\n"
    assert sv(reb=git, pub=PUB + b"\n[tool.x]\nlevel = 3\n") is True
    assert sv(reb=git, pub=PUB + b'\n[tool.x]\nlevel = "3"\n') is False


def test_static_version_true_turned_into_one():
    git = GIT + b"\n[tool.x]\nflag = true\n"
    assert sv(reb=git, pub=PUB + b"\n[tool.x]\nflag = true\n") is True
    assert sv(reb=git, pub=PUB + b"\n[tool.x]\nflag = 1\n") is False


def test_static_version_one_turned_into_float():
    git = GIT + b"\n[tool.x]\nlevel = 1\n"
    assert sv(reb=git, pub=PUB + b"\n[tool.x]\nlevel = 1.0\n") is False


def test_static_version_nan_never_equal():
    both = b"\n[tool.x]\nlevel = nan\n"
    assert sv(reb=GIT + both, pub=PUB + both) is False


def test_static_version_added_table():
    assert sv(pub=PUB + b"\n[tool.extra]\n") is False
    assert sv(pub=PUB + b"\n[extra]\nx = 1\n") is False


def test_static_version_added_key_under_tool():
    pub = PUB.replace(b"distribution = true\n", b"distribution = true\nextra = 1\n")
    assert sv(pub=pub) is False


def test_static_version_invalid_utf8():
    assert sv(pub=PUB + b"\n# \xff\n") is False
    assert sv(reb=GIT + b"\n# \xff\n") is False


def test_static_version_not_bytes():
    assert ex.static_version_only("x", GIT, PREFIX) is False  # type: ignore[arg-type]


def test_static_version_trailing_newline_in_version():
    pub = PUB.replace(b'version = "0.164.0"', b'version = "0.164.0\\n"')
    assert sv(pub=pub, prefix="fastapi-0.164.0\n") is False
    assert sv(pub=pub) is False


def test_static_version_not_a_plain_version():
    pub = PUB.replace(b'version = "0.164.0"', b'version = "1.0-evil"')
    assert sv(pub=pub, prefix="fastapi-1.0-evil") is False
    pub = PUB.replace(b'version = "0.164.0"', b'version = 164')
    assert sv(pub=pub, prefix="fastapi-164") is False


def test_static_version_accepts_pre_post_dev_forms():
    for version in ("1.0", "1.2.3rc1", "2.0a1", "1.0.post2", "1.0.dev3", "1.0b2.post1.dev4"):
        pub = PUB.replace(b'version = "0.164.0"', f'version = "{version}"'.encode())
        assert sv(pub=pub, prefix=f"pkg-{version}") is True, version
    for version in ("1.", ".1", "1..2", "v1.0", "1.0rc", "1.0+local", "1.0.dev"):
        pub = PUB.replace(b'version = "0.164.0"', f'version = "{version}"'.encode())
        assert sv(pub=pub, prefix=f"pkg-{version}") is False, version


def test_static_version_git_side_already_static():
    git = GIT.replace(b'dynamic = ["version"]', b'version = "0.164.0"\ndynamic = ["version"]')
    assert sv(reb=git) is False
    git = GIT.replace(b'dynamic = ["version"]', b'version = "0.164.0"\ndynamic = []')
    assert sv(reb=git) is False


def test_static_version_git_dynamic_not_a_list():
    assert sv(reb=GIT.replace(b'dynamic = ["version"]', b'dynamic = "version"')) is False
    assert sv(reb=GIT.replace(b'dynamic = ["version"]', b"dynamic = [1]")) is False
    assert sv(reb=GIT.replace(b'dynamic = ["version"]\n', b"")) is False
    two = GIT.replace(b'["version"]', b'["version", "version"]')
    assert sv(reb=two) is False


def test_static_version_project_missing_or_not_a_table():
    no_project = b'[build-system]\nrequires = ["pdm-backend"]\n'
    assert sv(pub=no_project) is False
    assert sv(reb=no_project) is False
    assert sv(pub=b'project = "x"\n') is False
    assert sv(reb=b'project = "x"\n') is False


def test_static_version_list_order_changed():
    pub = PUB.replace(b'    "starlette>=0.40",\n    "pydantic>=2",\n',
                      b'    "pydantic>=2",\n    "starlette>=0.40",\n')
    assert sv(pub=pub) is False


def test_same_data_dates_and_floats():
    assert ex.same_data({"a": [1, 2.5]}, {"a": [1, 2.5]}) is True
    assert ex.same_data(0.0, -0.0) is False
    assert ex.same_data(True, 1) is False
    import datetime as dt
    naive = dt.datetime(2020, 1, 1)
    aware = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
    assert ex.same_data(naive, naive) is True
    assert ex.same_data(naive, aware) is False
    plus_one = dt.timezone(dt.timedelta(hours=1))
    assert ex.same_data(aware, dt.datetime(2020, 1, 1, 1, tzinfo=plus_one)) is False
    assert ex.same_data(dt.date(2020, 1, 1), dt.date(2020, 1, 1)) is True
    assert ex.same_data(dt.date(2020, 1, 1), dt.datetime(2020, 1, 1)) is False
    assert ex.same_data(object(), object()) is False


def test_static_version_deep_nesting_does_not_raise():
    deep = b"x = " + b"[" * 5000 + b"]" * 5000 + b"\n"
    assert sv(pub=PUB + deep, reb=GIT + deep) is False


# ---------------------------------------------------------------- description


def blob(tag: str, size: int = 300) -> bytes:
    text = (tag + " line of text\n") * (size // (len(tag) + 14) + 1)
    return text.encode()[:size]


README = blob("readme", 400)
CHANGES = blob("changes", 500)
HEAD = b"Metadata-Version: 2.1\nName: fastapi\nVersion: 0.164.0"


def pkg(body: bytes, head: bytes = HEAD) -> bytes:
    return head + b"\n\n" + body


def files(**named: bytes) -> dict[str, bytes]:
    return {k.replace("_", "."): v for k, v in named.items()}


FILES = {"README.rst": README, "CHANGES.rst": CHANGES}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_description_one_file():
    out = ex.description_pieces(pkg(README), FILES)
    assert out == {
        "head": HEAD,
        "body_len": len(README),
        "body_sha256": sha(README),
        "sources": [{"path": "README.rst", "sha256": sha(README)}],
    }


def test_description_one_file_and_one_trailing_newline():
    body = README + b"\n"
    out = ex.description_pieces(pkg(body), FILES)
    assert out is not None
    assert out["body_len"] == len(body)
    assert out["body_sha256"] == sha(body)
    assert [s["path"] for s in out["sources"]] == ["README.rst"]


def test_description_two_files_with_two_newlines_between():
    body = README + b"\n\n" + CHANGES
    out = ex.description_pieces(pkg(body), FILES)
    assert out is not None
    assert [s["path"] for s in out["sources"]] == ["README.rst", "CHANGES.rst"]
    assert out["sources"][1]["sha256"] == sha(CHANGES)
    assert out["body_sha256"] == sha(body)


def test_description_two_files_with_no_newline_and_with_two_trailing():
    out = ex.description_pieces(pkg(CHANGES + README + b"\n\n"), FILES)
    assert out is not None
    assert [s["path"] for s in out["sources"]] == ["CHANGES.rst", "README.rst"]


def test_description_one_byte_changed():
    body = bytearray(README)
    body[10] ^= 1
    assert ex.description_pieces(pkg(bytes(body)), FILES) is None


def test_description_piece_is_only_a_prefix_of_a_file():
    assert ex.description_pieces(pkg(README[:-1]), FILES) is None
    assert ex.description_pieces(pkg(README[:300]), FILES) is None


def test_description_piece_below_minimum():
    small = blob("small", ex.DESCRIPTION_MIN_PIECE - 1)
    assert ex.description_pieces(pkg(small), {"S.rst": small}) is None
    exact = blob("exact", ex.DESCRIPTION_MIN_PIECE)
    assert ex.description_pieces(pkg(exact), {"E.rst": exact}) is not None


def test_description_five_pieces_and_four_pieces():
    parts = {f"F{i}.rst": blob(f"f{i}", 260 + i) for i in range(5)}
    four = b"\n".join(parts[f"F{i}.rst"] for i in range(4))
    five = b"\n".join(parts[f"F{i}.rst"] for i in range(5))
    out = ex.description_pieces(pkg(four), parts)
    assert out is not None and len(out["sources"]) == 4
    assert ex.description_pieces(pkg(five), parts) is None


def test_description_three_newlines_between_pieces():
    assert ex.description_pieces(pkg(README + b"\n\n\n" + CHANGES), FILES) is None


def test_description_three_trailing_newlines():
    assert ex.description_pieces(pkg(README + b"\n\n\n"), FILES) is None


def test_description_text_before_first_piece():
    assert ex.description_pieces(pkg(b"x" + README), FILES) is None
    assert ex.description_pieces(pkg(b"\n" + README), FILES) is None


def test_description_text_between_pieces_or_after():
    assert ex.description_pieces(pkg(README + b"x" + CHANGES), FILES) is None
    assert ex.description_pieces(pkg(README + b"\nx"), FILES) is None


def test_description_same_file_twice():
    assert ex.description_pieces(pkg(README + b"\n" + README), FILES) is None


def test_description_same_content_under_two_names_is_two_files():
    out = ex.description_pieces(pkg(README + b"\n" + README), {"A.rst": README, "B.rst": README})
    assert out is not None
    assert [s["path"] for s in out["sources"]] == ["A.rst", "B.rst"]


def test_description_no_blank_line():
    assert ex.description_pieces(HEAD + b"\n" + README, FILES) is None
    assert ex.description_pieces(b"", FILES) is None


def test_description_carriage_return():
    assert ex.description_pieces(pkg(README, head=HEAD + b"\r"), FILES) is None
    cr = README + b"\r"
    assert ex.description_pieces(pkg(cr), {"README.rst": cr}) is None


def test_description_nul_byte():
    assert ex.description_pieces(pkg(README, head=HEAD + b"\x00"), FILES) is None


def test_description_invalid_utf8():
    assert ex.description_pieces(pkg(README, head=HEAD + b"\xff"), FILES) is None
    bad = blob("bad", 300) + b"\xff"
    assert ex.description_pieces(pkg(bad), {"BAD.rst": bad}) is None


def test_description_empty_head():
    assert ex.description_pieces(b"\n\n" + README, FILES) is None


def test_description_body_empty():
    assert ex.description_pieces(HEAD + b"\n\n", FILES) is None


def test_description_head_ends_at_first_blank_line_only():
    head = b"Name: x\nSummary: y"
    out = ex.description_pieces(head + b"\n\n" + README + b"\n\n" + CHANGES, FILES)
    assert out is not None and out["head"] == head


def test_description_unusable_file_names():
    for name in ("a, b.rst", "a (sha256 x.rst", "a).rst", "a\nb.rst", "a\tb.rst", "", "a\x7f.rst"):
        assert ex.description_pieces(pkg(README), {name: README}) is None, repr(name)
    assert ex.description_pieces(pkg(README), {"has space.rst": README}) is not None


def test_description_bad_name_beside_good_ones_is_only_excluded():
    both = {"a, b.rst": CHANGES, "README.rst": README}
    assert ex.description_pieces(pkg(README), both) is not None
    assert ex.description_pieces(pkg(CHANGES), both) is None


def test_description_backtracking_when_greedy_choice_fails():
    # A is a prefix of B; the body is B alone, then B followed by another file.
    a = blob("alpha", 300)
    b = a + blob("beta", 300)
    c = blob("gamma", 300)
    out = ex.description_pieces(pkg(b), {"A.rst": a, "B.rst": b})
    assert out is not None and [s["path"] for s in out["sources"]] == ["B.rst"]
    out = ex.description_pieces(pkg(b + b"\n" + c), {"A.rst": a, "B.rst": b, "C.rst": c})
    assert out is not None and [s["path"] for s in out["sources"]] == ["B.rst", "C.rst"]
    # A first and the rest of B is not a file: A + B[len(a):] has no reading as A + separator.
    assert ex.description_pieces(pkg(b), {"A.rst": a}) is None


def test_description_piece_ends_in_newlines_and_next_piece_follows_directly():
    first = blob("first", 300) + b"\n\n"
    second = blob("second", 300)
    out = ex.description_pieces(pkg(first + second), {"first.rst": first, "second.rst": second})
    assert out is not None
    assert [s["path"] for s in out["sources"]] == ["first.rst", "second.rst"]
    # With only the shorter file, the two newlines are read as separators: a valid reading.
    short = blob("first", 300)
    out = ex.description_pieces(pkg(first + second), {"s.rst": short, "second.rst": second})
    assert out is not None and [s["path"] for s in out["sources"]] == ["s.rst", "second.rst"]
    # A piece that is not a whole file, with a byte missing before the newlines, is refused.
    cut = blob("first", 299) + b"\n\n"
    assert ex.description_pieces(pkg(cut + second), {"f.rst": short, "second.rst": second}) is None


def test_description_piece_ending_in_newlines_may_also_take_separators():
    first = blob("first", 300) + b"\n"
    second = blob("second", 300)
    body = first + b"\n\n" + second
    out = ex.description_pieces(pkg(body), {"first.rst": first, "second.rst": second})
    assert out is not None and len(out["sources"]) == 2
    body = first + b"\n\n\n" + second
    assert ex.description_pieces(pkg(body), {"first.rst": first, "second.rst": second}) is None


def test_description_two_decompositions_smallest_names_win():
    # One body, two readings: x = p + "\n" read as one file, or p and "\n" + ... Here the same
    # content lives under two names, so both orders of names are valid decompositions.
    p = blob("same", 300)
    q = blob("other", 300)
    body = p + b"\n" + q
    names = {"b.rst": p, "a.rst": p, "q.rst": q}
    out = ex.description_pieces(pkg(body), names)
    assert out is not None
    assert [s["path"] for s in out["sources"]] == ["a.rst", "q.rst"]
    # A different dict order gives the same answer.
    reordered = {"q.rst": q, "a.rst": p, "b.rst": p}
    assert ex.description_pieces(pkg(body), reordered) == out


def test_description_two_decompositions_by_file_split():
    # AB is one file and also the concatenation of files A and B.
    a = blob("aaa", 300)
    b = blob("bbb", 300)
    ab = a + b
    out = ex.description_pieces(pkg(ab), {"AB.rst": ab, "A.rst": a, "B.rst": b})
    assert out is not None
    assert [s["path"] for s in out["sources"]] == ["A.rst", "B.rst"]
    out = ex.description_pieces(pkg(ab), {"AB.rst": ab, "Z.rst": a, "Y.rst": b})
    assert [s["path"] for s in out["sources"]] == ["AB.rst"]


def test_description_step_limit_fails_closed():
    many = {f"f{i:04d}.rst": README for i in range(40)}
    body = b"\n".join([README] * 4)
    assert ex.description_pieces(pkg(body), many) is None


def test_description_bad_argument_types():
    assert ex.description_pieces("text", FILES) is None  # type: ignore[arg-type]
    assert ex.description_pieces(pkg(README), None) is None  # type: ignore[arg-type]
    bad = {"README.rst": "text"}
    assert ex.description_pieces(pkg(README), bad) is None  # type: ignore[arg-type]
    assert ex.description_pieces(pkg(README), {1: README}) is None  # type: ignore[dict-item]


# --------------------------------------------------------------------- marker


def test_marker_one_source_exact_text_and_round_trip():
    pieces = ex.description_pieces(pkg(README + b"\n"), FILES)
    line = ex.description_marker(pieces)
    assert line == (
        f"\\ [description not shown: {len(README) + 1} bytes, sha256 {sha(README + b'\n')}, "
        f"checked to be the whole contents of README.rst (sha256 {sha(README)}) of the rebuild; "
        "rule description_from_tracked_files]"
    )
    assert "\n" not in line
    parsed = ex.parse_description_marker(line)
    assert parsed == {
        "body_len": pieces["body_len"],
        "body_sha256": pieces["body_sha256"],
        "sources": pieces["sources"],
    }
    assert ex.description_marker({**parsed, "head": b"anything"}) == line


def test_marker_several_sources_round_trip():
    body = README + b"\n\n" + CHANGES
    pieces = ex.description_pieces(pkg(body), FILES)
    line = ex.description_marker(pieces)
    assert (f"README.rst (sha256 {sha(README)}), CHANGES.rst (sha256 {sha(CHANGES)}) "
            "of the rebuild; rule description_from_tracked_files]") in line
    parsed = ex.parse_description_marker(line)
    assert parsed is not None
    assert [s["path"] for s in parsed["sources"]] == ["README.rst", "CHANGES.rst"]
    assert ex.description_marker(parsed) == line


def good_line() -> str:
    h = "a" * 64
    return (f"\\ [description not shown: 12 bytes, sha256 {h}, checked to be the whole contents of "
            f"A.rst (sha256 {h}) of the rebuild; rule description_from_tracked_files]")


def test_marker_parse_good_line():
    parsed = ex.parse_description_marker(good_line())
    assert parsed is not None and parsed["body_len"] == 12


def test_marker_parse_rejects_wrong_prefix():
    wrong = good_line().replace("[description", "(description", 1)
    assert ex.parse_description_marker(wrong) is None
    assert ex.parse_description_marker(" " + good_line()) is None


def test_the_marker_is_no_content_line_of_an_added_file_hunk():
    # Every content line of an added-file hunk starts with "+"; the marker starts with a backslash
    # and a space, as diff's own "\ No newline at end of file" does, so no file can carry it.
    assert ex.MARKER_LEAD == "\\ " and good_line().startswith("\\ [description not shown: ")
    plain = good_line()[len(ex.MARKER_LEAD):]
    assert ex.parse_description_marker(plain) is None          # the marker's text without the lead
    assert ex.parse_description_marker("+" + plain) is None    # as a content line shows it
    assert ex.parse_description_marker("+" + good_line()) is None
    assert ex.parse_description_marker("\\" + plain) is None  # no space after the backslash


def test_marker_parse_rejects_non_hex_sha():
    assert ex.parse_description_marker(good_line().replace("a" * 64, "g" + "a" * 63, 1)) is None
    assert ex.parse_description_marker(good_line().replace("a" * 64, "A" * 64, 1)) is None
    assert ex.parse_description_marker(good_line().replace("a" * 64, "a" * 63, 1)) is None


def test_marker_parse_rejects_missing_bracket_and_extra_text():
    assert ex.parse_description_marker(good_line()[:-1]) is None
    assert ex.parse_description_marker(good_line() + "x") is None
    assert ex.parse_description_marker(good_line() + "\n") is None
    assert ex.parse_description_marker(good_line() + " [more]") is None


def test_marker_parse_rejects_bad_length():
    assert ex.parse_description_marker(good_line().replace(": 12 bytes", ": -12 bytes")) is None
    assert ex.parse_description_marker(good_line().replace(": 12 bytes", ": 1.2 bytes")) is None
    assert ex.parse_description_marker(good_line().replace(": 12 bytes", ": 012 bytes")) is None
    assert ex.parse_description_marker(good_line().replace(": 12 bytes", ": ١٢ bytes")) is None
    assert ex.parse_description_marker(good_line().replace(": 12 bytes", ": 0x1 bytes")) is None
    assert ex.parse_description_marker(good_line().replace(": 12 bytes", ": bytes")) is None


def test_marker_parse_rejects_malformed_sources():
    h = "a" * 64
    assert ex.parse_description_marker(good_line().replace(f" (sha256 {h})", "")) is None
    assert ex.parse_description_marker(good_line().replace("A.rst", "")) is None
    assert ex.parse_description_marker(good_line().replace(" of the rebuild", "")) is None
    assert ex.parse_description_marker(good_line().replace("description_from_tracked_files]",
                                                            "other]")) is None
    five = ", ".join(f"F{i} (sha256 {h})" for i in range(5))
    line = good_line().replace(f"A.rst (sha256 {h})", five)
    assert ex.parse_description_marker(line) is None
    assert ex.parse_description_marker(good_line().replace("A.rst", "A\tB")) is None


def test_marker_parse_bad_types():
    assert ex.parse_description_marker(None) is None  # type: ignore[arg-type]
    assert ex.parse_description_marker(b"x") is None  # type: ignore[arg-type]
    assert ex.parse_description_marker("") is None
