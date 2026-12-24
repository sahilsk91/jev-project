"""Watch JEV-CODE fix a real bug like opencode: read -> edit -> verify."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev import jcode  # noqa: E402

lines = []


def log(m):
    print(m, flush=True)
    lines.append(m)


def say(t):
    print(f"  🔊 {t}", flush=True)


ca = jcode.CodeAgent(
    say_hook=say,
    ask_hook=lambda q: False,  # no destructive cmds in this lab
    log=log,
    workdir=Path("/tmp/jev_lab"),
)

t0 = time.time()
summary = ca.run(
    "The function average() in calc.py is broken — the tests in test_calc.py "
    "fail. Fix the bug and make sure the tests pass."
)
print(f"\n⏱  {time.time()-t0:.1f}s")
print(f"🏁 SUMMARY: {summary}")

print("\n--- lab state after ---")
print(Path("/tmp/jev_lab/calc.py").read_text())
