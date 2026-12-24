"""Live brain test: chat, action parsing, memory, shell handoff."""
import os
import sys

sys.path.insert(0, os.path.expanduser("~/jev-project"))

from jev import brain, skills  # noqa: E402

print("1. chat question:")
print("  ", brain.ask("who invented the telephone"))

print("2. action request:")
r = brain.ask("open the calculator")
say, cmd = brain.parse_action(r)
print(f"   raw: {r!r}")
print(f"   say: {say!r}  cmd: {cmd!r}")

print("3. memory check (should remember from turn 1):")
print("  ", brain.ask("what was the name I asked about?"))

print("4. shell handoff of the parsed cmd:")
if cmd:
    ok, out = skills.run_shell(cmd)
    print(f"   ok={ok} out={out[:80]!r}")

print("5. parse_action robustness (prose-wrapped JSON):")
say, cmd = brain.parse_action('Sure! {"say": "Opening Chrome.", "cmd": "xdg-open https://google.com"} hope that helps')
print(f"   say={say!r} cmd={cmd!r}")
