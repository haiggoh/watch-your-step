"""Stateful git rules: proven against REAL temporary repos, because their verdict depends on repo state."""
import importlib.util
import json
import os
import pathlib
import time
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("wys_git", ROOT / "bin" / "watch-your-step.py")
assert spec and spec.loader
wys = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wys)
RULES = json.loads((ROOT / "rules" / "rules.json").read_text())["rules"]
TESTED = {"git/staged-conflict-markers", "git/worktree-remove-ignored", "git/worktree-add-dirty",
          "git/stash-untracked", "git/branch-delete-unrecoverable", "git/discards-uncommitted",
          "git/pathspec-case", "git/switch-in-primary", "git/force-push-published",
          "git/worktree-add-env-dirs", "git/inflight-op-destroy"}
TESTED_ELSEWHERE = {"zsh/unmatched-glob",            # proven in tests/test_unmatched_glob.py
                    "tool/edit-anchor-mid-indent",   # proven in tests/test_tool_rules.py
                    "shell/python-shebang-mismatch", # proven in tests/test_shebang_rule.py
                    "python/pytest-n-without-xdist", # proven in tests/test_pytest_n_xdist.py
                    "shell/dash-glob-as-options",     # proven in tests/test_dash_glob.py
                    "tool/write-overwrite-unread"}    # proven in tests/test_d20_batch_20261213.py
MARKED = "a\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> branch\n"


def sh(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    sh(r, "init", "-q", "-b", "main")
    (r / "ok.txt").write_text("fine\n")
    sh(r, "add", "ok.txt")
    sh(r, "commit", "-q", "-m", "init")
    return r


def fired(cmd, cwd, rule):
    return rule in {h["id"] for h in wys.evaluate("Bash", {"command": cmd}, shell="zsh", user="t", rules=RULES, cwd=str(cwd))}


def git_ignored_paths(wt):
    """What `git status --porcelain --ignored` reports there, minus the '!! ' marker."""
    p = subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=str(wt),
                       capture_output=True, text=True)
    return [ln[3:] for ln in p.stdout.splitlines() if ln.startswith("!! ")]


def git_status_paths(wt, untracked_all=False):
    """Every path git reports there — '!! ' ignored AND '?? ' untracked — marker-stripped.

    With untracked_all=False (the default, and what the guard uses) git collapses untracked
    directories to 'sub/'; that collapsed form is the interesting one for the guard, because the
    name alone cannot tell junk from a ledger.
    """
    cmd = ["git", "status", "--porcelain", "--ignored"]
    if untracked_all:
        cmd.append("--untracked-files=all")
    p = subprocess.run(cmd, cwd=str(wt), capture_output=True, text=True)
    return [ln[3:] for ln in p.stdout.splitlines() if ln.startswith(("!! ", "?? "))]


def test_every_stateful_rule_has_state_based_tests():
    assert {r["id"] for r in RULES if r.get("stateful")} == TESTED | TESTED_ELSEWHERE


def test_commit_with_staged_markers_is_blocked(repo):
    (repo / "plugin.json").write_text(MARKED)
    sh(repo, "add", "plugin.json")
    assert fired('git commit -m "merge"', repo, "git/staged-conflict-markers")
    assert fired("git rebase --continue", repo, "git/staged-conflict-markers")


def test_add_then_continue_in_one_command_reads_the_file(repo):
    (repo / "plugin.json").write_text(MARKED)  # not staged yet: the add runs in the same command
    assert fired("git add plugin.json && git rebase --continue", repo, "git/staged-conflict-markers")


def test_cd_and_dash_C_are_followed(repo, tmp_path):
    (repo / "plugin.json").write_text(MARKED)
    sh(repo, "add", "plugin.json")
    assert fired(f"cd {repo} && git commit -m x", tmp_path, "git/staged-conflict-markers")
    assert fired(f"git -C {repo} commit -m x", tmp_path, "git/staged-conflict-markers")


def test_clean_commit_and_setext_heading_pass(repo):
    (repo / "README.md").write_text("Title\n=======\n\ntext\n")  # a markdown H1 underline is not a marker
    sh(repo, "add", "README.md")
    assert not fired('git commit -m "docs"', repo, "git/staged-conflict-markers")
    assert not fired("git add README.md && git rebase --continue", repo, "git/staged-conflict-markers")


def test_unresolvable_directory_gives_no_verdict(repo):
    assert not fired('cd "$SOMEWHERE" && git commit -m x', repo, "git/staged-conflict-markers")


