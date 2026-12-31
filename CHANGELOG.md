# Changelog

## [0.19.1] — 2026-12-31 — setsid explained where it appears

### Docs — setsid explained where it is mentioned
- `bin/watch-your-step.py` lists `setsid` among the command wrappers it looks through. A comment now says in
  place that `setsid` is a Linux (util-linux) command that macOS does not ship, and that the entry stays so
  Linux command lines still parse. The portable copy is rebuilt to match. Comment only; no rule changes.

### Changed — vendored door kit updated to run-to-completion 1.21.1
- `lib/door/` (the shim the hooks start through) is re-vendored from run-to-completion 1.21.1 (it was
  1.16.0), so the ship gate's `door-kit check` passes again. The portable copy is rebuilt to match.
- The new kit's once-per-session notice (`door_once`) stamps its marker with `date` and reads it with `head`,
  so a recycled parent PID can no longer silence a live session. `tests/test_doors.sh` runs that path with a
  stub PATH, which now also carries `date` and `head`; without them the second call printed again.

## [0.19.0] — 2026-12-22 — git/inflight-op-destroy: block aborting or removing a stale in-progress git operation

- New blocking rule `git/inflight-op-destroy`. It stops `git {rebase|merge|cherry-pick|revert|am}
  --abort|--quit` and `git worktree remove <path>` when the target worktree holds an in-progress
  operation that last moved more than an hour ago (`WYS_INFLIGHT_MIN_AGE_S` overrides the threshold).
  A hook cannot know who started an operation, so age is the proxy: a state that has sat for an hour is
  residue or another session's work; a fresh one is the caller's own and passes untouched, so an ordinary
  `git merge --abort` after your own conflict is not interrupted. If the stale operation really is yours:
  end the command with `# wys:allow git/inflight-op-destroy`.
- Incident behind it (2026-12-21): a free session ran `git rebase --abort` in a worktree another session had
  left mid-rebase, then removed that worktree and its branch. Nothing was lost only because the work had
  already shipped; nobody had authorised touching it.
- Precision: each abort verb is checked only against its own operation's markers (`rebase` -> rebase-merge /
  rebase-apply, `merge` -> MERGE_HEAD, `cherry-pick` -> CHERRY_PICK_HEAD, `revert` -> REVERT_HEAD, `am` ->
  rebase-apply), so `git cherry-pick --abort` during a stale merge (which git itself refuses) does not fire.
  `-C <dir>` and `cd <dir> &&` are followed, and linked worktrees resolve their own git dir.
- Tests (9, against REAL repos mid-conflict): stale and fresh rebase, `-C`/`cd`, merge, a linked worktree
  holding a stale rebase, a worktree with nothing in flight, nothing to abort, the env threshold, and the
  rendered message. Five guard mutants were each planted alone and went RED.
- The primer line is 56 characters, exactly the headroom left in the 5,550-character primer budget; the next
  rule needs a budget decision.

## [0.18.1] — 2026-12-21 — jobs-p-kill-reaper: pkill coverage + case gaps closed

### Changed
- **`zsh/jobs-p-kill-reaper` pattern widened to `pkill`; 4 cases added.** An out-of-family
  review of the 0.17.8 rule (5 minor findings) found `pkill $(jobs -p)` unmatched — an empty
  expansion there is a usage error silenced the same way — and no flag cases exercising the
  backtick form or `jobs -l`, nor a pass case pinning the `echo $(jobs -p)` boundary. The
  pattern is now `\b(?:kill|pkill)\b`; every flagged shape has a case.

## [0.18.0] — 2026-12-21 — H1 batch: the Read pages rewrite barrier + three new shell rules

### Changed — a guard that refuses seven times teaches nothing: `pages` on a text file now rewrites itself

- `tool/read-pages-non-pdf` (obs 0276, user-approved H1): a text-file Read carrying `pages` is
  REDIRECTED via `updatedInput` instead of blocked — an `"A-B"` range rewrites to
  `offset=A, limit=B-A+1`, a bare N is dropped (the harness ignored it anyway, so the content is
  identical); only an unmappable value still blocks. Seven sessions logged the same refusal loop;
  the rewrite makes the wrong call cost zero and self-documenting (the redirect carries the
  mapping in its context). All four changes RED first; each mutation (rewrite removed, each new
  check disabled) turns its tests red, restores byte-identical.

### Added — three shell rules (obs 0268, 0269, 0280)

- `shell/env-prefix-scope`: `VAR=x cmd` scopes VAR to that one command — a later bare `$VAR`
  after `;`, `&&`, `||`, `|` or a newline is EMPTY (its file argument collapses and the command
  reads stdin, hanging the shell). Quote/comment/heredoc-aware; a plain assignment statement
  never warns.
- `shell/sed-mutation-specials`: a backtick in a sed program breaks the sed script itself — BSD
  sed parse-errors, edits nothing, and the mutation drill that follows reads green. The fix text
  carries the discipline: a drill must grep the mutated file before the test result counts.
- `shell/app-bundle-binary`: executing an `.app`'s `Contents/MacOS` binary launches the GUI over
  the user's running instance (even with `--help`); reading the binary (`strings`, `otool`) passes.

### Changed — git/worktree-add-env-dirs names the editable-install trap (obs 0279)

- Never symlink a worktree venv that holds `pip install -e` of the repo itself: the editable
  install pins the import path to the source checkout, so any `-P`/`-I`/changed-cwd subprocess
  runs the wrong tree. Bootstrap a real venv in the worktree instead.

## [0.17.8] — 2026-12-21 — zsh/jobs-p-kill-reaper: the silent no-op reaper

### Added
- **`zsh/jobs-p-kill-reaper` (warn, zsh-only).** In a non-interactive zsh, job control is off:
  `$(jobs -p)` expands empty, so `kill $(jobs -p)` calls kill with no arguments and rc 1 —
  and `2>/dev/null` silences that proof. Every backgrounded loop survives as a launchd orphan
  and spins until killed by hand. Measured 2026-12-20: 8 `while :; do :; done` stress loops
  from a broker verification one-liner burned ~8 cores for 31 h after their session and
  worktree were already gone (obs 0329). The fix names the working pattern: record
  `pids="$pids $!"` at spawn, kill WITHOUT silencing stderr, and give any load generator its
  own SECONDS-based expiry so a failed reaper cannot leak an immortal spinner.

## [0.17.7] — 2026-12-16 — the branch-delete refusal names patch-equivalent content

