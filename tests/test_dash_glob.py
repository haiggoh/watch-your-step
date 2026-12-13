"""shell/dash-glob-as-options: a bare glob whose matches start with '-' hands the command OPTIONS.

Incident shape (2026-11-24 and 2026-12-01): inside ~/.claude/projects every session folder is named
-Users-<name>, so `grep -l PAT */*.jsonl` expands to `-Users-…/x.jsonl` words that grep parses as
flags. It examines nothing, and with 2>/dev/null it prints nothing: a zero-hit result that looks
exactly like "no match". The verdict depends on the files that exist where the command runs.
"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("wys_dash", ROOT / "bin" / "watch-your-step.py")
assert spec and spec.loader
wys = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wys)
RULES = json.loads((ROOT / "rules" / "rules.json").read_text())["rules"]
RULE = "shell/dash-glob-as-options"


def hits(cmd, cwd):
    return {h["id"]: h for h in wys.evaluate(
        "Bash", {"command": cmd}, shell="zsh", user="t", rules=RULES, cwd=str(cwd))}


def projects(tmp_path, name="-Users-x"):
    d = tmp_path / name
    d.mkdir()
    (d / "a.jsonl").write_text("{}\n")
    return tmp_path


def test_the_measured_command_is_blocked(tmp_path):
    h = hits("grep -l PAT */*.jsonl 2>/dev/null", projects(tmp_path))
    assert RULE in h and h[RULE]["severity"] == "block"


def test_the_detail_names_the_dash_match(tmp_path):
    h = hits("ls */*.jsonl", projects(tmp_path))
    assert "-Users-x/a.jsonl" in h[RULE].get("detail", "")


def test_no_dash_match_stays_quiet(tmp_path):
    # positive control: the same glob over a folder without a leading dash is fine
    assert RULE not in hits("grep -l PAT */*.jsonl", projects(tmp_path, "Users-x"))


def test_dot_slash_prefix_is_safe(tmp_path):
    assert RULE not in hits("grep -l PAT ./*/*.jsonl", projects(tmp_path))


def test_end_of_options_marker_is_safe(tmp_path):
    assert RULE not in hits("grep -l PAT -- */*.jsonl", projects(tmp_path))


def test_a_double_dash_in_another_statement_does_not_protect(tmp_path):
    assert RULE in hits("echo -- ; grep -l PAT */*.jsonl", projects(tmp_path))


def test_quoted_pattern_is_the_tools_business(tmp_path):
    assert RULE not in hits("find . -maxdepth 2 -name '*.jsonl'", projects(tmp_path))


def test_absolute_glob_expands_to_slash_paths(tmp_path):
    p = projects(tmp_path)
    assert RULE not in hits(f"grep -l PAT {p}/*/*.jsonl", p)


def test_cd_in_the_command_moves_the_base(tmp_path):
    p = projects(tmp_path)
    sub = p / "outer"
    sub.mkdir()
    assert RULE in hits("cd .. && grep -l PAT */*.jsonl", sub)


def test_bare_star_over_a_dash_file(tmp_path):
    (tmp_path / "-rf").write_text("")
    (tmp_path / "keep").write_text("")
    assert RULE in hits("ls *", tmp_path)


def test_allow_marker_lets_it_through(tmp_path):
    assert RULE not in hits(f"grep -l PAT */*.jsonl  # wys:allow {RULE}", projects(tmp_path))


def test_stops_at_the_second_dash_match_never_expands_all(tmp_path, monkeypatch):
    """2026-12-13: glob.glob + sorted() over 4532 project folders took 2.6-5.3 s per Bash call and
    likely passed the 10 s hook timeout under load, so this BLOCK rule failed open."""
    for i in range(50):
        projects(tmp_path, f"-Users-{i:02d}")
    consumed = []
    real_iglob = wys.glob.iglob

    def counting_iglob(*a, **k):
        for p in real_iglob(*a, **k):
            consumed.append(p)
            yield p

    def no_full_glob(*a, **k):
        raise AssertionError("full glob.glob expansion: must stop at the first dash matches")

    monkeypatch.setattr(wys.glob, "iglob", counting_iglob)
    monkeypatch.setattr(wys.glob, "glob", no_full_glob)
    only = [r for r in RULES if r["id"] == RULE]  # count THIS rule's expansion alone
    h = {x["id"]: x for x in wys.evaluate("Bash", {"command": "grep -l PAT */*.jsonl"}, shell="zsh",
                                          user="t", rules=only, cwd=str(tmp_path))}
    assert RULE in h and "and more" in h[RULE].get("detail", ""), h
    assert len(consumed) <= 2, len(consumed)
