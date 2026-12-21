"""2026-12-21 H1 batch (obs 0268 0269 0276 0279 0280), user-approved: one test per item.
0276 is the behaviour change: a text-file Read carrying `pages` is REDIRECTED (updatedInput),
never blocked, when the value is safely rewritable. Run: pytest tests/test_d28_batch_20261221.py -q"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("wys_d28", ROOT / "bin" / "watch-your-step.py")
assert spec and spec.loader
wys = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wys)
RULES = json.loads((ROOT / "rules" / "rules.json").read_text())["rules"]


def ev_read(ti):
    return wys.evaluate("Read", ti, shell="zsh", user="t", rules=RULES, cwd=str(ROOT))


def hook_read(ti):
    ev = ev_read(ti)
    return wys.hook_output(ev, tool_input=ti)


def hits_bash(cmd):
    return {h["id"]: h for h in wys.evaluate("Bash", {"command": cmd},
                                             shell="zsh", user="t", rules=RULES, cwd=str(ROOT))}


# --- 0276: Read pages on a text file is rewritten, not blocked ------------------------------

def test_pages_range_on_text_redirects_to_offset_limit():
    ti = {"file_path": "/x/tests/test_remote_session.py", "pages": "640-770"}
    out = hook_read(ti)
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "allow"
    upd = out["hookSpecificOutput"]["updatedInput"]
    assert upd.get("offset") == 640 and upd.get("limit") == 131, upd
    assert "pages" not in upd, "the pages key must be dropped, not left to be ignored again"
    assert "rewritten" in out["hookSpecificOutput"]["additionalContext"]


def test_bare_pages_1_dropped_content_unchanged():
    # pages=1 on a text file reads from line 1 either way: the rewrite drops the key and
    # explains, never invents a page size.
    ti = {"file_path": "/x/notes.md", "pages": 1}
    out = hook_read(ti)
    upd = out["hookSpecificOutput"]["updatedInput"]
    assert "pages" not in upd and "offset" not in upd and "limit" not in upd
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_existing_offset_limit_survive_the_bare_drop():
    ti = {"file_path": "/x/notes.md", "pages": 2, "offset": 50, "limit": 10}
    upd = hook_read(ti)["hookSpecificOutput"]["updatedInput"]
    assert upd.get("offset") == 50 and upd.get("limit") == 10 and "pages" not in upd


def test_pdf_pages_still_no_verdict():
    assert hook_read({"file_path": "/x/doc.pdf", "pages": 2}) is None


def test_unparseable_pages_still_blocks():
    ev = ev_read({"file_path": "/x/notes.md", "pages": "abc"})
    h = [x for x in ev if x["id"] == "tool/read-pages-non-pdf"]
    assert h and h[0]["severity"] == "block" and "redirect" not in h[0]


def test_reversed_range_still_blocks():
    ev = ev_read({"file_path": "/x/notes.md", "pages": "770-640"})
    h = [x for x in ev if x["id"] == "tool/read-pages-non-pdf"]
    assert h and h[0]["severity"] == "block" and "redirect" not in h[0]


# --- 0268: VAR=x prefix scopes to one command; a later bare $VAR is empty -------------------

def test_env_prefix_used_after_chain_warns():
    h = hits_bash("f=/tmp/a.py wc -l $f.py && sed -n 3p $f")
    assert h["shell/env-prefix-scope"]["severity"] == "warn"
    assert "$f" in h["shell/env-prefix-scope"]["detail"]


def test_env_prefix_used_after_newline_warns():
    # the incident shape (obs 0268): a heredoc feeder, then a later statement reading $f
    cmd = "f=$W/CHANGELOG.md python3 - <<'EOF'\nprint(1)\nEOF\nsed -n 3,8p $f"
    assert "shell/env-prefix-scope" in hits_bash(cmd)


def test_use_within_the_prefixed_command_only_passes():
    assert "shell/env-prefix-scope" not in hits_bash("FOO=bar env | grep FOO=bar")


def test_quoted_use_inside_the_prefixed_command_passes():
    assert "shell/env-prefix-scope" not in hits_bash("FOO=bar sh -c 'echo $FOO'")


def test_no_prefix_no_verdict():
    assert "shell/env-prefix-scope" not in hits_bash("f=/tmp/a.py; wc -l \"$f\"")


# --- 0269: a backtick inside a sed program no-ops the mutation ------------------------------

def test_sed_with_backtick_warns():
    h = hits_bash("sed -i '' 's/see `x` here/see y/' file.md")
    assert h["shell/sed-mutation-specials"]["severity"] == "warn"
    assert "landed" in h["shell/sed-mutation-specials"]["fix"].lower()


def test_sed_without_backtick_passes():
    assert "shell/sed-mutation-specials" not in hits_bash("sed -i '' 's/a/b/' file.md")


# --- 0280: executing an app bundle's main binary launches the GUI ---------------------------

def test_bundle_binary_exec_warns():
    h = hits_bash("/Applications/Lunar.app/Contents/MacOS/Lunar --help")
    assert h["shell/app-bundle-binary"]["severity"] == "warn"
    assert "CLI wrapper" in h["shell/app-bundle-binary"]["fix"]


def test_strings_probe_passes():
    assert "shell/app-bundle-binary" not in hits_bash(
        "strings /Applications/Lunar.app/Contents/MacOS/Lunar | grep '\"$@\"'")


def test_open_launch_passes():
    assert "shell/app-bundle-binary" not in hits_bash("open -g -a Lunar")


# --- 0279: the worktree venv rule names the editable-install trap ---------------------------

def test_worktree_env_rule_names_editable():
    rule = next(r for r in RULES if r["id"] == "git/worktree-add-env-dirs")
    assert "editable" in rule["fix"].lower(), rule["fix"]
    assert "uv pip install -e" in rule["fix"], rule["fix"]
