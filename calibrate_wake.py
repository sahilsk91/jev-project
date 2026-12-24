"""Live wake word calibration: stream mic, print hey_jarvis scores in real time.

Run:  python calibrate_wake.py   (then say 'hey jarvis' a few times)
"""
import os
import sys
import time

sys.path.insert(0, os.path.expanduser("~/jev-project"))

from jev import config  # noqa: E402
from jev.voice import Voice  # noqa: E402

v = Voice()
print("loading wake word model...")
v.load_wake_word()
print("opening mic...")
v.start_mic()

DURATION = 20
print(f"\n🎤 LISTENING FOR {DURATION}s — say 'Hey Jarvis' out loud 3-4 times!\n")

scores = []
peak = 0.0
t0 = time.time()
bar_len = 40
while time.time() - t0 < DURATION:
    s = v.wake_scores()
    if not s:
        continue
    for name, score in s.items():
        score = float(score)
        scores.append(score)
        peak = max(peak, score)
        filled = int(score * bar_len)
        bar = "#" * filled + "." * (bar_len - filled)
        flag = "  ⚡ WAKE!" if score >= config.WAKE_THRESHOLD else ""
        print(f"  {name:24s} [{bar}] {score:.3f}{flag}", flush=True)

print(f"\npeak score: {peak:.3f}   (current threshold: {config.WAKE_THRESHOLD})")
if peak >= config.WAKE_THRESHOLD:
    print("✅ DETECTED — JEV will hear you. Launch with: ./run.sh")
elif peak >= 0.3:
    print(f"⚠️  close but not enough — lower WAKE_THRESHOLD to ~{max(0.3, peak - 0.05):.2f} in jev/config.py")
else:
    print("❌ barely registered. Check: correct mic? loud enough? saying 'Hey Jarvis'?")
