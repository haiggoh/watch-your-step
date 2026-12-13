"""2026-12-13 D9/D10/D15/D21 batch (obs 0110 0115 0124 0129 0131 0146 0153 0161 0156 0221):
one test per item. Run: pytest tests/test_d20_batch_20261213.py -q"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("wys_batch", ROOT / "bin" / "watch-your-step.py")
assert spec and spec.loader
wys = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wys)
RULES = json.loads((ROOT / "rules" / "rules.json").read_text())["rules"]
BY_ID = {r["id"]: r for r in RULES}


def hits(cmd, shell="zsh", tool="Bash", ti=None, cwd=None):
    return wys.evaluate(tool, ti if ti is not None else {"command": cmd},
                        shell=shell, user="t", rules=RULES, cwd=str(cwd or ROOT))


def ids(cmd, **kw):
    return {h["id"]: h for h in hits(cmd, **kw)}


# --- 0110 / D9: ps-argv blocks unnarrowed, warns when narrowed, allow-escapes ---

def test_ps_aux_blocks():
    h = ids("ps aux")["secrets/ps-argv"]
    assert h["severity"] == "block"


def test_pgrep_fl_blocks():
    assert ids("pgrep -fl claude")["secrets/ps-argv"]["severity"] == "block"


def test_ps_aux_narrowed_downgrades_to_warn():
    h = ids("ps aux | wc -l")["secrets/ps-argv"]
    assert h["severity"] == "warn"


def test_pgrep_x_is_quiet():
    assert "secrets/ps-argv" not in ids("pgrep -x claude")


def test_ps_argv_allow_escape_passes():
    assert "secrets/ps-argv" not in ids("ps aux # wys:allow secrets/ps-argv")


# --- 0221: glob inside --include= is detected like a bare glob ---

def test_include_glob_flag_detected(tmp_path):
    assert "zsh/unmatched-glob" in ids("grep -rn x --include=*.py .", cwd=tmp_path)


def test_include_glob_quiet_when_matches_exist(tmp_path):
    (tmp_path / "a.py").write_text("x")
    assert "zsh/unmatched-glob" not in ids("grep -rn x --include=*.py .", cwd=tmp_path)


# --- 0146: zsh dquote var suffix ---

def test_dquote_var_subscript_warns_zsh():
    assert "zsh/dquote-var-suffix" in ids('echo "$v[0]"')


def test_dquote_var_colon_modifier_warns_zsh():
    assert "zsh/dquote-var-suffix" in ids('git show "$t:bin/x.sh"')


def test_braced_var_quiet():
    assert "zsh/dquote-var-suffix" not in ids('echo "${v}[0]"')


def test_same_text_in_bash_quiet():
    assert "zsh/dquote-var-suffix" not in ids('echo "$v[0]"', shell="bash")


# --- 0124: mid-line hash comment swallowing a chain ---

def test_midline_comment_chain_warns():
    assert "shell/hash-comment-chain" in ids("git checkout -- f # wys:allow git/x && git status")


def test_end_of_line_comment_quiet():
    assert "shell/hash-comment-chain" not in ids("git status # just a note")


def test_hash_inside_commit_message_quiet():
    assert "shell/hash-comment-chain" not in ids('git commit -m "fix #1 && tests"')


# --- 0129: pattern-rule verdicts quote the matched fragment ---

def test_block_detail_quotes_fragment():
    h = ids('echo "$40"')["shell/dollar-digit-in-dquote"]
    assert "matched" in (h.get("detail") or ""), h


# --- 0161 / 0153 / 0131: rule text pins ---

def test_discards_uncommitted_fix_names_rebase_ours_theirs():
    assert "--ours/--theirs" in BY_ID["git/discards-uncommitted"]["fix"]


def test_staged_conflict_fix_names_rebase_stages():
    assert ":2:" in BY_ID["git/staged-conflict-markers"]["fix"]


def test_unmatched_glob_text_names_bareglobqual():
    rule = BY_ID["zsh/unmatched-glob"]
    assert "bareglobqual" in rule["fix"] and "(N) fails here too" in rule["primer"]


# --- 0115: Read pages= on non-PDF fires (rule already existed; executed test pinned here) ---

def test_read_pages_non_pdf_fires():
    h = hits(None, tool="Read", ti={"file_path": "/x/src/a.tsx", "pages": "2"})
    assert "tool/read-pages-non-pdf" in {x["id"] for x in h}


# --- 0156 / D21: Write to an existing unread file redirects to a suffixed sibling ---

def _write_hit(tmp_path, monkeypatch, target_exists=True, read_first=False):
    monkeypatch.setenv("WYS_READS_DIR", str(tmp_path / "reads"))
    tgt = tmp_path / "out.md"
    if target_exists:
        tgt.write_text("existing content\n")
    if read_first:
        wys.record_read("Read", {"file_path": str(tgt)}, session="s1")
    ev = wys.evaluate("Write", {"file_path": str(tgt), "content": "new"},
                      shell="zsh", user="t", rules=RULES, cwd=str(tmp_path), session="s1")
    return wys.hook_output(ev, tool_input={"file_path": str(tgt), "content": "new"})


def test_write_existing_unread_redirects(tmp_path, monkeypatch):
    out = _write_hit(tmp_path, monkeypatch)
    hso = out["hookSpecificOutput"]
    assert hso["permissionDecision"] == "allow"
    new_path = hso["updatedInput"]["file_path"]
    assert new_path.endswith(".unread-1.md") and "out.md" != new_path
    assert not Path(new_path).exists()  # redirect only, nothing written


def test_write_after_read_no_redirect(tmp_path, monkeypatch):
    out = _write_hit(tmp_path, monkeypatch, read_first=True)
    assert out is None or "updatedInput" not in out["hookSpecificOutput"]


def test_write_new_file_no_redirect(tmp_path, monkeypatch):
    out = _write_hit(tmp_path, monkeypatch, target_exists=False)
    assert out is None or "updatedInput" not in out["hookSpecificOutput"]
