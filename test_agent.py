"""Headless Agent test: reflex, chat, and action turns with timings."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev.agent import Agent  # noqa: E402

a = Agent()
a.boot()
a.open_mic()  # allow turns without a call for this test

print("\n1. reflex turn:")
t0 = time.time()
a.handle("what time is it")
print(f"   handle returned in {time.time()-t0:.2f}s (speech still async)")

print("\n2. chat turn:")
t0 = time.time()
a.handle("who invented the telephone")
print(f"   handle returned in {time.time()-t0:.2f}s")

print("\n3. action turn:")
t0 = time.time()
a.handle("open the calculator")
print(f"   handle returned in {time.time()-t0:.2f}s")

print("\n4. fact turn (grounded search):")
t0 = time.time()
a.handle("who won the last FIFA World Cup final")
print(f"   handle returned in {time.time()-t0:.2f}s")

print("\nwaiting for speech queue to drain...")
time.sleep(12)
a.close_mic()
print("✅ AGENT ENGINE OK")
