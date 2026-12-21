"""watch-your-step: the SessionStart primer — every rule carries a one-line reminder, within budget.

The primer is PREVENTION: it tells the model each trap once at session start, so the PreToolUse
guard stays a safety net that rarely fires. This file is the barrier — a rule added without a
primer fails the suite, and so does a primer over budget."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "watch-your-step.py"
HOOKS = ROOT / "hooks" / "hooks.json"
RULES = json.loads((ROOT / "rules" / "rules.json").read_text())["rules"]
NOTES = json.loads((ROOT / "rules" / "rules.json").read_text()).get("primer_notes", [])

spec = importlib.util.spec_from_file_location("wys", SCRIPT)
assert spec and spec.loader
wys = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wys)


def run_cli(args=(), env_extra=None):
    env = dict(os.environ, WATCH_YOUR_STEP_SHELL="zsh")
    env.pop("WATCH_YOUR_STEP_DISABLE", None)
    env.pop("WATCH_YOUR_STEP_RULES", None)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=20)

PRIMER_MAX_LINE = 110    # chars per rule's primer / note line
# 2026-11-18: raised 2400 -> 2900 to absorb the 3 primer_notes migrated from memory
# (guard-block remedy, harness rm-in-bash-c, sandbox git/gh) — they move bytes from the always-
# loaded MEMORY.md index to here, so the always-loaded total barely changes.
# 2026-11-25: raised 2900 -> 4000 to absorb the 10 run-5 §C memory primer notes
# (plan 2026-11-25-memory-plugin-primer Task 1) — same move-bytes-from-index rationale.
# 2026-11-26: raised 4000 -> 4100 for git/force-push-published (plan 2026-11-26-merge-not-rebase-published-branches)
# 2026-11-30: raised 4100 -> 4200 for shell/background-rc-tail (obs 0173; the block was at 4097 before it)
# 2026-11-30: raised 4200 -> 4300 for zsh/tied-array-clobber (session 370fc1a5; the block was at 4161 before it)
# 2026-12-21: raised 5100 -> 5450 for the user-approved H1 batch (obs 0268/0269/0276/0280:
#                          3 new rules — env-prefix-scope, sed-mutation-specials, app-bundle-binary;
#                          the block was at 5395 before them)
PRIMER_MAX_TOTAL = 5450  # chars for all primers + notes together (the injected block's budget;
#                          4300 -> 4400 by user decision 2026-12-09 for git/worktree-add-env-dirs;
#                          4400 -> 5100 on 2026-12-10 for the obs 0196/0230/0236 primer notes + 3 new rules)


def test_every_rule_has_a_primer_within_budget():
    total = 0
    for rule in RULES:
        primer = rule.get("primer")
        assert isinstance(primer, str) and primer.strip(), f"{rule['id']} has no primer"
        assert len(primer) <= PRIMER_MAX_LINE, \
            f"{rule['id']}: primer is {len(primer)} chars (max {PRIMER_MAX_LINE}): {primer!r}"
        total += len(primer)
    for note in NOTES:
        assert isinstance(note, str) and note.strip() and len(note) <= PRIMER_MAX_LINE, \
            f"primer_note over budget: {note!r}"
        total += len(note)
    assert total <= PRIMER_MAX_TOTAL, f"primers total {total} chars (budget {PRIMER_MAX_TOTAL})"


def test_no_rule_text_recommends_the_refused_zsh_f_flag():
    # 2026-11-30 (observation 0180; probes P1/P4 refused twice, P0/P2/P3 ran twice): the
    # harness removal-safety check refuses commands containing the zsh ${(f)…} flag form,
    # so no rule text (primer/note/fix/message) may recommend it.
    bad = "${(f)"
    for rule in RULES:
        for field in ("primer", "note", "fix", "message"):
            text = rule.get(field, "")
            assert bad not in text, rule["id"] + ": " + field + " recommends the refused form: " + repr(text)
    for note in NOTES:
        assert bad not in note, "primer_note recommends the refused form: " + repr(note)


def test_skill_md_does_not_restate_the_primer_budget():
    # The budgets live above; a copied figure in the skill drifted once (2,400 vs 4100), so the
    # skill must point at the constants by name and carry no "<number> chars" of its own.
    import re
    skill = (ROOT / "skills" / "watch-your-step" / "SKILL.md").read_text()
    # [\s-]+: the 2,400 copy wrapped across a line, and "110-char"; char(acter)s?: every spelling
    copies = re.findall(r"\d[\d,]*[\s-]+char(?:acter)?s?\b", skill)
    assert not copies, f"SKILL.md restates a budget figure {copies}; name the constant instead"
    assert "PRIMER_MAX_TOTAL" in skill and "PRIMER_MAX_LINE" in skill


def test_primer_lists_every_enabled_rule_for_the_shell():
    text = wys.build_primer(RULES, shell="zsh", disabled=set(), notes=NOTES)
    assert text
    for rule in RULES:  # zsh excludes no rule (shells == [] means all shells)
        assert rule["primer"] in text, rule["id"]
    for note in NOTES:
        assert note in text
    assert "zsh/" in text and "git/" in text and "notes/" in text  # grouped by prefix


def test_primer_cli_emits_session_start_json():
    p = run_cli(["primer"])
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    for rule in RULES:
        assert rule["primer"] in out["additionalContext"]
    for note in NOTES:
        assert note in out["additionalContext"]


def test_disable_all_prints_nothing():
    assert wys.build_primer(RULES, shell="zsh", disabled="all") == ""
    p = run_cli(["primer"], env_extra={"WATCH_YOUR_STEP_DISABLE": "all"})
    assert p.returncode == 0 and p.stdout == ""


def test_disabled_ids_are_omitted():
    disabled = {"git/add-all", "shell/backtick-in-dquote"}
    text = wys.build_primer(RULES, shell="zsh", disabled=disabled)
    for rid in disabled:
        primer = next(r["primer"] for r in RULES if r["id"] == rid)
        assert primer not in text, rid
    assert len([ln for ln in text.splitlines() if ln.startswith("  - ")]) == len(RULES) - len(disabled)
    p = run_cli(["primer"], env_extra={"WATCH_YOUR_STEP_DISABLE": "git/add-all,shell/backtick-in-dquote"})
    ctx = json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
    primer = next(r["primer"] for r in RULES if r["id"] == "git/add-all")
    assert primer not in ctx


def test_bash_shell_omits_zsh_only_rules():
    text = wys.build_primer(RULES, shell="bash", disabled=set())
    zsh_only = [r for r in RULES if r["shells"] == ["zsh"]]
    assert len(zsh_only) == 8, "expected the 8 zsh-only rules (obs 0146 added one)"
    for r in zsh_only:
        assert r["primer"] not in text, r["id"]
    for r in RULES:
        if not r["shells"]:
            assert r["primer"] in text, r["id"]
    p = run_cli(["primer"], env_extra={"WATCH_YOUR_STEP_SHELL": "bash"})
    ctx = json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
    assert zsh_only[0]["primer"] not in ctx


def test_primer_names_detected_shell_and_pins_its_group_first():
    # 2026-11-16: zsh/equals-word fired 3x in one session while its group rendered LAST
    # (alphabetical, line 30 of 36). The primer must name the detected shell and pin its
    # group first, so shell-scoped traps are the first lines a model reads.
    text = wys.build_primer(RULES, shell="zsh", disabled=set())
    lines = text.splitlines()
    assert lines[1].startswith("shell detected: zsh"), lines[1]
    assert "EVERY Bash call" in lines[1]
    groups = [ln for ln in lines if ln.endswith("/")]
    assert groups[0] == "zsh/", groups
    assert groups[1:] == sorted(groups[1:])
    # a shell with no dedicated group gets the fallback banner, alphabetical order
    btext = wys.build_primer(RULES, shell="fish", disabled=set())
    blines = btext.splitlines()
    assert blines[1].startswith("shell detected: fish")
    assert "no fish-specific rules" in blines[1]
    bgroups = [ln for ln in blines if ln.endswith("/")]
    assert "zsh/" not in bgroups and bgroups == sorted(bgroups)


def test_corrupt_rules_file_prints_nothing_exit_0(tmp_path):
    bad = tmp_path / "rules.json"
    bad.write_text("{not json")
    p = run_cli(["primer"], env_extra={"WATCH_YOUR_STEP_RULES": str(bad)})
    assert p.returncode == 0 and p.stdout == ""


def test_primer_help_runs_without_output_json():
    for args in (["--help"], ["primer", "--help"]):
        p = run_cli(args)
        assert p.returncode == 0 and "hookSpecificOutput" not in p.stdout
    bad = run_cli(["primer", "--bogus"])
    assert bad.returncode == 2 and "usage" in bad.stderr.lower()


def test_hooks_json_registers_primer_on_session_start():
    hooks = json.loads(HOOKS.read_text())["hooks"]
    primer_entries = [h for e in hooks["SessionStart"] for h in e["hooks"]
                      if "watch-your-step.py" in h["command"] and " primer" in h["command"]]
    assert len(primer_entries) == 1
    assert primer_entries[0].get("timeout") == 5