def test_worktree_with_unique_ignored_file_warns(repo):
    (repo / ".gitignore").write_text("*.log\n.superpowers/\n__pycache__/\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "feature")
    (wt / ".superpowers").mkdir()
    (wt / ".superpowers" / "progress.md").write_text("the only copy\n")
    assert fired(f"git worktree remove {wt}", repo, "git/worktree-remove-ignored")
    assert fired("git worktree remove --force ../wt", repo, "git/worktree-remove-ignored")


def test_block_message_names_the_risky_paths(repo):
    """2026-12-10: an unnamed block was blamed on .venv (already exempt) and the real file was never found."""
    (repo / ".gitignore").write_text(".superpowers/\n.venv/\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-named"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "named")
    (wt / ".venv").mkdir()
    (wt / ".venv" / "pyvenv.cfg").write_text("home=/x\n")
    (wt / ".superpowers").mkdir()
    for i in range(7):
        (wt / ".superpowers" / f"p{i}.md").write_text("only copy\n")
    hits = wys.evaluate("Bash", {"command": f"git worktree remove --force {wt}"}, shell="zsh", user="t",
                        rules=RULES, cwd=str(repo))
    detail = next(h for h in hits if h["id"] == "git/worktree-remove-ignored").get("detail", "")
    assert ".superpowers/p0.md" in detail and "2 more" in detail, detail
    assert ".venv" not in detail, detail  # caches are never named: they are not the reason


def test_symlinked_env_dirs_do_not_block(repo, tmp_path):
    """2026-12-10 mp-0100: `ln -s ../mp-096/node_modules node_modules` shows as '!! node_modules'
    (a FILE to git, no trailing slash) and blocked. Removal deletes the link, never its target."""
    (repo / ".gitignore").write_text(".venv\nnode_modules\n.superpowers/\n")  # slashless, like info/exclude
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-links"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "links")
    shared = tmp_path / "shared"
    for name in ("node_modules", ".venv"):
        (shared / name).mkdir(parents=True)
        (shared / name / "keep.txt").write_text("target\n")
        (wt / name).symlink_to(shared / name)
    assert "node_modules" in git_status_paths(wt, untracked_all=True)  # git really reports the link
    assert not fired(f"git worktree remove --force {wt}", repo, "git/worktree-remove-ignored")
    (wt / ".superpowers").mkdir()
    (wt / ".superpowers" / "ledger.md").write_text("only copy\n")
    hits = wys.evaluate("Bash", {"command": f"git worktree remove --force {wt}"}, shell="zsh", user="t",
                        rules=RULES, cwd=str(repo))
    detail = next(h for h in hits if h["id"] == "git/worktree-remove-ignored").get("detail", "")
    assert ".superpowers/ledger.md" in detail and "node_modules" not in detail, detail


def test_a_directory_of_macos_noise_does_not_block(repo):
    """git collapses 'sub/' when sub/ holds only a .DS_Store, so the filename is invisible to a
    suffix/substring filter. A block rule that fires here stops legitimate work — measured: this
    case DID deny before the fix."""
    (repo / ".gitignore").write_text(".DS_Store\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-noise"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "n1")
    (wt / "sub").mkdir()
    (wt / "sub" / ".DS_Store").write_bytes(b"finder\n")
    out = git_ignored_paths(wt)
    assert any(p.rstrip("/").endswith("sub") for p in out), out  # the collapse actually happened
    assert not fired(f"git worktree remove {wt} --force", repo, "git/worktree-remove-ignored")


def test_a_real_file_beside_the_noise_still_blocks(repo):
    """The complement: 'sub/' containing a .DS_Store AND a real file is not cache noise."""
    (repo / ".gitignore").write_text(".DS_Store\n.superpowers/\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-mixed"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "n2")
    (wt / "sub").mkdir()
    (wt / "sub" / ".DS_Store").write_bytes(b"finder\n")
    (wt / "sub" / "the-only-copy.md").write_text("a plan ledger\n")
    assert fired(f"git worktree remove {wt} --force", repo, "git/worktree-remove-ignored")


def test_an_untracked_dir_with_a_real_file_blocks(repo):
    """A real file inside an untracked dir must block, and the COLLAPSED form is the case to pin.

    Measured: `--untracked-files=all` names '?? sub/the-only-copy.md' — an ordinary file that
    blocks trivially. The fragile route is WITHOUT it, where git collapses to '?? sub/' and only
    the directory INSPECTION can tell junk from a ledger. This asserts the collapsed form is what
    git reports (so the test is exercising that route, not the easy one), then that the rule fires.
    """
    (repo / ".gitignore").write_text(".DS_Store\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-untracked"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "n3")
    (wt / "sub").mkdir()
    (wt / "sub" / ".DS_Store").write_bytes(b"finder\n")
    (wt / "sub" / "the-only-copy.md").write_text("a plan ledger\n")
    paths, collapsed = git_status_paths(wt), None
    for p in paths:
        if p.rstrip("/").endswith("sub"):
            collapsed = p
    assert collapsed == "sub/", (
        f"git must collapse the dir for this test to pin the dir-inspection route: {paths}")
    assert collapsed in [p for p in paths if p == "sub/"]
    assert fired(f"git worktree remove {wt} --force", repo, "git/worktree-remove-ignored")


def test_the_collapsed_dir_route_is_what_carries_it(repo, monkeypatch):
    """Dropping --untracked-files=all must still block, via the collapsed '?? sub/'.

    Measured: with -uall git names '?? sub/the-only-copy.md' and ANY file-shaped path blocks
    trivially. Only WITHOUT it does the collapsed '?? sub/' have to be judged by INSPECTING the
    directory — so this is the route a future refactor could silently break, and it is the one
    test that catches it: blinding the inspection still passes every other test here.
    """
    (repo / ".gitignore").write_text(".DS_Store\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-collapsed-only"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "n4")
    (wt / "sub").mkdir()
    (wt / "sub" / ".DS_Store").write_bytes(b"finder\n")
    (wt / "sub" / "the-only-copy.md").write_text("a plan ledger\n")

    real_git = wys.git

    def collapsed_git(args, cwd=None):
        """The module's own git wrapper, with --untracked-files=all dropped from the args."""
        return real_git([a for a in args if a != "--untracked-files=all"], cwd)

    monkeypatch.setattr(wys, "git", collapsed_git)
    assert fired(f"git worktree remove {wt} --force", repo, "git/worktree-remove-ignored")


def test_worktree_with_only_caches_passes(repo):
    (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt2"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "f2")
    (wt / "__pycache__").mkdir()
    (wt / "__pycache__" / "x.cpython-314.pyc").write_bytes(b"\0")
    assert not fired(f"git worktree remove {wt}", repo, "git/worktree-remove-ignored")


# --- this rule must BLOCK, not warn ----------------------------------------------------------
# Incident 2026-10-26: a session removed a worktree holding a plan's progress ledger
# (.superpowers/sdd/…, gitignored). The rule DID detect it — and the removal went ahead, because
# severity 'warn' yields additionalContext while 'block' yields permissionDecision=deny. A guard
# that fires and does not stop is indistinguishable from one that never fired. Five sibling rules
# already block, including the other git rule, so the block path is proven here.
@pytest.fixture
def ledger_worktree(repo):
    (repo / ".gitignore").write_text("*.log\n.superpowers/\n__pycache__/\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    wt = repo.parent / "wt-ledger"
    sh(repo, "worktree", "add", "-q", str(wt), "-b", "feature-ledger")
    (wt / ".superpowers").mkdir()
    (wt / ".superpowers" / "progress.md").write_text("the only copy\n")
    return wt


def test_worktree_remove_ignored_is_a_block_rule():
    r = next(r for r in RULES if r["id"] == "git/worktree-remove-ignored")
    assert r["severity"] == "block", (
        "severity 'warn' lets the destructive call proceed — the loss this rule exists to prevent")


def test_a_fired_hit_denies_rather_than_comments(ledger_worktree, tmp_path):
    """The emit path, asserted: a fired rule must produce permissionDecision=deny."""
    hits = wys.evaluate("Bash", {"command": f"git worktree remove {ledger_worktree} --force"},
                        shell="zsh", user="t", rules=RULES, cwd=str(tmp_path))
    assert any(h["id"] == "git/worktree-remove-ignored" for h in hits), "the rule did not fire"
    out = wys.hook_output(hits)["hookSpecificOutput"]
    assert out.get("permissionDecision") == "deny", (
        f"a fired rule that only adds context does not stop anything: {sorted(out)}")
    assert "permissionDecisionReason" in out
    assert "additionalContext" not in out, (
        "a denied call must not ALSO be narrated as context — one or the other, not both")


def test_the_compound_form_that_caused_the_loss_still_fires(ledger_worktree, tmp_path):
    # The real command was a compound: cd …; …; git worktree remove <path> --force 2>&1 | tail -2
    cmd = (f"cd {tmp_path}; L=/tmp/x; echo hi >> \"$L\"; "
           f"git worktree remove {ledger_worktree} --force 2>&1 | tail -2; "
           f"git worktree list | head -3")
    hits = wys.evaluate("Bash", {"command": cmd}, shell="zsh", user="t",
                        rules=RULES, cwd=str(tmp_path))
    assert any(h["id"] == "git/worktree-remove-ignored" for h in hits), (
        "the matcher must see the pattern anywhere in a compound command, not only at its start")


def test_mutation_git_checks_are_what_fires(repo, monkeypatch):
    (repo / "plugin.json").write_text(MARKED)
    sh(repo, "add", "plugin.json")
    monkeypatch.setitem(wys.CHECKS, "staged_conflict_markers", lambda *a, **k: False)
    assert not fired('git commit -m "merge"', repo, "git/staged-conflict-markers")


def test_worktree_add_from_dirty_checkout_warns_with_count(repo):
    (repo / "wip.txt").write_text("uncommitted\n")
    (repo / "ok.txt").write_text("changed\n")  # tracked file, modified, not staged
    hits = wys.evaluate("Bash", {"command": "git worktree add ../wt-a -b feature"}, shell="zsh",
                        user="t", rules=RULES, cwd=str(repo))
    h = next(h for h in hits if h["id"] == "git/worktree-add-dirty")
    assert "2 uncommitted paths stay behind" in wys.render([h])


def test_worktree_add_from_clean_checkout_passes(repo):
    assert not fired("git worktree add ../wt-b -b feature", repo, "git/worktree-add-dirty")


def test_worktree_add_follows_cd_and_dash_C(repo, tmp_path):
    (repo / "wip.txt").write_text("uncommitted\n")
    assert fired(f"cd {repo} && git worktree add ../wt-c -b feature", tmp_path, "git/worktree-add-dirty")
    assert fired(f"git -C {repo} worktree add ../wt-d -b feature", tmp_path, "git/worktree-add-dirty")


def test_worktree_add_ignores_cache_noise(repo):
    (repo / ".DS_Store").write_bytes(b"\0")
    assert not fired("git worktree add ../wt-e -b feature", repo, "git/worktree-add-dirty")


def test_stash_with_untracked_warns(repo):
    (repo / "new.txt").write_text("untracked\n")
    assert fired("git stash", repo, "git/stash-untracked")
    assert fired('git stash push -m "wip"', repo, "git/stash-untracked")


def test_stash_with_untracked_but_safe_flags_pass(repo):
    (repo / "new.txt").write_text("untracked\n")
    for cmd in ("git stash push -u", "git stash -u", "git stash push --include-untracked", "git stash -a"):
        assert not fired(cmd, repo, "git/stash-untracked"), cmd


def test_stash_readonly_subcommands_pass(repo):
    (repo / "new.txt").write_text("untracked\n")
    for cmd in ("git stash list", "git stash show", "git stash pop", "git stash drop", "git stash clear"):
        assert not fired(cmd, repo, "git/stash-untracked"), cmd


def test_stash_on_clean_tree_passes(repo):
    assert not fired("git stash", repo, "git/stash-untracked")


def test_stash_ignores_cache_noise(repo):
    (repo / ".DS_Store").write_bytes(b"\0")
    assert not fired("git stash", repo, "git/stash-untracked")


def test_mutation_new_git_checks_are_what_fire(repo, monkeypatch):
    (repo / "new.txt").write_text("untracked\n")
    monkeypatch.setitem(wys.CHECKS, "worktree_add_dirty", lambda *a, **k: False)
    assert not fired("git worktree add ../wt-x -b f", repo, "git/worktree-add-dirty")
    monkeypatch.setitem(wys.CHECKS, "stash_untracked", lambda *a, **k: False)
    assert not fired("git stash", repo, "git/stash-untracked")


def test_stash_follows_cd_and_dash_C(repo, tmp_path):
    (repo / "new.txt").write_text("untracked\n")
    assert fired(f"cd {repo} && git stash", tmp_path, "git/stash-untracked")
    assert fired(f"git -C {repo} stash", tmp_path, "git/stash-untracked")


def test_stash_store_passes(repo):
    (repo / "new.txt").write_text("untracked\n")
    assert not fired("git stash store HEAD@{0}", repo, "git/stash-untracked")


def test_worktree_add_after_stash_untracked_in_same_command_passes(repo):
    (repo / "new.txt").write_text("untracked\n")
    assert not fired("git stash -u && git worktree add ../wt -b f", repo, "git/worktree-add-dirty")


def test_worktree_add_stash_escape_stops_at_a_newline(repo):
    """A newline ends a command like ';' does: a plain `git stash` whose LATER line merely mentions
    -u must not count as `git stash -u` (the same scope bug 0.5.0 fixed in discards-uncommitted)."""
    (repo / "new.txt").write_text("untracked\n")
    assert fired("git stash\necho -u\ngit worktree add ../wt -b f", repo, "git/worktree-add-dirty")


def test_real_cache_dir_stays_silent_but_cache_like_name_warns(repo):
    (repo / "venv").mkdir()
    (repo / "venv" / "x.py").write_text("cache\n")
    assert not fired("git stash", repo, "git/stash-untracked")
    (repo / "myvenv").mkdir()
    (repo / "myvenv" / "plan.md").write_text("the only copy\n")
    assert fired("git stash", repo, "git/stash-untracked")


def test_worktree_add_count_is_singular_and_path_worded(repo):
    (repo / "wip.txt").write_text("uncommitted\n")
    hits = wys.evaluate("Bash", {"command": "git worktree add ../wt-s -b feature"}, shell="zsh",
                        user="t", rules=RULES, cwd=str(repo))
    h = next(h for h in hits if h["id"] == "git/worktree-add-dirty")
    assert "1 uncommitted path stays behind" in wys.render([h])


def test_subshell_cd_does_not_move_the_repo(repo):
    (repo / "wip.txt").write_text("uncommitted\n")
    assert fired("x=$(cd /tmp && pwd); git worktree add ../wt-p -b f", repo, "git/worktree-add-dirty")


# --- git/branch-dedelete-unrecoverable: the commits that would vanish --------------------------
# Measured 2026-10-27 while porting run-to-completion's ship cleanup: a branch deletion is only
# protected by git's own refusals, and those stop applying in two places that matter. `git branch -d`
# refuses an unmerged branch — but `-D` overrides it. `git push --delete` refuses the branch the
# remote's HEAD points at — and stops refusing the moment origin/HEAD points elsewhere, which is the
# shape of a repo that renamed its default after cloning (echoprism ships `master`). Neither case is
# reachable by the existing worktree rules, which look at FILES, not at commit reachability.
RULE = "git/branch-delete-unrecoverable"


@pytest.fixture
def origin_repo(tmp_path):
    """A repo with a local bare 'origin', plus a TOPIC branch whose commit exists nowhere else."""
    bare = tmp_path / "origin.git"
    sh(tmp_path, "init", "-q", "--bare", str(bare))
    r = tmp_path / "repo"
    r.mkdir()
    sh(r, "init", "-q", "-b", "main")
    (r / "ok.txt").write_text("fine\n")
    sh(r, "add", "ok.txt")
    sh(r, "commit", "-q", "-m", "init")
    sh(r, "remote", "add", "origin", str(bare))
    sh(r, "push", "-q", "-u", "origin", "main")
    sh(r, "checkout", "-q", "-b", "topic")
    (r / "unique.txt").write_text("the only copy\n")
    sh(r, "add", "unique.txt")
    sh(r, "commit", "-q", "-m", "unique")
    sh(r, "checkout", "-q", "main")
    return r


def test_branch_D_of_unmerged_blocks(origin_repo):
    """The primary case: `-D` overrides git's own merged-branch refusal, and nothing else holds it."""
    assert fired("git branch -D topic", origin_repo, RULE)
    assert fired("git branch -d topic", origin_repo, RULE)


def test_branch_delete_of_merged_passes(origin_repo):
    # A branch whose tip IS the default branch's tip: an ancestor, so every commit survives.
    sh(origin_repo, "branch", "merged-tip")
    assert not fired("git branch -D merged-tip", origin_repo, RULE)


def test_branch_D_of_the_local_default_branch_blocks(origin_repo):
    """The default branch is protected by NAME, not by reachability: every other branch holds it,
    so the reachability test alone would wave it through."""
    assert fired("git branch -D main", origin_repo, RULE)


def test_branch_v_is_not_a_deletion(origin_repo):
    """`git branch -v topic` SHOWS a branch; only the flag distinguishes it from `-D topic`. Without
    the flag filter the flag group is just "some flags" and a read-only command fires."""
    assert fired("git branch -D topic", origin_repo, RULE)          # the control: -D does fire
    assert not fired("git branch -v topic", origin_repo, RULE)
    assert not fired("git branch --show-current", origin_repo, RULE)


def test_branch_delete_passes_when_another_ref_holds_it(origin_repo):
    """The commits are not gone — another local branch still points at them."""
    sh(origin_repo, "branch", "also-topic", "topic")
    assert not fired("git branch -D topic", origin_repo, RULE)


def test_push_delete_default_branch_blocks_when_head_points_elsewhere(origin_repo, tmp_path):
    """The case git does NOT protect: origin/HEAD points at an unmerged decoy, so git's refusal to
    delete 'the current branch' applies to the decoy, not to `main`."""
    bare = origin_repo.parent / "origin.git"
    sh(origin_repo, "checkout", "-q", "-b", "decoy")
    (origin_repo / "decoy.txt").write_text("unreleasable\n")
    sh(origin_repo, "add", "decoy.txt")
    sh(origin_repo, "commit", "-q", "-m", "decoy")
    sh(origin_repo, "push", "-q", "origin", "decoy")
    sh(origin_repo, "checkout", "-q", "main")
    sh(bare, "symbolic-ref", "HEAD", "refs/heads/decoy")
    assert fired("git push origin --delete main", origin_repo, RULE)


def test_push_delete_merged_topic_passes(origin_repo):
    # topic is merged into the remote's default branch, so origin/topic's commits all survive there.
    # It must be PUSHED first: without a remote branch to delete, `ls-remote` finds nothing and this
    # test passes for the wrong reason — the remote-deletion path never runs at all.
    sh(origin_repo, "push", "-q", "origin", "topic")
    sh(origin_repo, "merge", "-q", "topic")
    sh(origin_repo, "push", "-q", "origin", "main")
    assert not fired("git push origin --delete topic", origin_repo, RULE)


def test_push_delete_of_the_remote_head_branch_passes(origin_repo):
    """git refuses the branch the remote's HEAD points at, so nothing would be lost: no verdict.

    This is the belt-and-braces the check deliberately leaves out — a warning over a git refusal is
    noise, not protection. The local sweep has the same shape (`git branch -d` refuses a checked-out
    branch), which is why neither case deserves a rule."""
    bare = origin_repo.parent / "origin.git"
    sh(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    assert not fired("git push origin --delete main", origin_repo, RULE)


def test_the_rule_is_a_block_rule():
    r = next(r for r in RULES if r["id"] == RULE)
    assert r["severity"] == "block", (
        "severity 'warn' lets the destructive call proceed — the loss this rule exists to prevent")


def test_a_fired_branch_delete_hit_denies_rather_than_comments(origin_repo, tmp_path):
    """The emit path, asserted — the same shape the sibling worktree rule learned to pin.

    Named distinctly from the worktree rule's test of the same claim on purpose: two functions
    sharing a name means the second definition silently replaces the first, and the sibling's
    deny-path coverage would vanish without a single test failing.
    """
    hits = wys.evaluate("Bash", {"command": "git branch -D topic"}, shell="zsh", user="t",
                        rules=RULES, cwd=str(origin_repo))
    assert any(h["id"] == RULE for h in hits), "the rule did not fire"
    out = wys.hook_output(hits)["hookSpecificOutput"]
    assert out.get("permissionDecision") == "deny", (
        f"a fired rule that only adds context does not stop anything: {sorted(out)}")
    assert "permissionDecisionReason" in out


# --- 0.6.0: the shapes agents actually type (measured 2026-10-28/29 on v0.5.0: all CLEAN) ---------

def _remote_only(repo, remote="origin"):
    """Push topic to `remote`, then delete the LOCAL topic: its commit now lives only there."""
    sh(repo, "push", "-q", remote, "topic")
    sh(repo, "branch", "-D", "topic")
    sh(repo, "fetch", "-q", remote)


def test_branch_delete_judges_quoted_names(origin_repo):
    assert fired('git branch -D "topic"', origin_repo, RULE)
    assert fired("git branch -D 'topic'", origin_repo, RULE)


def test_branch_delete_judges_every_name_not_only_the_first(origin_repo):
    sh(origin_repo, "branch", "merged-tip")
    assert fired("git branch -D merged-tip topic", origin_repo, RULE)


def test_branch_delete_sees_through_dash_c_options(origin_repo):
    assert fired("git -c core.quotepath=off branch -D topic", origin_repo, RULE)
    assert fired("git -C . -c a.b=c branch -D topic", origin_repo, RULE)


def test_branch_delete_slash_name_is_judged(origin_repo):
    sh(origin_repo, "branch", "feat/x", "topic")
    sh(origin_repo, "branch", "-D", "topic")
    assert fired("git branch -D feat/x", origin_repo, RULE)


def test_branch_delete_honours_both_git_guard_overrides(origin_repo):
    assert not fired("WYS_ALLOW_BRANCH_DELETE=1 git branch -D topic", origin_repo, RULE)
    assert not fired("git -c hook.wys-branch-guard.enabled=false branch -D topic", origin_repo, RULE)


def test_push_delete_of_a_remote_only_branch_blocks_both_forms(origin_repo):
    """Was dead code: the holder exclusion named 'origin/topic' while `git branch -a` prints
    'remotes/origin/topic', so the branch being deleted always held itself."""
    _remote_only(origin_repo)
    assert fired("git push origin --delete topic", origin_repo, RULE)
    assert fired("git push origin :topic", origin_repo, RULE)


def test_push_delete_queries_the_remote_the_command_names(origin_repo, tmp_path):
    up = tmp_path / "upstream.git"
    sh(tmp_path, "init", "-q", "--bare", str(up))
    sh(origin_repo, "remote", "add", "upstream", str(up))
    _remote_only(origin_repo, "upstream")
    assert fired("git push upstream --delete topic", origin_repo, RULE)


def test_push_delete_honours_both_git_guard_overrides(origin_repo):
    _remote_only(origin_repo)
    assert not fired("WYS_ALLOW_BRANCH_DELETE=1 git push origin --delete topic", origin_repo, RULE)
    assert not fired("git -c hook.wys-push-guard.enabled=false push origin --delete topic", origin_repo, RULE)


def test_push_delete_asks_the_remote_once(origin_repo, monkeypatch):
    """One ls-remote per (remote, branch): two sequential 3 s calls per refspec could outlast the
    10 s hook timeout, and a killed hook lets the command run unevaluated (review D8)."""
    _remote_only(origin_repo)
    calls, real = [], wys.git
    monkeypatch.setattr(wys, "git", lambda args, cwd, **kw: (calls.append(args) if args[0] == "ls-remote" else None) or real(args, cwd, **kw))
    assert fired("git push origin --delete topic", origin_repo, RULE)
    assert len(calls) == 1, calls


def test_unrecoverable_predicate(origin_repo):
    tip = subprocess.run(["git", "rev-parse", "topic"], cwd=origin_repo, capture_output=True, text=True).stdout.strip()
    assert wys.unrecoverable(str(origin_repo), tip, {"refs/heads/topic"})
    assert not wys.unrecoverable(str(origin_repo), tip, {"refs/heads/topic"}, extra_holders={tip})
    assert not wys.unrecoverable(str(origin_repo), tip, set())      # topic itself still holds it


def check(cmd, cwd):
    """The check called DIRECTLY, not through evaluate().

    evaluate() wraps every check in `try/except Exception: fired = False`, so at that seam 'the rule
    did not fire' and 'the rule RAISED' are the same observation. A totality test that goes through
    evaluate() therefore cannot see a crash — which is exactly how a missing-cwd TypeError in both
    remote helpers sat behind a green suite, with the test written to catch precisely that.
    """
    return wys.CHECKS["branch_delete_unrecoverable"]([], bare_view=cmd, user="t", cwd=str(cwd))


def test_the_check_is_total_and_never_raises(origin_repo, tmp_path):
    """The hook fails OPEN on an exception, so a None-path or unreadable repo inside this check is a
    silent ALLOW. Every input it cannot judge must return False, not raise.

    The remote-path commands are listed explicitly because they are the ones that reach
    `_remote_head`/`_remote_sha`. Asserted through `check()`, not `fired()`, for the reason in its
    docstring — an exception must FAIL here, not be laundered into 'did not fire'."""
    not_a_repo = tmp_path / "nowhere"
    not_a_repo.mkdir()
    for cmd in ("git branch -D", "git branch -D nonexistent-branch", "git push origin --delete",
                "git push origin --delete nonexistent-branch", "git push origin :", "git push -d",
                "echo hello", "git status"):
        for cwd in (origin_repo, not_a_repo):
            assert check(cmd, cwd) is False, f"{cmd!r} in {cwd.name} raised or fired"


# --- git/discards-uncommitted: a git command that silently discards uncommitted work -----------
# Measured 2026-10-28 (echoprism Task 10): `git checkout -- src-tauri/src/db/queries.rs 2>/dev/null`,
# meant to revert a test mutation, also discarded the uncommitted backfill in the same file and
# exited 0. The pathspec form of checkout/restore restores from the index or a revision and never
# refuses — unlike a branch switch, which either carries the changes or errors out. `reset --hard`
# and `clean -f` destroy the same class of work; one rule, because the same-command escape
# (`git stash -u`) and the state read are shared.
DISCARD_RULE = "git/discards-uncommitted"


def test_checkout_dash_dash_on_dirty_path_blocks(repo):
    (repo / "ok.txt").write_text("changed\n")     # unstaged: the worktree copy differs from the index
    assert fired("git checkout -- ok.txt", repo, DISCARD_RULE)


def test_the_incident_compound_form_fires(repo, tmp_path):
    """The real command ran mid-compound with its own stderr hidden; both shapes must survive."""
    (repo / "ok.txt").write_text("changed\n")
    cmd = f"cd {repo} && git checkout -- ok.txt 2>/dev/null; git status --porcelain -- ok.txt"
    assert fired(cmd, tmp_path, DISCARD_RULE)


def test_checkout_rev_form_blocks_staged_only(repo):
    """checkout <rev> -- <path> rewrites the worktree from the rev: a STAGED-only edit (the worktree
    matches the index) is destroyed too, so it must fire where the index form does not."""
    (repo / "ok.txt").write_text("changed\n")
    sh(repo, "add", "ok.txt")                     # X=M, Y=' '
    assert fired("git checkout HEAD -- ok.txt", repo, DISCARD_RULE)


def test_staged_only_index_restore_passes(repo):
    """`git checkout -- <path>` restores the worktree FROM the index: a staged-only edit already
    matches the index, so nothing is lost. Firing here would block a no-op."""
    (repo / "ok.txt").write_text("changed\n")
    sh(repo, "add", "ok.txt")
    assert not fired("git checkout -- ok.txt", repo, DISCARD_RULE)
    assert not fired("git restore --staged ok.txt", repo, DISCARD_RULE)


def test_index_only_restore_never_fires(repo):
    """`git restore --staged` rewrites only the index: the worktree copy keeps every edit, so the
    work survives as an unstaged change. An index-only write is recoverable — no verdict."""
    (repo / "ok.txt").write_text("changed\n")     # unstaged only
    assert not fired("git restore --staged ok.txt", repo, DISCARD_RULE)


def test_restore_forms_block_unstaged_dirt(repo):
    (repo / "ok.txt").write_text("changed\n")
    assert fired("git restore ok.txt", repo, DISCARD_RULE)
    assert fired("git restore --source=HEAD ok.txt", repo, DISCARD_RULE)
    assert fired("git restore -s HEAD ok.txt", repo, DISCARD_RULE)   # the separated source value is a rev, not a path
    assert not fired("git restore other.txt", repo, DISCARD_RULE)    # a clean path loses nothing


def test_forced_switch_blocks_dirty_tree(repo):
    (repo / "ok.txt").write_text("changed\n")
    assert fired("git checkout -f main", repo, DISCARD_RULE)
    assert fired("git switch --discard-changes main", repo, DISCARD_RULE)
    assert not fired("git checkout main", repo, DISCARD_RULE)        # no force: git carries or refuses
    assert not fired("git checkout -b feature", repo, DISCARD_RULE)  # a new branch carries the work


def test_reset_hard_blocks_tracked_dirt(repo):
    assert not fired("git reset --hard", repo, DISCARD_RULE)          # clean
    (repo / "new.txt").write_text("untracked\n")
    assert not fired("git reset --hard", repo, DISCARD_RULE)          # untracked files survive a hard reset
    (repo / "ok.txt").write_text("changed\n")
    assert fired("git reset --hard", repo, DISCARD_RULE)              # unstaged
    sh(repo, "add", "ok.txt")
    assert fired("git reset --hard", repo, DISCARD_RULE)              # staged-only is destroyed too


def test_clean_force_blocks_untracked(repo):
    assert not fired("git clean", repo, DISCARD_RULE)                 # git refuses without a force flag
    assert not fired("git clean -n", repo, DISCARD_RULE)              # dry run deletes nothing
    (repo / "new.txt").write_text("untracked\n")
    assert fired("git clean -f", repo, DISCARD_RULE)
    assert fired("git clean -fd", repo, DISCARD_RULE)


def test_clean_x_counts_ignored_files(repo):
    """`-x` extends clean to IGNORED files, and the docs claim it — so the positive direction needs
    its own pin; the cache-noise test only exercises the negative one."""
    (repo / ".gitignore").write_text("*.log\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore logs")
    (repo / "ignored.log").write_text("the only copy\n")
    assert not fired("git clean -fd", repo, DISCARD_RULE)    # -d alone leaves ignored files alone
    assert fired("git clean -fdx", repo, DISCARD_RULE)       # -x deletes them for good


def test_newline_separated_lines_do_not_pollute_the_pathspecs(repo):
    """A newline separates commands like `;` does. Unless the arg capture stops at it, the NEXT
    line's words become pathspecs of the first command — and a dirty filename merely MENTIONED on a
    later line turns a clean restore into a false block (found in cross-family review)."""
    (repo / "keep.txt").write_text("clean\n")
    sh(repo, "add", "keep.txt")
    sh(repo, "commit", "-q", "-m", "keep")
    (repo / "ok.txt").write_text("changed\n")                # dirty, but only mentioned on line 2
    assert not fired("git checkout -- keep.txt\necho ok.txt", repo, DISCARD_RULE)
    assert fired("git checkout -- ok.txt\necho done", repo, DISCARD_RULE)   # the control: still fires


def test_stash_u_escape_in_same_command_passes(repo):
    (repo / "new.txt").write_text("untracked\n")
    (repo / "ok.txt").write_text("changed\n")
    assert not fired("git stash -u && git checkout -- ok.txt", repo, DISCARD_RULE)


def test_discards_stash_escape_stops_at_a_newline(repo):
    (repo / "ok.txt").write_text("changed\n")
    assert fired("git stash\necho -u\ngit checkout -- ok.txt", repo, DISCARD_RULE)


def test_untracked_only_path_restore_passes(repo):
    """`git checkout -- <untracked>` is a pathspec git ERRORS on, not a loss: '??' rows are no verdict.
    The rev form needs its own pin — without it, dropping the '??' guard stays green because the
    from-the-index branch already excludes '?' via the column test, and the guard is load-bearing
    only when the worktree is rewritten from a rev (found by the mutation matrix)."""
    (repo / "wip.txt").write_text("untracked\n")
    assert not fired("git checkout -- wip.txt", repo, DISCARD_RULE)
    assert not fired("git checkout HEAD -- wip.txt", repo, DISCARD_RULE)


def test_unresolvable_paths_give_no_verdict(repo):
    (repo / "ok.txt").write_text("changed\n")
    assert not fired('git checkout -- "$f"', repo, DISCARD_RULE)
    assert not fired("git checkout -- $f", repo, DISCARD_RULE)
    # the conservative whole-match rule: one unresolvable pathspec silences even the resolvable
    # one beside it — judging only ok.txt would fire here, which is the mutation that must go red
    assert not fired('git checkout -- "$f" ok.txt', repo, DISCARD_RULE)


def test_discard_follows_cd_and_dash_C(repo, tmp_path):
    (repo / "ok.txt").write_text("changed\n")
    assert fired(f"cd {repo} && git checkout -- ok.txt", tmp_path, DISCARD_RULE)
    assert fired(f"git -C {repo} checkout -- ok.txt", tmp_path, DISCARD_RULE)


def test_cache_only_dirt_stays_silent(repo):
    (repo / ".DS_Store").write_bytes(b"\0")
    for cmd in ("git checkout -- .", "git checkout -f main", "git restore .",
                "git reset --hard", "git clean -fdx"):
        assert not fired(cmd, repo, DISCARD_RULE), cmd


def test_a_fired_discard_hit_denies_rather_than_comments(repo):
    """The emit path, asserted — named distinctly from the two sibling tests of the same claim
    (two functions sharing a name silently replace each other; see the branch-delete lesson)."""
    (repo / "ok.txt").write_text("changed\n")
    hits = wys.evaluate("Bash", {"command": "git checkout -- ok.txt"}, shell="zsh", user="t",
                        rules=RULES, cwd=str(repo))
    assert any(h["id"] == DISCARD_RULE for h in hits), "the rule did not fire"
    out = wys.hook_output(hits)["hookSpecificOutput"]
    assert out.get("permissionDecision") == "deny", (
        f"a fired rule that only adds context does not stop anything: {sorted(out)}")
    assert "permissionDecisionReason" in out


def check_discard(cmd, cwd):
    """The check called DIRECTLY, for the reason check() documents above: evaluate() wraps every
    check in try/except, so at that seam 'did not fire' and 'raised' are one observation."""
    return wys.CHECKS["discards_uncommitted"]([], bare_view=cmd, user="t", cwd=str(cwd))


def test_the_discard_check_is_total_and_never_raises(repo, tmp_path):
    """The hook fails OPEN on an exception, so a crash inside this check is a silent ALLOW. The
    clean repo pins 'no verdict on clean state'; the non-repo pins 'no verdict on unreadable state'."""
    not_a_repo = tmp_path / "nowhere"
    not_a_repo.mkdir()
    for cmd in ("git checkout --", "git checkout -- nonexistent-file", "git restore",
                "git reset --hard", "git clean -fd", "git switch --discard-changes",
                "git checkout -- $UNSET", "echo hello", "git status"):
        for cwd in (repo, not_a_repo):
            assert check_discard(cmd, cwd) is False, f"{cmd!r} in {cwd.name} raised or fired"


def test_mutation_discards_check_is_what_fires(repo, monkeypatch):
    (repo / "ok.txt").write_text("changed\n")
    monkeypatch.setitem(wys.CHECKS, "discards_uncommitted", lambda *a, **k: False)
    assert not fired("git checkout -- ok.txt", repo, DISCARD_RULE)


# --- 0.8.0: the five test pins deferred from the 0.6.0 final review (waypoint
# --- watch-your-step-5-deferred) — behaviour was already correct, the pins were missing ---

def test_branch_delete_of_unresolvable_names_gives_no_verdict(origin_repo):
    """A $VAR or backtick name is not a concrete branch: _resolvable covers both, so the
    rule must NOT fire on them (a guess here would false-deny a real deletion)."""
    assert not fired('git branch -D "$VAR"', origin_repo, RULE)
    assert not fired("git branch -D `echo topic`", origin_repo, RULE)


def test_branch_delete_honours_trailing_wys_allow_comment(origin_repo):
    """The override marker works in a trailing comment on the branch-delete command itself."""
    assert not fired("git branch -D topic  # wys:allow git/branch-delete-unrecoverable",
                     origin_repo, RULE)


def test_ls_remote_timeout_fails_open(origin_repo, monkeypatch):
    """git() raising TimeoutExpired must read as NO verdict, never as a fired rule — the
    hook's try/except fails open, so pin that seam directly. The ls-remote path is the
    push-delete branch, so the probe must use `git push --delete`, not a local -D."""
    import subprocess as sp
    real = wys.git

    def timeout_on_ls_remote(args, cwd, **kw):
        if args and args[0] == "ls-remote":
            raise sp.TimeoutExpired(cmd="git", timeout=3)
        return real(args, cwd, **kw)

    monkeypatch.setattr(wys, "git", timeout_on_ls_remote)
    sh(origin_repo, "push", "-q", "origin", "topic")
    assert not fired("git push origin --delete topic", origin_repo, RULE)


# ---- git/pathspec-case: a path whose directory case differs from the index spelling -----------
# (core.ignorecase=true): git treats the two spellings as different paths, so add stages a second
# spelling and the read-only probes (status/log/ls-files/check-ignore) report a false ABSENCE for
# a tracked file (obs 0071, recurred 2026-11-11 in the silent variant).
RULE_PC = "git/pathspec-case"


@pytest.fixture
def tracked_playbook(repo):
    p = repo / "_playbooks"
    p.mkdir()
    (p / "x.md").write_text("playbook\n")
    sh(repo, "add", "_playbooks/x.md")
    sh(repo, "commit", "-q", "-m", "playbook")
    return repo


def test_pathspec_case_flags_wrong_case(tracked_playbook):
    assert fired("git add _PLAYBOOKS/x.md", tracked_playbook, RULE_PC)


def test_pathspec_case_flags_readonly_probes(tracked_playbook):
    for probe in ("git status _PLAYBOOKS/x.md", "git log -- _PLAYBOOKS/x.md",
                  "git ls-files _PLAYBOOKS/x.md", "git check-ignore -v _PLAYBOOKS/x.md"):
        assert fired(probe, tracked_playbook, RULE_PC), probe


def test_pathspec_case_pass_correct_case(tracked_playbook):
    assert not fired("git add _playbooks/x.md", tracked_playbook, RULE_PC)
    assert not fired("git status _playbooks/x.md", tracked_playbook, RULE_PC)


def test_pathspec_case_pass_genuinely_new_path(tracked_playbook):
    # an untracked path with no case-twin anywhere in the index is nobody's typo
    assert not fired("git add brand-new-dir/x.txt", tracked_playbook, RULE_PC)


def test_pathspec_case_silent_on_sensitive_fs(tracked_playbook):
    # Review Focus 4: on a case-SENSITIVE volume core.ignorecase is false — the rule must stay
    # silent (there the two spellings really are different files)
    sh(tracked_playbook, "config", "core.ignorecase", "false")
    assert not fired("git add _PLAYBOOKS/x.md", tracked_playbook, RULE_PC)


# ---- git/switch-in-primary: a branch cut in the repo's PRIMARY checkout -----------------------
# (obs 0073: five canonical checkouts branch-switched for one-file edits while other tooling
# resolves through them). WARNING, not block: a fresh clone with no consumers is legitimate.
RULE_SP = "git/switch-in-primary"


def test_switch_in_primary_flags(tracked_playbook):
    assert fired("git switch -c feature", tracked_playbook, RULE_SP)
    assert fired("git checkout -b feature", tracked_playbook, RULE_SP)


def test_switch_in_primary_pass_in_linked_worktree(tracked_playbook, tmp_path):
    sh(tracked_playbook, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "other")
    assert not fired("git switch -c feature", tmp_path / "wt", RULE_SP)


def test_switch_in_primary_pass_no_create(tracked_playbook):
    # switching to an existing branch is a read of that branch, not a new one
    assert not fired("git switch main", tracked_playbook, RULE_SP)


def test_switch_in_primary_judges_the_C_target(tracked_playbook, tmp_path):
    # Review Focus 5: run from inside the PRIMARY checkout's cwd but pointing -C at a linked
    # worktree — the verdict must follow the -C TARGET, not the cwd (and the reverse)
    sh(tracked_playbook, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "other")
    assert not fired(f"git -C {tmp_path}/wt switch -c x", tracked_playbook, RULE_SP)
    assert fired(f"git -C {tracked_playbook} switch -c y", tmp_path / "wt", RULE_SP)


# ---- git/force-push-published: a force-shaped push over a branch the remote already has -------

RULE_FP = "git/force-push-published"


def _amend_topic(r):
    """Push topic, then rewrite its tip with --amend — the shape every force-push takes."""
    sh(r, "push", "-q", "origin", "topic")
    sh(r, "checkout", "-q", "topic")
    sh(r, "commit", "-q", "--amend", "-m", "rewritten")
    sh(r, "checkout", "-q", "main")


def test_force_push_of_a_published_branch_blocks(origin_repo):
    _amend_topic(origin_repo)
    assert fired("git push --force origin topic", origin_repo, RULE_FP)


def test_force_with_lease_and_plus_refspec_block(origin_repo):
    _amend_topic(origin_repo)
    assert fired("git push --force-with-lease origin topic", origin_repo, RULE_FP)
    assert fired("git push origin +topic", origin_repo, RULE_FP)
    assert fired("git push --force origin HEAD:refs/heads/topic", origin_repo, RULE_FP)


def test_force_push_of_a_branch_absent_on_the_remote_passes(origin_repo):
    # Review Focus 1: a brand-new remote branch has nothing to overwrite, even with --force
    sh(origin_repo, "checkout", "-q", "-b", "newb")
    (origin_repo / "newb.txt").write_text("n\n")
    sh(origin_repo, "add", "newb.txt")
    sh(origin_repo, "commit", "-q", "-m", "newb")
    assert not fired("git push --force origin newb", origin_repo, RULE_FP)


def test_force_push_that_is_actually_fast_forward_passes(origin_repo):
    # Review Focus 2: the remote tip is an ancestor of the local tip — a no-op force
    sh(origin_repo, "push", "-q", "origin", "topic")
    sh(origin_repo, "checkout", "-q", "topic")
    (origin_repo / "unique.txt").write_text("more\n")
    sh(origin_repo, "commit", "-q", "-am", "more")
    sh(origin_repo, "checkout", "-q", "main")
    assert not fired("git push --force origin topic", origin_repo, RULE_FP)


def test_plain_fast_forward_refspec_push_passes(origin_repo):
    # Review Focus 4: the ship loop's own unforced `git push origin <br>:refs/heads/main <tag>`
    sh(origin_repo, "checkout", "-q", "main")
    (origin_repo / "ok.txt").write_text("m2\n")
    sh(origin_repo, "commit", "-q", "-am", "m2")
    assert not fired("git push origin main:refs/heads/main v9.9.9", origin_repo, RULE_FP)


def test_force_push_honours_both_overrides(origin_repo):
    _amend_topic(origin_repo)
    assert not fired("WYS_ALLOW_FORCE_PUSH=1 git push --force origin topic", origin_repo, RULE_FP)
    assert not fired("git -c hook.wys-push-guard.enabled=false push --force origin topic", origin_repo, RULE_FP)
    assert not fired("git push --force origin topic  # wys:allow git/force-push-published", origin_repo, RULE_FP)


def test_force_push_follows_cd_and_dash_C(origin_repo, tmp_path):
    _amend_topic(origin_repo)
    assert fired(f"cd {origin_repo} && git push --force origin topic", tmp_path, RULE_FP)
    assert fired(f"git -C {origin_repo} push --force origin topic", tmp_path, RULE_FP)


def test_force_push_with_unresolvable_refspec_passes(origin_repo):
    _amend_topic(origin_repo)
    assert not fired("git push --force origin $BR", origin_repo, RULE_FP)


def test_force_push_is_not_suppressed_by_the_branch_delete_override(origin_repo):
    # review finding 2026-11-26: the delete override must not silence the force-push rule
    _amend_topic(origin_repo)
    assert fired("WYS_ALLOW_BRANCH_DELETE=1 git push --force origin topic", origin_repo, RULE_FP)


def test_force_push_combined_short_flag_blocks(origin_repo):
    _amend_topic(origin_repo)
    assert fired("git push -qf origin topic", origin_repo, RULE_FP)


def test_force_push_checks_every_refspec(origin_repo):
    _amend_topic(origin_repo)
    sh(origin_repo, "checkout", "-q", "-b", "fresh")
    sh(origin_repo, "checkout", "-q", "main")
    assert fired("git push --force origin fresh topic", origin_repo, RULE_FP)


def test_force_push_without_a_remote_uses_the_upstream(origin_repo):
    _amend_topic(origin_repo)
    assert fired("git push --force topic", origin_repo, RULE_FP)


def test_force_delete_flag_is_not_judged_as_a_force_update(origin_repo):
    # the delete rule owns --delete/-d pushes, even with --force present
    _amend_topic(origin_repo)
    assert not fired("git push --force origin --delete topic", origin_repo, RULE_FP)


# ---- git/worktree-add-env-dirs (0.15.1, obs 0203): a new worktree has none of the source's
# GITIGNORED env dirs (.venv/, node_modules/), so its first test run fails or falls back to the
# system interpreter, a red suite that reads like a code regression (2026-12-03, 2026-12-08).
def _env_repo(repo, *dirs, ignore=True):
    if ignore:
        (repo / ".gitignore").write_text("".join(f"{d}/\n" for d in dirs))
        sh(repo, "add", ".gitignore")
        sh(repo, "commit", "-q", "-m", "ignore env dirs")
    for d in dirs:
        (repo / d).mkdir()
        (repo / d / "marker").write_text("x\n")
    return repo


def test_worktree_add_names_the_ignored_env_dirs_the_new_tree_lacks(repo):
    _env_repo(repo, ".venv", "node_modules")
    hits = wys.evaluate("Bash", {"command": "git worktree add ../wt-env -b feature"}, shell="zsh",
                        user="t", rules=RULES, cwd=str(repo))
    h = next(h for h in hits if h["id"] == "git/worktree-add-env-dirs")
    text = wys.render([h])
    assert ".venv" in text and "node_modules" in text, text


def test_worktree_add_without_env_dirs_is_silent(repo):
    assert not fired("git worktree add ../wt-env2 -b feature", repo, "git/worktree-add-env-dirs")


def test_an_env_dir_that_is_not_ignored_is_left_to_the_dirty_rule(repo):
    _env_repo(repo, ".venv", ignore=False)   # untracked, not ignored: worktree-add-dirty reports it
    assert not fired("git worktree add ../wt-env3 -b feature", repo, "git/worktree-add-env-dirs")


def test_worktree_add_env_dirs_follows_dash_C(repo, tmp_path):
    _env_repo(repo, "node_modules")
    assert fired(f"git -C {repo} worktree add ../wt-env4 -b feature", tmp_path, "git/worktree-add-env-dirs")


def test_mutation_the_env_dir_check_is_what_fires(repo, monkeypatch):
    _env_repo(repo, ".venv")
    monkeypatch.setitem(wys.CHECKS, "worktree_add_env_dirs", lambda *a, **k: False)
    assert not fired("git worktree add ../wt-env5 -b feature", repo, "git/worktree-add-env-dirs")


# ---- git/inflight-op-destroy: aborting / removing an in-progress operation that is not fresh --------------
# Incident 2026-12-21: a free session aborted ANOTHER session's mid-rebase in a shared worktree and removed
# that worktree + branch. A hook cannot know who started an operation; it CAN see how long ago it last moved.
INFLIGHT = "git/inflight-op-destroy"


def run_git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          capture_output=True, text=True)


def _diverge(r):
    """Two branches off the current commit that edit ok.txt differently; leaves `work` checked out.
    Uses no `main` checkout, so it also works inside a linked worktree (main is checked out elsewhere)."""
    base = run_git(r, "rev-parse", "HEAD").stdout.strip()
    run_git(r, "checkout", "-q", "-b", "side-" + base[:6])
    (r / "ok.txt").write_text("side\n")
    run_git(r, "commit", "-qam", "side")
    side = "side-" + base[:6]
    run_git(r, "checkout", "-q", "-b", "work-" + base[:6], base)
    (r / "ok.txt").write_text("work\n")
    run_git(r, "commit", "-qam", "work")
    return side


def _age(marker, age_s):
    t = time.time() - age_s
    os.utime(marker, (t, t))


def mid_rebase(r, age_s):
    """Leave `r` in the middle of a conflicted rebase whose state last moved age_s seconds ago."""
    side = _diverge(r)
    assert run_git(r, "rebase", side).returncode != 0
    marker = pathlib.Path(run_git(r, "rev-parse", "--absolute-git-dir").stdout.strip()) / "rebase-merge"
    assert marker.is_dir()
    _age(marker, age_s)
    return marker


def mid_merge(r, age_s):
    side = _diverge(r)
    assert run_git(r, "merge", side).returncode != 0
    marker = pathlib.Path(run_git(r, "rev-parse", "--absolute-git-dir").stdout.strip()) / "MERGE_HEAD"
    assert marker.is_file()
    _age(marker, age_s)


HOURS = 3600


def test_aborting_a_stale_rebase_is_blocked(repo):
    mid_rebase(repo, 12 * HOURS)
    assert fired("git rebase --abort", repo, INFLIGHT)
    assert fired("git rebase --quit", repo, INFLIGHT)


def test_aborting_a_fresh_rebase_is_my_own_work_and_passes(repo):
    mid_rebase(repo, 60)
    assert not fired("git rebase --abort", repo, INFLIGHT)


def test_dash_C_and_cd_find_the_stale_rebase(repo, tmp_path):
    mid_rebase(repo, 5 * HOURS)
    assert fired(f"git -C {repo} rebase --abort", tmp_path, INFLIGHT)
    assert fired(f"cd {repo} && git rebase --abort", tmp_path, INFLIGHT)


def test_stale_merge_cherry_pick_and_friends_are_covered(repo):
    mid_merge(repo, 3 * HOURS)
    assert fired("git merge --abort", repo, INFLIGHT)
    assert not fired("git cherry-pick --abort", repo, INFLIGHT)   # no cherry-pick in flight there: git itself errors


def test_removing_a_worktree_that_holds_a_stale_rebase_is_blocked(repo, tmp_path):
    wt = tmp_path / "wt-foreign"
    assert run_git(repo, "worktree", "add", "-q", str(wt), "-b", "feat").returncode == 0
    mid_rebase(wt, 8 * HOURS)
    assert fired(f"git worktree remove {wt}", repo, INFLIGHT)
    assert fired(f"git -C {repo} worktree remove --force {wt}", tmp_path, INFLIGHT)


def test_removing_a_worktree_with_no_operation_in_flight_passes(repo, tmp_path):
    wt = tmp_path / "wt-quiet"
    assert run_git(repo, "worktree", "add", "-q", str(wt), "-b", "feat2").returncode == 0
    assert not fired(f"git worktree remove {wt}", repo, INFLIGHT)


def test_abort_with_nothing_in_flight_passes(repo):
    assert not fired("git rebase --abort", repo, INFLIGHT)
    assert not fired("git merge --abort", repo, INFLIGHT)


def test_threshold_is_overridable_by_env(repo, monkeypatch):
    mid_rebase(repo, 600)                                   # ten minutes old
    assert not fired("git rebase --abort", repo, INFLIGHT)
    monkeypatch.setenv("WYS_INFLIGHT_MIN_AGE_S", "300")
    assert fired("git rebase --abort", repo, INFLIGHT)


def test_the_stale_hit_names_what_and_how_old(repo):
    mid_rebase(repo, 12 * HOURS)
    hits = wys.evaluate("Bash", {"command": "git rebase --abort"}, shell="zsh", user="t", rules=RULES, cwd=str(repo))
    h = next(h for h in hits if h["id"] == INFLIGHT)
    text = wys.render([h])
    assert "rebase" in text and "12 h" in text and h["severity"] == "block"
