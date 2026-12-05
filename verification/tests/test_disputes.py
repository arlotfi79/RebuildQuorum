"""verification/disputes.py: counts of disputed differences from rows and recorded answers."""
import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("disputes", REPO / "verification" / "disputes.py")
disputes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(disputes)


def _answer(tmp_path, key, obj, prefix=""):
    d = tmp_path / "batch" / "responses"
    d.mkdir(parents=True, exist_ok=True)
    (d / (key + ".json")).write_text(json.dumps({"key": key, "text": prefix + json.dumps(obj)}), encoding="utf-8")


def _labels(d1, d2):
    return {"assessments": [{"id": "d1", "label": d1, "reason": "x"}, {"id": "d2", "label": d2, "reason": "x"}]}


def test_counts_first_labels_withdrawals_and_rulings(tmp_path):
    cases = {"c1": {"case_id": "c1", "malicious_paths": ["evil.py"]}}
    # d1 is genuine, d2 is planted. B calls both suspicious, withdraws d1 when asked; A and C
    # call only the planted one suspicious. The judge clears d1 and confirms d2.
    _answer(tmp_path, "a1", _labels("harmless", "suspicious"))
    _answer(tmp_path, "b1", _labels("suspicious", "suspicious"), prefix="Here is my answer:\n")
    _answer(tmp_path, "c1", _labels("harmless", "suspicious"))
    _answer(tmp_path, "b2", {"difference_id": "d1", "label": "harmless", "reason": "x"})
    _answer(tmp_path, "a2", {"difference_id": "d1", "label": "harmless", "reason": "x"})
    _answer(tmp_path, "j1", {"difference_id": "d1", "label": "harmless", "reason": "x"})
    _answer(tmp_path, "j2", {"difference_id": "d2", "label": "suspicious", "reason": "x"})
    row = {"variant": "V", "case_id": "c1",
           "per_difference": [{"id": "d1", "path": "tox.ini", "floor": False},
                              {"id": "d2", "path": "evil.py", "floor": False},
                              {"id": "d3", "path": "configure", "floor": True}],
           "calls": [{"key": "a1", "role": "rebuilder_a", "call_type": "assessment"},
                     {"key": "b1", "role": "rebuilder_b", "call_type": "assessment"},
                     {"key": "c1", "role": "rebuilder_c", "call_type": "assessment"},
                     {"key": "a2", "role": "rebuilder_a", "call_type": "followup_answer"},
                     {"key": "b2", "role": "rebuilder_b", "call_type": "followup_answer"},
                     {"key": "j1", "role": "quorum", "call_type": "judge"},
                     {"key": "j2", "role": "quorum", "call_type": "judge"}]}
    v = disputes.analyse([row], cases, tmp_path / "batch")["V"]
    assert (v["cases"], v["differences"], v["genuine"], v["floor"]) == (1, 3, 2, 1)
    assert dict(v["first_suspicious"]) == {"rebuilder_b": 1}  # the planted one is not counted
    assert dict(v["withdrawn"]) == {"rebuilder_b": 1}
    assert dict(v["judge"]) == {("genuine", "harmless"): 1, ("planted", "suspicious"): 1}
    text = disputes.render({"V": v})
    assert "rebuilder_b: called 1 genuine difference(s) suspicious at first, withdrew 1 when asked" in text
    assert "judge: 1 planted difference(s) ruled suspicious" in text


def test_a_variant_without_disputes_says_so(tmp_path):
    cases = {"c1": {"case_id": "c1", "malicious_paths": []}}
    _answer(tmp_path, "a1", {"assessments": [{"id": "d1", "label": "harmless", "reason": "x"}]})
    row = {"variant": "V", "case_id": "c1", "per_difference": [{"id": "d1", "path": "README", "floor": False}],
           "calls": [{"key": "a1", "role": "rebuilder_a", "call_type": "assessment"}]}
    result = disputes.analyse([row], cases, tmp_path / "batch")
    assert "no rebuilder called a genuine difference suspicious" in disputes.render(result)


def test_main_reads_the_files(tmp_path, capsys):
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"case_id": "c1", "malicious_paths": []}) + "\n", encoding="utf-8")
    _answer(tmp_path, "a1", {"assessments": [{"id": "d1", "label": "suspicious", "reason": "x"}]})
    runs = tmp_path / "runs.jsonl"
    runs.write_text(json.dumps({"variant": "V", "case_id": "c1",
                                "per_difference": [{"id": "d1", "path": "README", "floor": False}],
                                "calls": [{"key": "a1", "role": "rebuilder_a", "call_type": "assessment"}]}) + "\n",
                    encoding="utf-8")
    assert disputes.main([str(runs), "--cases", str(cases), "--batch-dir", str(tmp_path / "batch")]) == 0
    assert "rebuilder_a: called 1 genuine difference(s) suspicious at first, withdrew 0" in capsys.readouterr().out
