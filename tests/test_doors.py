"""The doors (README "Requirements and floor") never skip: tests/test_doors.sh probes every
hooks.json route through the door at the base floor (WORKS/REASON — never CRASH/SILENT), pins
the reason path (one line, exit 0, once per session, nothing installed), the CLT floor, and
the interactive non-TTY reason. This wrapper runs that script inside the pytest suite.
test_hooks_route_through_door pins the reroute itself: every hooks.json command is
`sh ${CLAUDE_PLUGIN_ROOT}/bin/wys-door --hook ${CLAUDE_PLUGIN_ROOT}/bin/watch-your-step.py …`
— reverting any command to a direct python3 call fails here.
"""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_doors_sh_suite():
    r = subprocess.run(["sh", str(ROOT / "tests" / "test_doors.sh")],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "13 passed, 0 failed" in r.stdout


def test_hooks_route_through_door():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    commands = []
    for entries in hooks["hooks"].values():
        for entry in entries:
            for hook in entry.get("hooks", []):
                commands.append(hook["command"])
    assert commands, "hooks.json has no commands"
    for cmd in commands:
        assert cmd.startswith('sh "${CLAUDE_PLUGIN_ROOT}/bin/wys-door" --hook'), cmd
        assert '"${CLAUDE_PLUGIN_ROOT}/bin/watch-your-step.py"' in cmd, cmd
        assert "python3" not in cmd, cmd
