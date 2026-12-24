"""JEV 8.0 full-turn test: memory, plan, reflex, search — through Agent.handle()."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev.agent import Agent  # noqa: E402

a = Agent(log_file="/tmp/jev_test.log")
a.boot()

print("\n--- 1. memory turn (with name prefix) ---")
t0 = time.time()
a.handle("Sahil, remember that my exams start on Monday")  # noqa: F841
a.spk.stop()  # don't wait for speech in the test
print(f"   handled in {time.time()-t0:.2f}s")

print("\n--- 2. plan turn (opens folder + timer) ---")
t0 = time.time()
a.handle("make a folder called jevtest on the desktop and set a timer for 10 seconds")  # noqa: F841
a.spk.stop()
print(f"   handled in {time.time()-t0:.2f}s")

print("\n--- 3. reflex turn ---")
t0 = time.time()
a.handle("what time is it")
a.spk.stop()
print(f"   handled in {time.time()-t0:.2f}s")

print("\n--- 4. search turn ---")
t0 = time.time()
a.handle("in how many days is the next FIFA World Cup")
a.spk.stop()
print(f"   handled in {time.time()-t0:.2f}s")

import json
from jev import memory
print("\nmemory now:", json.dumps(memory._load(), indent=1)[:400])

print("\n✅ AGENT 8.0 OK")
