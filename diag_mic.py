"""Mic diagnostic: records 8s, shows live level, transcribes, scores wake word.

Say 'Hey Jarvis' once, then 'Hey JEV' once, during the recording.
"""
import os
import subprocess
import sys
import time
import wave

import numpy as np

sys.path.insert(0, os.path.expanduser("~/jev-project"))

print("=== audio sources (pactl) ===")
subprocess.run(["pactl", "list", "short", "sources"])

from jev import config  # noqa: E402
from jev.voice import Voice  # noqa: E402

v = Voice()
v.load_stt()
v.load_wake_word()
v.start_mic()

DUR = 8
print(f"\n🎤 RECORDING {DUR}s — say 'Hey Jarvis', then 'Hey JEV'!\n")

chunks = []
t0 = time.time()
while time.time() - t0 < DUR:
    block = v._get_block()
    if block is None:
        continue
    chunks.append(block)
    rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
    bar = "#" * int(min(rms * 400, 50))
    print(f"  level [{bar:<50}] {rms:.4f}", flush=True)

audio = np.concatenate(chunks).astype(np.float32)
with wave.open("/tmp/diag.wav", "wb") as w:
    w.setframerate(config.SAMPLE_RATE)
    w.setnchannels(1)
    w.setsampwidth(2)
    w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())

print("\n=== whisper heard ===")
text = v.transcribe(audio)
print(f"  {text!r}")

print("\n=== wake score over the clip ===")
scores = v._oww.predict_clip((np.clip(audio, -1, 1) * 32767).astype(np.int16))
peak = max(float(list(s.values())[0]) for s in scores)
print(f"  peak hey_jarvis score: {peak:.3f} (threshold {config.WAKE_THRESHOLD})")

print("\n=== verdict ===")
max_rms = float(np.sqrt(np.mean((audio**2))))
if max_rms < 0.002:
    print("❌ MIC GETS ~NOTHING. Wrong default source or muted. Fix routing:")
    print("   pactl list short sources   # find your real mic")
    print("   pactl set-default-source <NAME>")
elif not text:
    print("⚠️  mic has signal but whisper heard nothing — mic may be very quiet")
elif "jarvis" in text.lower() or "jervis" in text.lower():
    print("✅ mic works and 'jarvis' is heard — wake model should fire on this")
elif "jev" in text.lower():
    print("⚠️  you're saying 'JEV' — the wake model only knows 'Hey Jarvis'.")
    print("   Either say 'Hey Jarvis', or I'll build a whisper-based custom wake for 'hey jev'.")
else:
    print(f"mic works; heard {text!r}. If that included 'hey jev', say so and I'll wire a custom wake word.")
