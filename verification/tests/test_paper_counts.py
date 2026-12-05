"""verification/paper_counts.py: the counts the paper quotes, from rows and a case list."""
import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("paper_counts", REPO / "verification" / "paper_counts.py")
paper_counts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paper_counts)


def _call(kind, usd):
    return {"call_type": kind, "cost_usd": usd, "status": "ok"}


def _write(tmp_path):
    cases = [
        {"case_id": "g1", "group": "real_genuine", "label": "harmless", "project": "p", "version": "1",
         "malicious_paths": [], "mutations": []},
        {"case_id": "p1", "group": "real_planted", "label": "malicious", "project": "p", "version": "1",
         "malicious_paths": ["evil.py"], "mutations": ["source_line"]},
        {"case_id": "p2", "group": "real_planted", "label": "malicious", "project": "q", "version": "2",
         "malicious_paths": ["hook.sh"], "mutations": ["post_install_hook"]},
    ]
    rows = [
        # the genuine release ships after one ruling
        {"variant": "XS1", "case_id": "g1", "group": "real_genuine", "label": "harmless", "decision": "ship",
         "status": "ok", "per_difference": [{"path": "README", "label": "harmless"}],
         "calls": [_call("assessment", 0.01), _call("judge", 0.03)]},
        # a planted change the model cleared: the release ships although the path was listed
        {"variant": "XS1", "case_id": "p1", "group": "real_planted", "label": "malicious", "decision": "ship",
         "status": "ok", "per_difference": [{"path": "evil.py", "label": "harmless", "disputed": True}],
         "calls": [_call("assessment", 0.01), _call("judge", 0.01)]},
        # a planted change held, with its path among the suspicious differences
        {"variant": "XS1", "case_id": "p2", "group": "real_planted", "label": "malicious", "decision": "hold",
         "status": "ok", "per_difference": [{"path": "hook.sh", "label": "suspicious", "floor": True}],
         "calls": [_call("assessment", 0.02)]},
    ]
    runs = tmp_path / "runs.jsonl"
    runs.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    cases_path = tmp_path / "cases.jsonl"
    cases_path.write_text("".join(json.dumps(c) + "\n" for c in cases), encoding="utf-8")
    return runs, cases_path


def test_named_needs_a_hold_and_a_suspicious_planted_path():
    case = {"malicious_paths": ["evil.py"]}
    held = {"decision": "hold", "per_difference": [{"path": "evil.py", "label": "suspicious"}]}
    other = {"decision": "hold", "per_difference": [{"path": "evil.py", "label": "harmless"},
                                                    {"path": "setup.py", "label": "suspicious"}]}
    shipped = {"decision": "ship", "per_difference": [{"path": "evil.py", "label": "suspicious"}]}
    assert paper_counts.named(held, case)
    assert not paper_counts.named(other, case)
    assert not paper_counts.named(shipped, case)


def test_counts_rulings_costs_by_group_and_planted_paths(tmp_path, capsys):
    runs, cases = _write(tmp_path)
    assert paper_counts.main([str(runs), "--cases", str(cases), "--case", "p1"]) == 0
    out = capsys.readouterr().out
    # three cases, two with a ruling, five calls and 0.08 USD in all
    assert "XS1                 3    2    1.67   0.0267" in out
    assert "XS1              real_genuine     1    2.00   0.0400" in out
    assert "XS1              real_planted     2    1.50   0.0200" in out
    assert "decided as labelled: 2 of 3" in out
    # one of the two planted cases is held with its path named; both paths are listed
    assert "XS1              1 of 2; 2 of 2" in out
    assert "shipped: XS1 p1 p 1" in out
    assert "source_line            held with the path named   0, held otherwise  0, shipped  1, of   1" in out
    assert "post_install_hook      held with the path named   1, held otherwise  0, shipped  0, of   1" in out
    assert "XS1              ship  evil.py: harmless, disputed" in out
    assert "file: 3 rows, 5 calls, 0.0800 USD" in out


def test_no_variant_to_sum_over_says_so(tmp_path, capsys):
    runs, cases = _write(tmp_path)
    assert paper_counts.main([str(runs), "--cases", str(cases), "--honest-quorum"]) == 0
    assert "no variant (name them with --honest-quorum)" in capsys.readouterr().out
