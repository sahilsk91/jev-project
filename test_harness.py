"""JEV 8.0 harness test: ears, memory, plans, reflexes, timers, brain."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev import memory, skills  # noqa: E402


def sec(label, fn):
    t0 = time.time()
    out = fn()
    print(f"{label}: {out!r}  [{time.time()-t0:.2f}s]")


print("=== 1. reflexes (must be instant) ===")
sec("what time is it      -> ", lambda: skills.quick("what time is it"))
sec("battery             -> ", lambda: skills.quick("battery"))
sec("volume 30           -> ", lambda: skills.quick("volume 30"))
sec("weather             -> ", lambda: skills.quick("what's the weather"))

print("\n=== 2. timers ===")
sec("timer 0.05 min      -> ", lambda: skills.start_timer(0.05, "test"))
sec("timer parse 5 min   -> ", lambda: skills.quick("set a timer for 5 minutes"))

print("\n=== 3. memory ===")
sec("remember test fact  -> ",
    lambda: memory.remember_fact("remember my sister is called diya"))
sec("name capture        -> ",
    lambda: memory.remember_fact("my name is sahil"))
print("profile block:")
print(memory.profile_block())
sec("search 'sister'     -> ", lambda: memory.search("what is my sister called"))

print("\n=== 4. harness ===")
sec("risky gate rm -rf   -> ", lambda: bool(skills.RISKY.search("rm -rf /tmp/x")))
sec("banned mkfs         -> ", lambda: skills.run_shell("mkfs.ext4 /dev/sda1")[0])
sec("run date            -> ", lambda: skills.run_shell("date")[0])

print("\n=== 5. plan parse (4-tuple) ===")
from jev import brain  # noqa: E402
print("cmd:    ", brain.parse_action('{"say":"Opening.","cmd":"xdg-open ."}'))
print("plan:   ", brain.parse_action(
    '{"say":"On it.","plan":["mkdir -p /tmp/jev_plan","timer: 0.03: ping"],"finalize":"All done."}'))

print("\n✅ HARNESS OK")
