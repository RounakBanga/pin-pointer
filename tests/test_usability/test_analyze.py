"""The analysis code is checked on SYNTHETIC numbers made up for the test only; they are not study data."""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import analyze_usability as au  # noqa: E402


def test_sus_score_known_answers():
    best = {f"q{i}": 5 if i % 2 == 1 else 1 for i in range(1, 11)}
    worst = {f"q{i}": 1 if i % 2 == 1 else 5 for i in range(1, 11)}
    mid = {f"q{i}": 3 for i in range(1, 11)}
    assert au.sus_score(best) == 100.0 and au.sus_score(worst) == 0.0 and au.sus_score(mid) == 50.0


def test_paired_effect_and_no_effect():
    clear = {f"p{i}": {"A": 100.0 + i, "B": 60.0 + i} for i in range(10)}
    r = au.paired(clear)
    assert r["n"] == 10 and abs(r["mean_diff"] + 40.0) < 1e-9 and r["p_permutation"] < 0.01 and r["ci95"][1] < 0
    flat = {f"p{i}": {"A": 100.0, "B": 100.0 + (1 if i % 2 else -1)} for i in range(10)}
    assert au.paired(flat)["p_permutation"] > 0.5
    assert au.paired({"p0": {"A": 1.0}})["n"] == 0


def test_summary_written_and_marked_pilot(tmp_path):
    with open(tmp_path / "sessions.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["participant", "condition", "task", "seconds", "erc_added", "checklist_done", "checklist_total"])
        for p in ("p1", "p2", "p3"):
            w.writerow([p, "A", "T1", 300, 4, 3, 5])
            w.writerow([p, "B", "T1", 200, 2, 5, 5])
    au.main(str(tmp_path))
    text = (tmp_path / "summary.md").read_text()
    assert "Pilot, not conclusive" in text and "Time to done" in text