### Fixed
- **The branch-delete refusal no longer claims a loss that is not one.** A branch whose changes
  already reached another ref by cherry-pick or rebase is invisible to sha-reachability — the
  same patch, a different sha — so deleting it was refused with "its commits are reachable from
  no other branch, tag or remote-tracking ref", and the reader had to run `git log
  --cherry-pick` by hand to learn nothing would be lost (2026-12-16, motion-pipeline: the fix
  had landed on main as a different sha mid-ship). On the refusal path the guard now probes
  each candidate ref with `git cherry` — no `+` line means every commit of the dying branch
  exists there by patch-id — and names the ref: "the same changes already exist on
  refs/heads/main (patch-equivalent — deleting loses nothing)". The barrier is unchanged: still
  exit 1, still `WYS_ALLOW_BRANCH_DELETE=1` to confirm. Truly unique content still gets the
  plain refusal — a probe that cannot answer never upgrades the message.
- Tests: red-first, and the mutation (probe disabled) turns the new test red;
  `test_ref_does_not_claim_equivalence_for_truly_unique_content` pins the negative, and the
  cherry-pick fixture pins a measured trap — commits in the same second produce a
  byte-identical sha, not an equivalent one, so the test sets deterministic dates. 590 passed.

## [0.17.6] — 2026-12-14 — door-kit shim no longer loops on itself

### Fixed
- **`bin/door-kit` can no longer exec itself.** The shim ended in a bare `exec door-kit "$@"`; when it or another plugin's identical shim came first on PATH it re-exec'd itself forever and a ship's `door-kit check` gate hung with no output (2026-12-13: 17 min). It is now a verbatim copy of run-to-completion's `install/door-kit-shim.sh` (1.16.1; cmp-verified): it skips its own directory and every `door-kit` on PATH carrying the `shim to the door-kit tool` marker, execs the first real tool, exits 127 with one line when only shims are found.
- Verified in this repo: two old-style shims first on PATH -> real tool rc 0 in under 1 s; `bin/door-kit check .` passes in under 1 s; old shim under the same PATH still hangs (timeout rc 124); shims-only PATH -> 127 immediately.

## [0.17.5] — 2026-12-13 — dependency floor: every hook routed through a door (lib/door kit)

### Added

- `bin/wys-door` — door wrapper for `bin/watch-your-step.py` (vendored `lib/door` kit, pinned by sha256 in `lib/door/door-kit.json`). All three hooks.json commands now run `sh bin/wys-door --hook bin/watch-your-step.py …`. On an untouched Mac without the Command Line Tools the old routing crashed (`python3: command not found`, the audit's base-floor CRASH); now the hook prints ONE reason naming the dependency and both root-free routes (CLT `xcode-select --install`, or the interactive door's private uv-fetched Python), once per session, to stdout with exit 0 — the session never breaks, and the hook never downloads or installs anything.
- Interactive door mode (hand-run `sh bin/wys-door bin/watch-your-step.py …`): on a TTY offers ONCE per session to fetch a private Python via pinned-checksum uv (~20 MB, no admin rights), then re-execs the real entry with that interpreter first on PATH; without a TTY, ONE reason on stderr, exit 1. A previously fetched private Python is reused without asking.
- Floors declared in rtc-ship.json — `python_floor: "3.9"` + `shell_floor: "3.2"`, both tested by `tests/test_doors.sh` (13 checks: every door probes WORKS/REASON at the base floor via `floor-sandbox.sh`, the CLT floor really blocks a trap through the door, the reason path is one line / exit 0 / once per session / never installs (stub `curl` must not be called), the interactive non-TTY reason, `--help`). Never skips: a missing probe tool is a FAIL. Wired into pytest as `tests/test_doors.py`, which also pins the reroute structurally (any hook command reverting to a direct `python3 …` fails).
- `bin/door-kit` — shim to the door-kit tool (source lives in run-to-completion, resolved at call time), so rtc-ship's `door-kit check` ship gate runs against the vendored kit. README "Requirements and floor" table; "Try it" routes through the door so the documented commands work at the floor too. Portable build carries the door kit and the wrapper (`portable/lib/door/`, `portable/scripts/wys-door`, hooks rewritten the same way).

### Floor receipts (2026-12-13)

- OLD routing probed at the base floor: `CRASH 127 bash: python3: command not found` (matches the rollout audit); at the CLT floor: WORKS. NEW door probed: WORKS on all three hook routes at both floors; reason path proven by mutation (silencing the reason turned all probes SILENT and the checks red; un-routing one hook command turned the structural test red).

## [0.17.4] — 2026-12-13 — zsh/unmatched-glob stops at the first match, so the hook no longer times out over ~/.claude/projects

### Fixed

- `zsh/unmatched-glob`: the existence check took the FIRST match (`next(glob.iglob(…))`) instead of expanding every one. Dogfooding 0.17.3 showed the hook still took 9–12 s on `grep -l x */*.jsonl` in `~/.claude/projects`: a profile put 11.85 s of 12.4 s in this check's full `glob.glob` (4700 slow `scandir` calls), past the 10 s hook timeout, so the whole hook, block rules included, failed open. 0.17.3's dash-glob fix alone did not reach that goal. Test `test_existence_check_stops_at_the_first_match` (full `glob.glob` raises, one match consumed; mutation back to `glob.glob` RED). Both glob tests now count only their own rule's expansion.

## [0.17.3] — 2026-12-13 — symlinked env dirs no longer block a worktree remove; dash-glob check stops early; secret-tempfile matches only $variables

### Fixed

- `git/worktree-remove-ignored`: a symlinked `node_modules` / `.venv` (git reports it as a file, `!! node_modules`, no trailing slash) no longer blocks. Removal deletes the link, never its target (verified on a real worktree). This was the real cause of the 2026-12-10 mp-0100 block, found by restoring that worktree from git and replaying; 0.17.1's path list named it at once. Test `test_symlinked_env_dirs_do_not_block` (a real ledger beside the links still blocks and is the only path named).
- `shell/dash-glob-as-options`: expands lazily and stops at the second dash match instead of expanding and sorting every match. Over `~/.claude/projects` (4532 folders) the hook took 2.6–5.3 s per Bash call and, under load, likely passed its 10 s timeout so this BLOCK rule failed open; now 0.54 s. Test makes a full `glob.glob` raise and bounds the consumed matches to 2.
- `shell/secret-tempfile-no-trap`: the credential word must now be part of a `$variable`, and `>&N` (fd duplication) is no longer a file write. It fired on `redact-secret.py … 2>&1` and on a branch named `…-secret`; it MISSED `${DB_PASSWORD} > pw.txt` (`\bPASSWORD\b` cannot match after `_`). 4 new cases in `tests/cases.json`.

## [0.17.2] — 2026-12-13 — feat(d20 batch): ps-argv blocks unnarrowed, Write-overwrite redirects to .unread-N, verdicts quote fragments, 3 new rules, --include globs detected

### Added
- **obs 0110 / D9 — `secrets/ps-argv` now BLOCKS the unnarrowed argv-printing forms** (`ps aux/ax/-ef/-ww`, `ps -o args/command`, `pgrep -a/-fl/--list-full`); piping through `cut/wc/awk/head` downgrades the hit to warn; deliberate use escapes with `# wys:allow secrets/ps-argv`. A warn fired only after the payload was already captured — for exfiltration-shaped rules only block works.
- **obs 0156 / D21 — `tool/write-overwrite-unread`:** a Write to a path that exists on disk and was not Read in this session is REDIRECTED to a suffixed sibling (`<name>.unread-N<ext>`) via `updatedInput`, never silently overwritten — the harness's read-before-overwrite guard does not cover files another process created after session start. Read calls are recorded per session.
- **obs 0129:** pattern-rule verdicts now quote the matched fragment (`matched '…'`), so a block costs one read of the quoted token, not a re-scan of the command.
- **New rules:** `zsh/dquote-var-suffix` (obs 0146: `"$v["` / `"$t:x"` in dquotes — subscript or `:modifier`, warn, suggest `${var}`) and `shell/hash-comment-chain` (obs 0124: a mid-line `#` comment swallows a chained `&&/;/|` after it).
- **obs 0221:** globs embedded in flag values (`--include=*.py` etc.) are detected by `zsh/unmatched-glob` like bare globs.
- **obs 0161 / 0153:** fix texts for `git/discards-uncommitted` and `git/staged-conflict-markers` now cover the rebase-conflict flow (`--ours/--theirs` is safe, preimage recorded; resolve via `git show :2:/:3:`, add and `rebase --continue` in separate calls).
- **obs 0131:** executed test pinning the `(N)`-fails-here primer text (bareglobqual off in the Bash tool).

### Tests
- `tests/test_d20_batch_20261213.py`: 22 tests, one per obs item; mutations of the ps-argv severity and the Write redirect verified red. Full suite 579/579.

## [0.17.1] — 2026-12-12 — git/worktree-remove-ignored names the paths it blocks on

### Fixed

- `git/worktree-remove-ignored` now ends its block message with the first 5 non-cache paths it found (`(not caches: …, … and N more)`). Before, the block named nothing: on 2026-12-10 a session blamed `.venv/` (exempt since 0.4.x), deleted every cache, was blocked again, and filed the rule as too strict while the real file was never identified. Caches are never listed. Test `test_block_message_names_the_risky_paths` (mutation `risky[:0]` → RED).

## [0.17.0] — 2026-12-10 — obs 0179/0196/0200/0205/0209/0230/0236/0239/0243: 3 new guard rules + xdist install-then-n fix + primer notes

### Added — three new guard rules; obs 0118 verified already applied (closed with evidence, no code)

- obs 0179: new warn rule `shell/presence-check-silent-negative` (builtin `presence_check_silent`): `command -v X >/dev/null && X…` with no `||` anywhere collapses "absent" and "clean" into one silence — fix prints the negative and the exit code.
- obs 0209: new block rule `shell/test-run-then-commit-untested`: a test runner followed by `git add/commit/push` in the same command with no `[ … -eq 0 ]` test between — a printed EXIT is not a checked exit.
- obs 0243: new warn rule `shell/secret-tempfile-no-trap`: a credential variable redirected into a file must carry `trap … EXIT` before the write.
- obs 0200: `python/pytest-n-without-xdist` no longer blocks when the SAME command installs pytest-xdist before the `-n` invocation (the pre-run probe can't see it — don't block the fix); fix text says to split the install.
- obs 0205: `tool/read-pages-non-pdf` message now names `offset=` as the replacement for text files.
- obs 0239: `git/branch-delete-unrecoverable` fix text states the check runs BEFORE the command, so a merge earlier in the same && chain does not count — send the delete as its own call after `merge-base --is-ancestor`; notes -d vs -D.
- obs 0196/0230/0236: three new primer notes (allow-suffix at true end of line; `head -n -N` GNU-only; sourced files guard top-level args/exit). PRIMER_MAX_TOTAL 4400 → 5100 per the repo's dated-raise convention.
- Cases: 6 new should_flag/should_pass pairs in tests/cases.json + an xdist install-then-n test. Suite: pytest 548/548 (-n 12) + version consistency + portable 8/8.

## [0.16.0] — 2026-12-09 — git/worktree-add-env-dirs: a new worktree has no .venv/node_modules

### Added — `git/worktree-add-env-dirs` (warn)
- `git worktree add` checks out tracked files only, so the source checkout's gitignored
  environments (`.venv/`, `venv/`, `node_modules/`) never reach the new tree. Its first test run
  then fails, or falls back to the system interpreter, in a way that reads like a code
  regression: 20 failures on 2026-12-03 and 39 on 2026-12-08 (motion-pipeline worktrees), the
  second time "fixed" with a symlink to a sibling's copy that could have been stale.
- A warning, not a block: adding a worktree is legitimate. Stateful: it follows `cd` and `-C`
  the way `git/worktree-add-dirty` does, and names only env dirs that exist AND are ignored (an
  unignored one is untracked, which `git/worktree-add-dirty` already reports). Fix offered:
  bootstrap from the new tree's own lockfile (`uv venv` + install, `npm ci`); if you symlink,
  compare each package version with the lockfile first.
- 5 tests: both dirs named, silent without them, an unignored dir left to the dirty rule, `-C`
  followed, and a mutation case (the check, not the pattern, is what fires).
- The primer budget (all primers together, injected at every session start) rises from 4300 to
  4400 characters for the new rule's primer; it was full at 4298.

## [0.15.0] — 2026-12-01

### Added — `shell/dash-glob-as-options` (block)
- A bare relative glob whose matches START WITH `-` is now blocked: the command parses each
  match as an option and reads nothing. Every `~/.claude/projects` folder is named `-Users-…`,
  so `grep -l PAT */*.jsonl` there examined no file, and with `2>/dev/null` the zero-hit result
  read as "no match" (hit 2026-11-24 and again 2026-12-01).
- Stateful: the glob is expanded where the command runs (its own `cd` included), and the block
  names the first `-` match. Not flagged: `./*/…`, absolute and `~/` globs, quoted or variable
  words, a `--` earlier in the same pipeline stage. Fix offered: `./*/*.jsonl`, `--`, or
  `find . -maxdepth 2 -name '*.jsonl' -exec grep -l PAT {} +`.

## [0.14.0] — 2026-11-30

### Added — `zsh/tied-array-clobber` rule (waypoint watch-your-step-block-zsh, incident session 370fc1a5)

- New rule `zsh/tied-array-clobber` (block, zsh): `path`/`fpath`/`cdpath`/`manpath`/`module_path` are tied arrays (`typeset -T`) bound to PATH, so `for path in …` or `path=…`/`path+=(…)`/`export path=…` rewrites PATH itself and every later command in the line exits 127 while the clobbering line looks fine. The pattern fires on `\bfor\s+(…)\s+in\b` and on an assignment (optionally `export`-prefixed, optionally `+=`) at line start or after `;`/`&`/`|`/newline. Fix text names a safe variable (route, p, f).
- 8 flag + 7 pass cases: the 370fc1a5 incident line, `fpath=(~/x); compinit`, `cd /tmp && path=foo`, a multiline `path=foo` assignment, `for fpath in a b`, `path+=(~/bin)`, `export path=foo`, `module_path=(~/zsh.funcs)`; controls `for route in …`, `PATH=/usr/bin:$PATH ls`, `echo 'path=1'`, the incident line under bash, `mypath=foo; for path_x in …`, `curl -d path=foo …`, `export mypath=foo`, `echo export path=foo`. Mutations (drop `fpath`, drop `\+?`, drop the `export` alternative, drop `module_path` from the assignment branch) each turn their cases RED; the per-rule neutralisation test covers every flag case. M2 review (kat-coder-optiq, local, out-of-family) proved the three false negatives this entry closes; its `$(…)` finding was rebutted by a live probe — subshell views are scanned and `x=$(path=foo; echo hi)` already fires.
- Primer budget 4200 → 4300 (`tests/test_primer.py`, dated): the block was at 4161 before this rule's line; the zsh-only rule count pin went 6 → 7.

## [0.13.0] — 2026-11-30

### Added — `shell/background-rc-tail` rule (task-observer observation 0173)

- New rule `shell/background-rc-tail` (warn, every shell): a `run_in_background` Bash call's completion notice carries the exit code of the command's LAST piece, so `payload > log 2>&1; echo EXIT:$?` or `pytest -q | tail -6` reads "exit code 0" after a failed payload. Three instances 2026-11-27..30 (a pytest run, an rtc-ship loop, a local review); one was copied into a durable note as "exited 0". Fires when the final piece is a reporter (echo, printf, tail, grep, …) after a real payload, joined by `;`/newline or a pipe; exempt: foreground calls, a re-raised status (`exit $rc`), `set -e`/`set -euo pipefail`, `pipefail` for pipes, `&&` and `||` before the reporter, cd/sleep-only sequences, `;` inside quotes or comments. Fix text: `payload > log 2>&1; rc=$?; echo EXIT:$rc; exit $rc`.
- 5 flag + 16 must-not-fire cases. Mutations (drop the background gate, the re-raise/errexit/pipefail exemptions, `||` as masking, cd as a payload, payload by first word only) each go RED. An out-of-family milestone review (GLM 5.3 Flash) found the pipeline gap; the old implementation fails that case.
- Primer budget 4100 → 4200 (`tests/test_primer.py`, dated): the block was at 4097 before this rule's line.

## [0.12.2] — 2026-11-30

### Tests — `zsh/var-colon-modifier` gets a same-shape PASS case for every FIRE case (post-ship QC of 0.12.0)

- An out-of-family QC review found only 2 of the 8 FIRE cases had a matching fix-shape PASS case. Added the `${name}:…` form for `echo $p:h`, `cp $src:t /tmp`, `scp f $host:tmp/`, `export PYTHONPATH=$X:src`, `echo $1:h` and `echo $M:gs/a/b/`, so each FIRE case now has a silent counterpart a reader can check side by side.
- Mutation: adding the braced `${name}:` form to the rule's regex turns 6 PASS cases RED. The review's `:P` finding was rebutted by a real zsh 5.9 probe: `$M:P` prints the absolute path, like `:a`/`:A`. No runtime change.

### Tests — the git-guard overhead test no longer measures machine speed

- `test_e2e_overhead_per_transaction_is_small` asserted a branch creation takes < 0.5 s TOTAL with the guard installed. On 2026-11-30 it failed on an unchanged tree while an endpoint scanner taxed every process spawn (guard added 0.44–0.72 s; traced: only shells ran, never python). It now asserts, relative to the same run: (1) a branch creation never starts python (a logging `python3` shim first on PATH, with a planted positive: a deletion must reach it); (2) the guard's own cost stays below git's hook mechanism cost (a no-op hook on the same event) + 0.05 s, measured interleaved. Mutations: python on every creation → RED on (1); `sleep 0.1` per hook run → RED on (2).

## [0.12.1] — 2026-11-30

- fix: primer drops the refused zsh (f) flag advice

  The `zsh/word-split` rule no longer recommends the `${(f)…}` parameter-flag form:
  the harness removal-safety check refuses commands containing it ("can't be sure it
  read this command the way the shell will") — probed twice 2026-11-30, the (f) form
  refused both times while `${=…}` and while-read ran. The primer now offers
  `${=files}` or a while-read loop; the fix field keeps the warning against the
  refused form without the literal. New test
  `test_no_rule_text_recommends_the_refused_zsh_f_flag` pins the literal out of all
  rule text. Full suite 477 passed; portable/ rebuilt.

## [0.12.0] — 2026-11-29

### Added — `zsh/var-colon-modifier` rule (waypoint watch-your-step-zsh-var)

- New rule `zsh/var-colon-modifier` (warn, zsh only): `$name:` followed by a zsh modifier letter is read as a history-style modifier, not text — also inside double quotes. Measured 2026-11-29: `M=origin/main; git show $M:config/remote-agents.sh` handed git `origin/mainonfig/…`, and `$X:src` aborts the whole line with `bad substitution`.
- The modifier set was measured in zsh 5.9, not copied from docs: `a A c e h l P q Q r t u`, `s`/`&` (substitution), and the `g`/`w` prefixes fire; `x`, `b`, `p` and digits stay literal, so `http://$host:8080`, `$M:path` and `$M:xyz` are silent. `${M}:x`, `"$M":x`, `${M:-x}`, `$((…))`, single quotes, `\$M:t` and bash sessions are must-not-fire cases.
- Fix text: write `${name}:…` (or `"$name":…`).

