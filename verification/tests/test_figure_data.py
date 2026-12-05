"""verification/figure_data.py: the numbers behind the three figures, from rows, cases and answers."""
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("figure_data", REPO / "verification" / "figure_data.py")
figure_data = importlib.util.module_from_spec(spec)
spec.loader.exec_module(figure_data)


def _answer(tmp_path, key, payload):
    (tmp_path / (key + ".json")).write_text(json.dumps({"text": json.dumps(payload)}), encoding="utf-8")
    return key


def _fixture(tmp_path):
    resp = tmp_path / "responses"
    resp.mkdir()
    ka = _answer(resp, "ka", {"assessments": [{"id": "d1", "label": "suspicious", "reason": "A first"},
                                              {"id": "d2", "label": "harmless", "reason": "other"}]})
    kb = _answer(resp, "kb", {"assessments": [{"id": "d1", "label": "harmless", "reason": "B first"}]})
    kf = _answer(resp, "kf", {"difference_id": "d1", "label": "harmless", "reason": "A follow-up"})
    kj = _answer(resp, "kj", {"difference_id": "d1", "label": "harmless", "reason": "ruling"})
    cases = [
        {"case_id": "g1", "group": "real_genuine", "project": "pa", "version": "1", "malicious_paths": []},
        {"case_id": "g2", "group": "real_genuine", "project": "pb", "version": "2", "malicious_paths": []},
        {"case_id": "g3", "group": "real_genuine", "project": "pc", "version": "3", "malicious_paths": []},
        {"case_id": "p1", "group": "real_planted", "project": "pc", "version": "3",
         "malicious_paths": ["setup.py"], "notes": "a hook added"},
    ]
    diff = lambda i, kind, path, label, floor=False, disputed=False: {  # noqa: E731
        "id": i, "kind": kind, "path": path, "label": label, "floor": floor, "disputed": disputed,
        "reason": "r-" + path}
    calls = [{"role": "rebuilder_a", "call_type": "assessment", "key": "ka"},
             {"role": "rebuilder_a", "call_type": "followup_answer", "key": "kf"},
             {"role": "rebuilder_b", "call_type": "assessment", "key": "kb"},
             {"role": "quorum", "call_type": "judge", "key": "kj"}]
    rows = []
    for v in ("TS1-floor-on", "TS1-explain", "TS1-floor-off"):
        rows.append({"variant": v, "case_id": "g1", "group": "real_genuine", "project": "pa", "version": "1",
                     "decision": "hold", "reasons": [], "calls": [],
                     "per_difference": [diff("d1", "modified", "pyproject.toml", "suspicious", floor=True)]})
        rows.append({"variant": v, "case_id": "g2", "group": "real_genuine", "project": "pb", "version": "2",
                     "decision": "hold", "reasons": [], "calls": [],
                     "per_difference": [diff("d1", "modified", "x.py", "suspicious")]})
        rows.append({"variant": v, "case_id": "g3", "group": "real_genuine", "project": "pc", "version": "3",
                     "decision": "ship", "reasons": [], "calls": [],
                     "per_difference": [diff("d1", "removed", "docs/", "harmless")]})
    rows.append({"variant": "TS1-explain", "case_id": "p1", "group": "real_planted", "project": "pc",
                 "version": "3", "decision": "hold", "reasons": ["d1 setup.py is suspicious"], "calls": calls,
                 "per_difference": [diff("d1", "modified", "setup.py", "suspicious", disputed=True),
                                    diff("d2", "removed", "docs/", "harmless")]})
    rows.append({"variant": "TS1-explain", "case_id": "g2b", "group": "real_genuine", "project": "pb",
                 "version": "2", "decision": "ship",
                 "reasons": ["pyproject.toml is not a difference by a tool check", "unrelated"],
                 "calls": [], "per_difference": []})
    runs = tmp_path / "runs.jsonl"
    runs.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    cases_path = tmp_path / "cases.jsonl"
    cases_path.write_text("".join(json.dumps(c) + "\n" for c in cases), encoding="utf-8")
    return rows, {c["case_id"]: c for c in cases}, resp, runs, cases_path


