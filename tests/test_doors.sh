#!/bin/sh
# test_doors.sh — every door listed in README "Requirements and floor" must probe WORKS or
# REASON at the base floor (never CRASH, never SILENT). Run: sh tests/test_doors.sh
# The probe classifier (floor-sandbox.sh): WORKS = exit 0 + stdout; REASON = non-zero +
# a stderr line naming the dependency or an install command; SILENT/CRASH fail here.
# A door test NEVER skips for a floor reason: a missing probe tool is a FAIL.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
fail=0
pass=0

FS=${FLOOR_SANDBOX:-$(command -v floor-sandbox.sh || true)}
if [ -z "$FS" ]; then
  echo "FAIL floor-sandbox.sh not found (run-to-completion >= 1.13 bin must be on PATH, or set FLOOR_SANDBOX) — cannot probe the floor"
  exit 1
fi

STEPS=$(mktemp)
printf '# dummy step list — only --probe is used\n' > "$STEPS"
T=$(mktemp -d)
trap 'rm -f "$STEPS"; rm -rf "$T"' EXIT

check() { if [ "$1" -eq 0 ]; then echo "ok   $2"; pass=$((pass+1)); else echo "FAIL $2"; fail=1; fi; }

probe() { # <name> <cmd>
  name=$1; cmd=$2
  out=$("$FS" macos "$STEPS" --probe "$cmd" 2>/dev/null | tail -1)
  case $out in
    WORKS*|REASON*) printf 'ok   %s: %s\n' "$name" "$out" ;;
    *) printf 'FAIL %s: %s\n' "$name" "$out"; fail=1 ;;
  esac
}

# A payload that trips shell/backtick-in-dquote, so `check` has real output on the CLT floor.
TRIP='{"tool_name":"Bash","tool_input":{"command":"echo \"run `make` first\""}}'
DOOR="$ROOT/bin/wys-door"
ENTRY="$ROOT/bin/watch-your-step.py"

echo "== base floor: every hooks.json route through the door =="
probe door-check        "printf '%s' '$TRIP' | sh '$DOOR' --hook '$ENTRY' check"
probe door-primer       "sh '$DOOR' --hook '$ENTRY' primer"
probe door-git-guard    "sh '$DOOR' --hook '$ENTRY' git-guard ensure"

echo "== CLT floor (/usr/bin/python3 3.9 first on PATH): the hook really runs =="
CLT_OUT=$(env -i HOME="$T/clthome" PATH=/usr/bin:/bin sh -c "printf '%s' '$TRIP' | sh '$DOOR' --hook '$ENTRY' check" 2>/dev/null)
case $CLT_OUT in
  *watch-your-step*) check 0 "CLT floor: check blocks the trap through the door" ;;
  *) printf 'FAIL CLT floor: no watch-your-step verdict in: %s\n' "$CLT_OUT"; fail=1 ;;
esac

echo "== reason path: no python3 on PATH -> ONE reason, exit 0, once per session, nothing installed =="
mkdir -p "$T/bin" "$T/clthome"
ln -s /bin/mkdir "$T/bin/mkdir"
# door kit >= rtc 1.17.5: door_once stamps its marker with `date +%s` and reads it back with
# `head` (a TTL so a recycled PPID cannot silence a live session); this stub PATH must carry both.
ln -s /bin/date "$T/bin/date"
ln -s /usr/bin/head "$T/bin/head"
# A failing xcode-select (the kit's own test recipe) makes door_need_python exclude the
# /usr/bin/python3 shim: on a CLT Mac that shim is a real 3.9 and would be found by absolute
# path even with this stub PATH — without the stub there IS no missing-python reason here.
printf '#!/bin/sh\nexit 1\n' > "$T/bin/xcode-select"
chmod +x "$T/bin/xcode-select"
# stub curl: the hook door must NEVER download or install (Do-not 9) — a call fails the test
printf '#!/bin/sh\ntouch "%s/curl-called"\nexit 1\n' "$T" > "$T/bin/curl"
chmod +x "$T/bin/curl"
REASON_OUT=$(env -i PATH="$T/bin" TMPDIR="$T" HOME="$T/clthome" DOOR_SESSION="t7-$$" \
  /bin/sh "$DOOR" --hook "$ENTRY" check 2>&1)
rc=$?
check "$rc" "reason path exits 0 (got rc=$rc)"
NLINES=$(printf '%s\n' "$REASON_OUT" | grep -c .)
[ "$NLINES" = "1" ]; r=$?; check $r "exactly one reason line (got: $REASON_OUT)"
case "$REASON_OUT" in *Python*) r=0 ;; *) r=1 ;; esac; check $r "reason names the dependency (Python)"
case "$REASON_OUT" in *"xcode-select --install"*) r=0 ;; *) r=1 ;; esac; check $r "reason names the CLT route"
case "$REASON_OUT" in *wys-door*) r=0 ;; *) r=1 ;; esac; check $r "reason names the interactive door route"
REASON2=$(env -i PATH="$T/bin" TMPDIR="$T" HOME="$T/clthome" DOOR_SESSION="t7-$$" \
  /bin/sh "$DOOR" --hook "$ENTRY" check 2>&1)
case "$REASON2" in "") r=0 ;; *) r=1 ;; esac; check $r "second call same session: silent (got: $REASON2)"
[ ! -e "$T/curl-called" ]; check $? "curl never invoked (hook door installs nothing)"

echo "== interactive door, not a TTY: ONE reason on stderr, exit 1 =="
INT_OUT=$(env -i PATH="$T/bin" TMPDIR="$T" HOME="$T/clthome" DOOR_SESSION="t7-$$-i" \
  /bin/sh "$DOOR" "$ENTRY" --help 2>&1 >/dev/null)
rc=$?
[ "$rc" = "1" ]; r=$?; check $r "interactive non-tty exits 1 (got rc=$rc)"
NLINES=$(printf '%s\n' "$INT_OUT" | grep -c .)
[ "$NLINES" = "1" ]; r=$?; check $r "interactive non-tty: exactly one reason line (got: $INT_OUT)"

echo "== door wrapper --help =="
sh "$DOOR" --help >/dev/null 2>&1
check $? "wys-door --help"

rm -f "$STEPS"
if [ "$fail" -eq 0 ]; then
  echo "all doors WORKS/REASON at the base floor"
fi
# rtc-ship's fan-out gate (obs 0241) counts one lowercase 'N passed, N failed' line per suite file
echo "$pass passed, $fail failed"
exit "$fail"