## [0.11.2] — 2026-11-29

- `test_skill_md_does_not_restate_the_primer_budget` (0.11.1) now catches every spelling of a
  copied budget figure: `\d[\d,]*[\s-]+char(?:acter)?s?\b` matches "2,400 characters" and
  "110-char", which the 0.11.1 pattern (`… chars` only) let through, as well as a figure wrapped
  across a line. Checked against planted copies: both new spellings fail the new test and pass the
  old one. Review follow-up; no runtime change.

## [0.11.1] — 2026-11-29

- **SKILL.md no longer copies the primer budgets.** It said "total budget 2,400 chars" while
  `PRIMER_MAX_TOTAL` has been 4100 since 2026-11-25; the per-line "110 chars" was a second copy of
  `PRIMER_MAX_LINE`. Both now name the constant in `tests/test_primer.py`. New
  `test_skill_md_does_not_restate_the_primer_budget` fails if any `<number> chars` figure returns
  (its regex spans line wraps: the stale 2,400 was wrapped across two lines).
- `pyright tests` is clean (was 11 errors, all real `Optional` narrowing, none configured away):
  `test_git_guard.py` gains `gcfg_set()` for keys a test expects to be set (a named assertion
  instead of a `TypeError` on `None`; `gcfg()` still returns `None` for the absence checks), and
  `test_hermetic.py` asserts its import spec like the other test modules do.