def test_held_genuine_names_the_cause(tmp_path):
    rows, cases, *_ = _fixture(tmp_path)
    data = figure_data.section_held(rows, cases)
    held = data["TS1-explain"]["held"]
    assert {(h["project"], h["version"], h["cause"]) for h in held} == {
        ("pa", "1", "floor rule"), ("pb", "2", "models")}
    assert [len(d["held"]) for d in data.values()] == [2, 2, 2]


def test_motivation_reads_genuine_and_planted_case(tmp_path):
    rows, cases, *_ = _fixture(tmp_path)
    m = figure_data.section_motivation(rows, cases, "pc", "3")
    assert m["genuine"]["case_id"] == "g3" and m["genuine"]["decision"] == "ship"
    assert m["genuine"]["differences"] == [{"kind": "removed", "path": "docs/"}]
    assert m["planted"]["notes"] == "a hook added"
    assert m["planted"]["planted_differences"] == [
        {"kind": "modified", "path": "setup.py", "label": "suspicious", "floor": False}]


def test_example_reads_labels_followup_and_judge(tmp_path):
    rows, _, resp, *_ = _fixture(tmp_path)
    e = figure_data.example(rows, str(resp), "p1", "setup.py", "TS1-explain")
    assert e["decision"] == "hold"
    assert e["difference"]["disputed"] is True and e["difference"]["kind"] == "modified"
    assert e["first_labels"]["rebuilder_a"] == {"label": "suspicious", "reason": "A first"}
    assert e["first_labels"]["rebuilder_b"]["label"] == "harmless"
    assert "rebuilder_c" not in e["first_labels"]
    assert e["followups"] == {"rebuilder_a": [{"label": "harmless", "reason": "A follow-up"}]}
    assert e["judge"] == {"label": "harmless", "reason": "ruling"}


def test_example_path_absent_from_differences(tmp_path):
    rows, _, resp, *_ = _fixture(tmp_path)
    e = figure_data.example(rows, str(resp), "g2b", "pyproject.toml", "TS1-explain")
    assert e["difference"] is None and e["decision"] == "ship"
    assert e["reasons"] == ["pyproject.toml is not a difference by a tool check"]


def test_example_missing_row_and_response(tmp_path):
    rows, _, resp, *_ = _fixture(tmp_path)
    assert figure_data.example(rows, str(resp), "nope", "x", "TS1-explain")["row"] is False
    assert figure_data.read_response(str(resp), "missing") is None


def test_parse_example():
    assert figure_data.parse_example("t076:sniffio/_impl.py") == ("t076", "sniffio/_impl.py")
    with pytest.raises(ValueError):
        figure_data.parse_example("t076")


def test_main_runs_on_synthetic_files(tmp_path, capsys):
    _, _, resp, runs, cases = _fixture(tmp_path)
    assert figure_data.main([str(runs), "--cases", str(cases), "--responses", str(resp),
                             "--motivation-project", "pc", "--motivation-version", "3",
                             "--example", "p1:setup.py"]) == 0
    assert "Genuine releases held, by cause" in capsys.readouterr().out


def test_real_files_counts_of_held_genuine_releases():
    runs = REPO / "output" / "results" / "test-set" / "runs.jsonl"
    cases = REPO / "data" / "real" / "cases-heldout3.jsonl"
    responses = REPO / "data" / "batch" / "responses"
    if not (runs.exists() and cases.exists() and responses.is_dir()):
        pytest.skip("the logged run of the test set is not here")
    data = figure_data.section_held(figure_data.load_jsonl(runs),
                                    {c["case_id"]: c for c in figure_data.load_jsonl(cases)})
    assert [len(data[v]["held"]) for v in ("TS1-floor-on", "TS1-explain", "TS1-floor-off")] == [6, 4, 2]
