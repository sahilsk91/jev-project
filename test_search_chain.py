"""Verify the search chain: instinct -> web -> grounded brain answer."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev import brain, instincts, skills  # noqa: E402

q = "in how many days is the next FIFA World Cup"

t0 = time.time()
p = instincts.needs_search(q)
print(f"1. needs_search instinct: {p:.2f} [{time.time()-t0:.1f}s]  (want HIGH)")

results = skills.web_search("next FIFA World Cup 2030 dates")
print(f"2. search results: {(results or 'NONE')[:200]}...")

brain.reset_memory()
prompt = (
    f"Web search results for: {q}\n\n{results}\n\n"
    "Answer the original question in ONE short spoken sentence, "
    "using the current date from your system context to count days."
)
t0 = time.time()
a = brain.ask(prompt)
print(f"3. brain answer [{time.time()-t0:.1f}s]: {a}")