## [0.11.0] — 2026-11-26

### Added — `git/force-push-published` rule + pre-push refusal of non-fast-forward updates (plan 2026-11-26-merge-not-rebase-published-branches)

- New rule `git/force-push-published` (block, stateful): a force-shaped push (`--force`/`-f`/`--force-with-lease`/`+refspec`) over a branch the remote already has fires only when the update is truly non-fast-forward. New-branch pushes, ff no-op forces, and the ship loop's unforced `BR:refs/heads/main` all pass. Overrides: `WYS_ALLOW_FORCE_PUSH=1`, `git -c hook.wys-push-guard.enabled=false`, `# wys:allow git/force-push-published`.
- The git-level `pre-push` guard (`hook.wys-push-guard`) now also refuses a non-fast-forward UPDATE of an existing remote branch — the shape every force-push takes, forced or not (git rejects the unforced form only after the hook runs; measured 2026-11-26). A remote tip this repo has never fetched is refused with a `git fetch` hint. Overrides: `WYS_ALLOW_FORCE_PUSH=1` / `git -c hook.wys-push-guard.enabled=false`.
- Primer budget raised 4000 → 4100 for the new primer line (dated comment in `tests/test_primer.py`).

## [0.10.9] — 2026-11-26

### Fixed — .gitignore covers .DS_Store

- A stray Finder `.DS_Store` in the canonical checkout blocked a ship on 2026-11-25
  (backed up to `~/.claude/backups/watch-your-step-DS_Store-20261125-185401`, then removed).
  `.gitignore` now lists `.DS_Store`; verified with `git check-ignore -v .DS_Store`.

## [0.10.8] — 2026-11-25

### Added — 10 memory primer notes (run-5 §C migration, plan 2026-11-25-memory-plugin-primer Task 1)
- `rules.json` `primer_notes` now carry the literal trigger vocabulary of the migrated MEMORY.md
  entries, printed by the SessionStart `primer` command on both lanes: worktree `.git` is a file
  (`git rev-parse --absolute-git-dir`, never concat `<wt>/.git/…`), `~/ClaudeWorkspace` is a folder
  of repos, not a repo; `path/home-typo` fires on ANY literal home-path substring in the command
  (bracket escapes do not dodge it); `env -u GH_TOKEN gh …` keyring fallback for PAT-403 writes;
  BSD sed `bad flag in substitute command` → `s|a|b|`; gh api `--allow-escape-sequences`, `-F`
  vs `-f`, `--method GET`; `/bin/bash` 3.2 vs brew bash 5.3 first on PATH; Bash-tool PATH vs
  spawned hooks (`env -i` reproduction); exit-0 no-op one-liners (log it, read `EXIT:`).
- Primer budget raised 2900 → 4000 chars in `tests/test_primer.py` — same move-bytes-from-index
  rationale as the 2026-11-18 bump.
- New `tests/test_memory_primers_20261125.py`: one parametrised test per line asserting the exact
  token appears in the `primer` hook output, plus one parametrised case per lane (localhost proxy
  and gateway base URL). RED before the lines landed (11 failed), mutation-checked: removing one
  line turns the suite red, restore is byte-identical.

## [0.10.7] — 2026-11-25

### Added — `python/pytest-n-without-xdist` (block): `python3 -m pytest -n` where that Python has no xdist
- pytest exits 4 (usage error: unrecognized `-n`) before collecting anything, and the 4 read off
  a log or pipeline looks like a test verdict. Recurred twice on 2026-11-25 despite a memory note.
- Stateful: the check live-probes the NAMED interpreter (`<interp> -c "import xdist"`, 5 s cap), so
  it fires only where the trap is real — a machine whose `python3` has xdist never sees it. Fails
  open when the interpreter cannot be resolved or the probe errors. Covers `-n N`, `-nN`, `-n=N`,
  `--numprocesses[=N]`, env prefixes, interpreter flags (`-B`), and later `&&`/`;`/`|` links.
- Tests: `tests/test_pytest_n_xdist.py`, 9 hermetic cases against stub interpreters (5 red first;
  3 mutants killed: probe result ignored, flag regex narrowed, PATH resolution dropped).

## [0.10.6] — 2026-11-25

### Fixed — `scripts/build-portable.py` is executable (mode 100644 → 100755)
- It has a shebang and its usage text reads `build-portable.py …`, but running it by path gave
  `permission denied`. Mode-only change; no behaviour change for plugin users. Suite: 409 passed.

## [0.10.5] — 2026-11-25

### Fixed — `zsh/unmatched-glob` stopped recommending `(N)`, which aborts in the Bash tool
- Measured 2026-11-25: Claude Code's Bash tool runs zsh with `bareglobqual` OFF (plain `zsh -ic`
  has it on; the shell snapshot never touches it). There `*.json(N)` is a pattern with a group,
  "ends in `.jsonN`", and aborts with `no matches found` even when real `*.json` files exist.
- The check now judges an `(…)`-qualified glob as that literal pattern instead of exempting it,
  unless the command runs `setopt bareglobqual` (any spelling zsh accepts).
- `setopt NULL_GLOB` is now recognised in every spelling zsh accepts (`nullglob`, `null_glob`),
  and `setopt`/`unsetopt` count as read-only so a leading `setopt …;` no longer hides a verdict.
- `fix:` and primer now point at `find -name` / `setopt NULL_GLOB` and warn that `(N)` fails.
- Tests: 6 new/changed cases in `tests/test_unmatched_glob.py` (3 mutation-checked: bareglobqual
  detection, literal-group positive control, nullglob spelling), `rm *.log(N)` case flipped to flag.

## [0.10.4] — 2026-11-19

### Added — `tool/shell-tool-casing` rule + primer line: the shell tool is `Bash` (capital B); a lowercase `bash` call fails with `No such tool available: bash`
- Fires on the tool NAME (consulted before the Bash/non-Bash branch split in evaluate()), block severity, primer line ships in every session, flag/pass cases + mutation test in cases.json. Recurring free-lane slip (2026-11-03, 2026-11-19). Removed from CLAUDE.md per user — the primer is now the rule's home. Suite: 403 passed.

## [0.10.3] — 2026-11-18

### Added — new rule `shell/grep-q-mid-pipe` + primer_notes (memory migration group A, plan 2026-11-18)
- `grep -q` anywhere except the LAST stage of a pipeline always yields empty (-q suppresses stdout),
  so the predicate is always false. New warn rule fires on `grep -q … | …` (also combined flags like
  `-lq` and `--quiet`); `… | grep -q .` at the end and bare `grep -q pat file` stay quiet. Incident
  2026-11-16: `grep -lq pat files | grep -v x` emptied a sudo-in-terminal `--verify`, which then
  reported NOT_VERIFIED while the launch had succeeded. Tests: tests/test_grep_q_mid_pipe.py (7,
  RED first) + flag/pass cases in tests/cases.json; mutation-tested per test_rules.py.
- New `primer_notes` top-level in rules.json: primer-only lines for traps the guard does not match,
  printed under a `notes/` group by `build_primer` (fail-open, never stalls session start). Carries the
  migrated group-A notes: guard-block remedy (a blocked command ran NOTHING; WYS_ALLOW_* only on
  explicit user say-so), harness rm-in-`bash -c` denial, sandbox git 100001 / gh -26276 meaning.
  Primer budget 2400→2900 (bytes move from the always-loaded MEMORY.md index to here).

## [0.10.2] — 2026-11-16

### Changed — SessionStart primer prominence (user request 2026-11-16)

- `build_primer()` now names the detected shell on line 2 — "shell detected: zsh — the zsh/
  section below applies to EVERY Bash call in this session" — and renders the detected shell's
  rule group FIRST instead of alphabetical-last (fallback banner when the shell has no group).
  Motivation: `zsh/equals-word` fired 3x in one session (plus incidents 2026-09-30, 2026-10-24)
  while its group sat at line 30 of 36. The PreToolUse guard is unchanged — this is
  prevention, so the guard stays a rarely-firing safety net.
- `tests/test_primer.py` gains `test_primer_names_detected_shell_and_pins_its_group_first`
  (red on the old ordering, green on the new — verified both ways).

## [0.10.1] — 2026-11-15

### Added — Phase 4 Wave B: committed portable package (COORDINATION C1/C2)

- New `scripts/build-portable.py` (from the reviewed pilot pattern) generates the committed
  `portable/` package: same-name manifest, the skill, the hooks (commands rewritten
  bin/ -> scripts/), the CLI at `scripts/watch-your-step.py`, and `rules/rules.json` at the
  portable ROOT (the CLI resolves ROOT = dirname(dirname(__file__))). Emits
  `portable/PORTABLE-BUILD.json` (haiggoh-portable-build/1) and a deterministic
  `dist/watch-your-step-portable.zip`.
- `tests/test_portable.py` pins freshness, same-name manifest, no `bin/`, the host->portable
  set (skill + hook refs + rules.json byte-identical), closure completeness (the .py escape
  ban strips strings/comments via tokenize so usage examples like `../.wt/<name>` don't
  false-positive), the C2 schema, deterministic side-effect-free zip — and a functional
  check that the portable CLI emits the primer from the portable root.

 2026-11-13

### Added — three rules from the measured incident log

- `shell/pipe-hides-exit` (warn): a test runner piped into `tail`/`head`/`grep`/`tee` whose exit
  code is then CONSUMED (`&&`, `||`, reading `$?`, or the pipeline backgrounded) — a pipeline's
  exit is its last stage's, so a failing suite reads green. 4 flag + 5 pass cases; `set -o pipefail`
  and `cmd > log 2>&1; echo EXIT:$?` are exempt. Obs 0062 (3x) + obs 0097.
- `git/pathspec-case` (warn, stateful): a pathspec typed with a different directory case than the
  index holds, while `core.ignorecase=true` (the macOS default) — read-only probes report a false
  ABSENCE for a tracked file, add/commit stage or miss the wrong spelling. Silent on a
  case-sensitive volume. Obs 0071 (2x).
- `git/switch-in-primary` (warn, stateful): a NEW branch (`switch -c/-C`, `checkout -b/-B`) cut in
  the repo's PRIMARY checkout, which other tooling resolves through. Suggests `git worktree add`.
  Obs 0073.
- 27 rules; both stateful rules proven against real temp repos in `tests/test_git_rules.py`
  (flag, pass, `-C`-target resolution, case-sensitive volume), each mutation-tested red.

## [0.9.1] — 2026-11-09

### Added — `python/mutation-stale-pyc`: warn on a mutation loop that can run a stale `.pyc`

- Warns when one Bash command edits in place (`sed -i`, `sed --in-place`, `perl -i`) AND runs `pytest`
  without `PYTHONDONTWRITEBYTECODE=` or `python -B`. CPython validates a cached `.pyc` on (mtime in whole
  seconds, size), so a same-width mutation within the same second imports the previous version: a mutant
  can pass, or go red as a different mutant. Incident 2026-11-08 (csl knob table), in `docs/incidents.md`.
- 4 flag + 5 pass cases; a mutation that removes the exemption turns the pass case red. 24 rules now, each
  with its `primer` line.

## [0.9.0] — 2026-11-05

### Added — session-start primer: every rule's one-line `primer` injected once at SessionStart

- Each of the 23 rules in `rules/rules.json` carries a `primer` field (imperative, <= 110 chars,
  <= 2,400 chars total). The new `watch-your-step.py primer` subcommand renders them grouped by
  family into a SessionStart `additionalContext` (~2.1 KB), registered in `hooks/hooks.json`
  beside `git-guard ensure` with timeout 5. The PreToolUse guard stays the safety net; the
  primer is prevention, so the model knows the trap before it types the command.
- Honours the same knobs as the guard: `WATCH_YOUR_STEP_DISABLE=all` (or individual ids)
  silences it, `WATCH_YOUR_STEP_SHELL=bash` omits the `zsh/` rules, a corrupt rules file prints
  nothing and exits 0 (fail-open). `--help` documents the subcommand; unknown flags exit 2.
- Barrier: `tests/test_primer.py` fails the suite when a rule ships without a primer or over
  budget, and `test_rules_schema` now requires the field. TDD with mutation checks; full suite
  346 passed.

## [0.8.2] — 2026-11-05

### Fixed — `zsh/unmatched-glob` no longer warns about a glob over files an earlier statement creates

- The rule judged every glob word against the filesystem at HOOK time, so a command line whose
  earlier statement creates the files — `python3 digest.py --outdir D; grep -c x D/batch-*.txt`, or
  a loop writing `task-$i.json` followed by `ls task-*.json` — warned although zsh expands the glob
  only after that statement ran. Two false warnings in one session, 2026-11-05.
- A glob in a LATER statement now gets a verdict only when every earlier statement is provably
  read-only (a small allowlist: `cd ls echo cat grep find` without `-exec`/`-delete` …, no write
  redirect). Any unknown command means no verdict — the plugin's fail-open rule. A glob in the first
  statement, or in the same pipeline, is judged exactly as before.
- Corrected the rule's message and README row: measured with real zsh, an unmatched glob aborts its
  own command and the whole pipeline it sits in, while an earlier `;`-separated statement has
  already run (the old text said "earlier … stages silently never execute").
- Tests: 9 new cases in `tests/test_unmatched_glob.py` — 6 mutation-checked (red with the guard
  neutralised), 3 pinning that the rule still warns. Full suite 337 passed.

## [0.8.1] — 2026-11-03

### Fixed — the git branch guard no longer misreads `git pack-refs` as a branch deletion

- The reference-transaction hook now detects a `pack-refs` ancestor (shared `_git_ancestor_toks`
  walk, like the rename detection) and skips the transaction: pack-refs deletes every LOOSE ref
  in one transaction and re-creates it packed with the SAME value — a move, not a deletion.
  Measured 2026-10-31 and again 2026-11-03 during an rtc ship cleanup: the guard refused during
  pack-refs and its message pointed at force-deleting the named branch (waypoint
  watch-your-step-the-git-level).
- Regression tests: an e2e `git pack-refs --all` passes with the branch intact AND a real
  `branch -D` of it still refuses afterwards; a unit test pins the pack-refs parent detection.
  Both mutation-checked (disabling the detection turns them red). Full suite 328 passed.
## [0.8.0] — 2026-10-31

### Added — shebang rule `shell/python-shebang-mismatch` (block)

- `python3 <file>` where the file's own first line names a DIFFERENT interpreter is blocked
  with the exact fix (run the file directly so the shebang picks the interpreter). The verdict
  needs a file read, so the check lives in the engine (`check_python_shebang_mismatch`), not a
  pure pattern; `#!/usr/bin/env X` resolves through env; missing/unreadable files and `-c`/`-m`
  flags give NO verdict (fail open). Proven in tests/test_shebang_rule.py (11 tests,
  mutation-checked; live-fired via the `test` subcommand). Measured incident: a #!/bin/sh .py
  shim gave a misleading SyntaxError under python3.

### Tests — the 5 pins deferred from the 0.6.0 final review (waypoint watch-your-step-5-deferred)

- unresolvable names (`$VAR`, backtick) give no verdict; trailing `# wys:allow` pass case on
  branch-delete; ls-remote TimeoutExpired fails open (via the push-delete path);
  WYS_ALLOW_BRANCH_DELETE=1 e2e through the git-hook wrapper; evaluate overhead < 0.5 s/call.

## [0.7.3] — 2026-10-31

### Fixed
- **`path/home-typo` no longer fires on a bare `-Users-<name>` slug in data**: the slug alternative now
  matches only where the slug is resolved as a path — under `projects/`, or as a `--project` value. A slug
  inside a test-fixture string or prose (e.g. `fixture = "-Users-me-proj"`) used to be read as a foreign
  home directory and BLOCKED. Two regression pass-cases added; the `--project "-Users-<other>$"` flag case
  still fires.

## [0.7.2] — 2026-10-31

### Changed
- The plugin description (plugin.json, and the marketplace listing it feeds) is rewritten to describe
  the plugin's full current capabilities.

## [0.7.1] - 2026-10-31

- **Fix `path/home-typo` false positive on project-dir arguments**: the `-Users-…` capture class was missing
  the `$ ; : )` exclusions the `/Users-…` alternative has, so a trailing `$` in an arg like
  `--project "<project-dir>$"` was captured INTO the name, which then neither equalled the login user nor
  existed as a directory — a false BLOCK on a legitimate `~/.claude/projects/` dir name (caught live
  2026-10-30 when an `audit-scan --project "<project-dir>$"` call was denied). Regression cases added:
  should-pass for the own-user-`$` arg (mutation-verified red with the old class) and should-flag for a
  near-miss user-`$` arg, so typo detection is unchanged. Suite 308/308.

## [0.7.0] - 2026-10-29

- **Three new warning rules, migrated out of always-on memory** (the lesson stays in `docs/incidents.md`, the
  barrier is the hook): `claude/headless-loads-mcp` (a headless `claude -p` without `--strict-mcp-config`
  loads every MCP server, ~5 min startup), `git/add-all` (`git add -A`/`--all`/`.` stages the user's unsaved
  work), `shell/awk-nr1-batched-find` (`NR==1` in a batched `find -exec awk … {} +` sees only the first file).
- Each rule has should-flag and should-pass cases and was mutation-checked (disabling its pattern turns 4, 5 and
  3 cases red). A replay over 6,136 real Bash commands: 0 hits for the first and third, 7 for `git/add-all`, all
  in throwaway `mktemp` repos, so it is a warning with a documented `# wys:allow git/add-all`.
- Not migrated: a `python3 <script>` whose shebang names another interpreter needs a file read, which the
  pattern engine has no check for yet.
- Docs addendum (commit 4849983, earlier the same day, docs-only): the README h1 carries the
  About-verbatim pair 🛘🥾 per the branding plan's stated default (plugin.json keeps single 🥾
  for stability — that divergence is by design, not drift). Recorded here rather than in its own
  release entry — no version bump.
- Tests: 306 pass.

## [0.6.0] - 2026-10-29

- **New: a git-level branch guard.** A PreToolUse hook only sees the command an agent types, and a branch
  deletion also arrives through `$VAR`, `bash -c`, `git update-ref -d`, scripts and Python subprocesses — all
  measured CLEAN on 0.5.0. Git's own `reference-transaction` hook is the step every route passes through, so
  watch-your-step now installs it (`hook.wys-branch-guard`) plus a `pre-push` guard (`hook.wys-push-guard`) as
  **config-based hooks in the global git config**: they add to a repo's `.git/hooks` and never replace them,
  and `git hook list --show-scope` shows them. `git-guard ensure` runs at session start, installs them once
  with a one-line announcement, refreshes a stale script path, and never touches them again after
  `git-guard uninstall` (kept as `enabled=false`). Active only under Claude (`CLAUDECODE`); overrides:
  `git -c hook.wys-branch-guard.enabled=false …` or `WYS_ALLOW_BRANCH_DELETE=1`. Fails open on every error.
- **Three traps found while building it, all pinned by tests.** Git appends `"$@"` to a one-line hook, so a
  "fail-open" one-liner ending in `exit 0` ran as `exit 0 prepared`, errored, and **aborted an ordinary commit**;
  the hook now ends in a command that ignores arguments. `git branch -m` deletes the old ref BEFORE
  creating the new one, so the refs alone cannot tell a rename from a loss; the parent git's argv decides.
  And outside a repository `git hook list` sees no config hooks at all, so the install's feature probe read
  every git as unsupported for a session started in `~`; it now probes inside a throwaway repo.
- **`git/branch-delete-unrecoverable`:** judges quoted names and every name of a multi-name delete, sees
  through `git -c k=v`, and its push-delete half finally fires: the holder exclusion named `origin/x` while refs
  print as `refs/remotes/origin/x`, so the deleted ref always held itself (dead code since 0.4.2). It queries the
  remote the command names (not always `origin`), with one `ls-remote` per target inside a 4 s budget.
- **New rule `tool/read-pages-non-pdf` (block):** `Read` with `pages` on a non-PDF, which silently returns line 1.
- **New rule `tool/edit-anchor-mid-indent` (block):** an indentation-led `old_string` matching inside a deeper
  indentation, which re-nests the block while targeted tests stay green.
- **Fixes:** `shell/truncate-before-read` no longer fires on `git show HEAD:X > X` or `echo a > a` (the two real
  false positives); the `git stash -u` escape of `worktree-add-dirty` and `discards-uncommitted` stops at a
  newline; a `# wys:allow` marker counts only in a real comment, not inside a commit message; `test` exits 1
  when a check crashes instead of printing "clean".
- Tests: 282 pass, plus a 17-mutation matrix (each safeguard removed alone turns its test red) and a suite-wide
  tripwire that fails the run if the real `~/.gitconfig` changes.

## [0.5.0] - 2026-10-29

- **New rule `git/discards-uncommitted` (block).** `git checkout -- <path>` restores the worktree from the
  index and never refuses — unlike a branch switch, which carries the changes or errors out. A session lost
  uncommitted work to exactly this form (2026-10-28, echoprism: a checkout meant to revert a test mutation
  also discarded the uncommitted backfill in the same file, with `2>/dev/null` hiding the only tell). The
  rule fires when the invocation would actually discard: the pathspec form of checkout/restore when the
  paths carry uncommitted edits (the `<rev> --` form also counts staged-only edits, because the worktree is
  rewritten from the rev), a forced branch switch (`checkout -f`, `switch --discard-changes`) on any dirty
  tree, `git reset --hard` with tracked edits, and `git clean -f` with untracked files (`-x` adds ignored
  ones). It stays silent where nothing is lost: a clean or untracked-only pathspec (git errors rather than
  loses), `restore --staged` (the worktree copy keeps the work), a plain branch switch, a same-command
  `git stash -u`, quoted or variable pathspecs (no verdict — they may hold the trap), and cache-only noise.
- **The mutation matrix found one test gap**: dropping the untracked-row guard stayed green because the
  from-the-index branch already excludes untracked rows via the column test — the guard is load-bearing
  only for the rev form, and that case is now pinned directly. Two real defects were caught by the flag
  tests on the way to green: a "0 paths" detail string is truthy (a cache-only tree fired on
  `checkout -f main`), and `git restore` without `--` never collected its paths. The plugin.json
  description also names `git/branch-delete-unrecoverable` now, which 0.4.2 omitted from it.
- Tests: 193 pass (17 new, plus the two assertions the matrix forced).

## [0.4.2] - 2026-10-28

- **New rule `git/branch-delete-unrecoverable` (block).** `git branch -D` overrides git's own
  unmerged-branch refusal, and `git push --delete` refuses only the branch the *remote's* HEAD
  points at — a protection that stops applying the moment `origin/HEAD` points elsewhere, which is
  the shape of a repo that renamed its default after cloning. Neither case is reachable by the
  existing `worktree` rules, which look at FILES rather than at commit reachability. The rule fires
  when a deletion would leave the commits reachable from no other ref, and never where git itself
  refuses the deletion (a warning over a git refusal is noise, not protection).
  Found while porting run-to-completion's ship cleanup into `rtc-ship.sh`, where the same
  reachability gap is what its own `in_wt` guard exists to close — see its 0.9.0 CHANGELOG.
- **Two defects the new tests caught in the new rule, both found by mutation.** (1) A
  `git([...])` call in each remote helper was missing its `cwd`, so both raised `TypeError` —
  invisible, because `evaluate()` wraps every check in `try/except` and turns a crash into
  "did not fire". A totality test at *that* seam cannot see a crash; it must call the check
  directly, which is what caught it once rewritten. (2) `git branch -D <nonexistent>` fired,
  because an unresolvable revision is indistinguishable from an unrecoverable one; a branch that
  does not exist locally is now no verdict.
- **The remote's HEAD is queried (`git ls-remote --symref`), not read from
  `refs/remotes/origin/HEAD`.** That ref is written by `git clone` and `git remote set-head`, and is
  absent in a `git init` + `git remote add` repo — reading it made the rule treat the remote's own
  answer as the local repo's convention, which silently disabled the default-branch protection.
- Tests: 176 pass. The mutation matrix — each safeguard removed or degraded in turn — is what
  found the two defects above, and then found two more in itself:
  - a **dead branch**: the local "merged into the default branch" escape. If a branch's tip is an
    ancestor of the default branch, the default branch *is* a holder, so `_holders` already covers
    it. Deleting it left the suite green, which is how it was found; removed.
  - a **test passing for the wrong reason**: `push --delete <merged>` was never given a remote
    branch to delete, so `ls-remote` found nothing and the remote path never ran. It passes now,
    and deleting the escape it covers turns it red.
  The remaining seven safeguards are each pinned by a named test, so the suite is green because
  the guards work, not because nothing was exercised.

## [0.4.1] - 2026-10-26

- `git/worktree-remove-ignored` promoted from **warn to block**. It detected the doomed worktree
  correctly and the removal still happened: `bin/watch-your-step.py`'s emit path gives
  `permissionDecision: deny` only for `severity: "block"`, and this rule was `warn`, so it
  produced additionalContext while the destructive call proceeded. Measured on 2026-10-26: a
  session removed a worktree whose `.superpowers/sdd/` plan ledger existed nowhere else — the
  second time this exact loss happened, after the 2026-10-19 incident the rule already cited.
  Five sibling rules (including the other git rule, `git/staged-conflict-markers`) already block,
  so the block path is proven here; this rule was simply never promoted.
- Tests: the compound and piped form that caused the loss now asserts the **deny** is emitted,
  not merely that the rule fires — that second assertion is the one that would have stopped it.
  The matcher needed no change: it already scans the whole command string, verified by running
  the real command shape through the module.
  The matcher was never the problem, and neither was the `.DS_Store` handling: both were
  already correct. What the investigation DID find, by testing them:
  - a directory git collapses (`?? sub/`) was judged on its NAME alone, so a real file
    beside a `.DS_Store` could be missed. Collapsed dirs are now INSPECTED, which also
    fixes `venv/` — the last component is the directory itself, so `parts[:-1]` skipping it
    was wrong for the stash rule's untracked-list filter too (a latent bug this exposed).
  - `--untracked-files=all` names the file directly, but the collapsed route is what would
    carry the rule if that flag were ever dropped, so a test pins THAT route specifically:
    with the flag removed, blinding the directory inspection is caught.

# Changelog

## [0.4.0] - 2026-10-25

- Four warn rules, two of them state-aware (they inspect the repository at hook time like
  the earlier git rules, following `cd X` and `git -C X`):
  - `git/worktree-add-dirty`: `git worktree add` from a checkout with uncommitted files —
    the new tree starts from HEAD, and the message names how many files stay behind
    (builtin checks may now return a detail string that is appended to their message).
  - `git/stash-untracked`: a bare `git stash` / `git stash push` without
    `-u` / `--include-untracked` / `-a` while untracked files exist — they are left in the
    working tree while the stash looks like it saved everything.
  - `secrets/ps-argv`: `ps aux`/`ax` / `-ef` or `-e -f` / `-ww` / `-o args`/`command`/`cmd`
    and `pgrep -a` / `-fl` / `--list-full` — full process arguments can carry API keys from
    a command line into the transcript; the fix names the argv-free forms
    (`ps -o pid,lstart,comm -p <pids>`, `pgrep -x <name>`). Bare `pgrep -l` is NOT flagged:
    it prints the process name only.
  - `zsh/unquoted-var-arglist` (zsh-only, from observation 0046): an unquoted `$var` (or
    `${var}`) passed as an argument to a file-consuming command whose command word it is,
    together with a hidden stderr (`2>/dev/null`, `&>`, `>/dev/null 2>&1`, `2>&-`) — zsh
    passes the whole list as ONE argument and the failure reads as a clean empty result.
    Loop variables (from their loop onward), same-command array assignments, `${=var}`,
    `$arr[@]` and bash scripts are exempt.
- Proven like the earlier rules: red-first cases in `tests/cases.json` (the two stateful
  rules in `tests/test_git_rules.py`, against real temporary repositories), mutation-checked
  (each flag case is caught by its own rule; each new git check monkeypatched to False turns
  its tests red).
- Hardened by a cross-family adversarial review (DeepSeek V4.1 Flash; 20 findings, each
  verified against the engine before fixing): the pgrep `-l` false positive; `ps -e -f` /
  `ps ax` / top-level `$(ps …)` / wrapper (`time`, `sudo -u root`) false negatives; `${var}`,
  bare-array and command-position fixes in the arglist rule; cache-noise matched by path
  component (`venv/` is cache, `myvenv/plan.md` is not); `git stash store` safe; a preceding
  `git stash -u` in the same command accepted; a cd inside `( )` / `$( )` no longer moves the
  resolved repo. Each fix red-first; suite 135 → 158.
- Replay-checked over 1,788 real commands from ten recent transcripts: 27 hits, all true
  catches — 23 argv-revealing ps/pgrep invocations and four runs of the observation-0046
  `grep … $roots 2>/dev/null` probe itself. Zero false positives, and the safe twins in the
  same corpus (`ps -o lstart=`, `pgrep -f` alone, a quoted `"$pat"`, loop variables) stayed
  silent. Five replay-shaped regression cases pin those shapes. Re-replayed after the review
  fixes over the ten most recent transcripts (771 commands): 24 hits, all classified — ten
  argv-revealing ps/pgrep forms (several caught by the new `ax` and `$( )` shapes, from
  concurrent live sessions' real work), a confirmed dirty-source worktree add, and twelve
  pre-existing unmatched-glob aborts; zero false positives, and the widened arglist patterns
  produced no hits.

## [0.3.0] - 2026-10-25

- `zsh/unmatched-glob` (warn, zsh-only): a bare glob that matches nothing aborts the whole
  command line BEFORE anything runs — the only output is "no matches found", and earlier or
  simultaneous stages (including a `||` fallback) silently never execute. State-aware like
  the git rules: it expands each bare glob against the payload's `cwd`, following the
  command's own `cd X` through the same resolver, and stays quiet when the glob matches, so
  it speaks only when zsh would really refuse. `[[ ]]` and `case` patterns, quoted spans,
  variables, brace words, `(N)`-qualified globs and `setopt NULL_GLOB` are all left alone.
- Proven in `tests/test_unmatched_glob.py` against real directories (the stateful-rule
  convention), plus cwd-independent cases in `tests/cases.json`; mutation-checked both ways
  (a never-fire check and a qualifier-blind check each turn the right tests red).
- Replay-checked over 1,059 real commands from four recent sessions: the first pass found
  two false-positive classes (a glob after `cd X`, a `case` pattern), both fixed with
  replay-shaped regression cases; every remaining hit is either a true catch of the exact
  incident shape (a `2>/dev/null`-guarded probe whose `||` fallback zsh never runs) or a
  correct verdict against today's filesystem.
- `rtc-ship.json` added so `rtc-ship.sh` can ship this repo (its own
  `test_version_consistency.sh` plus the pytest suite as the gate).

## [0.2.0] - 2026-10-24

- Two state-aware git rules. They inspect the repository at hook time instead of matching text, following
  `cd X` and `git -C X`:
  - `git/staged-conflict-markers` (block): a commit or `rebase/merge/cherry-pick --continue` that would record
    `<<<<<<<` / `>>>>>>>` lines, including files that a `git add` earlier in the SAME command is about to stage.
  - `git/worktree-remove-ignored` (warn): `git worktree remove` on a worktree that holds gitignored files other
    than caches, which removal deletes for good.
- Tested against real temporary repositories (`tests/test_git_rules.py`), including a mutation check. A check
  that cannot decide (no git, a quoted path, a timeout) never blocks.

## [0.1.1] - 2026-10-24

- `docs/incidents.md`: the real incident behind each rule, moved here from the author's notes so the rule
  and its evidence live in one place. No behaviour change.

## [0.1.0] - 2026-10-24

First release. A PreToolUse hook that checks each Bash command, and each Read/Write/Edit path, before it runs.

- Eight rules as data (`rules/rules.json`). Four BLOCK silent-corruption traps: a backtick inside double quotes
  or an unquoted heredoc, a mistyped home directory, a file truncated before it is read, and zsh's
  `====` / `==` EQUALS expansion. Four WARN: `"$40"` in quoted prose, `PIPESTATUS` under zsh, `grep -F '^…'`,
  and an unsplit `for f in $var` under zsh.
- A shell-aware tokenizer instead of a raw regex. Single-quoted text, quoted heredocs, comments and
  `"$(cat <<'EOF' … EOF)"` commit messages are read as literal, and a subshell inside double quotes is
  parsed as its own command line.
- Each rule has should-flag and should-pass cases, plus a mutation test proving each flag case is caught by
  its own rule. The engine was replayed over 2,184 real tool calls with no false block.
- Visible overrides: `# wys:allow <rule-id>` on one command, or `WATCH_YOUR_STEP_DISABLE`. The hook fails
  open on its own errors.
- `watch-your-step.py test '<command>'`, `rules`, `--help`.
