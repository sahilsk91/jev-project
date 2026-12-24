"""Score the two parec recordings: RMS, whisper text, wake peak."""
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.expanduser("~/jev-project"))
from jev.voice import Voice  # noqa: E402

v = Voice()
v.load_stt()
v.load_wake_word()

for label in ["INTERNAL", "USB"]:
    raw = open(f"/tmp/mic_{label}.raw", "rb").read()
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    sr = 16000
    # trim to actual 8s (parec may pad)
    audio = audio[: sr * 8]
    rms = float(np.sqrt(np.mean(audio**2)))
    text = v.transcribe(audio)
    peak = 0.0
    for s in v._oww.predict_clip((np.clip(audio, -1, 1) * 32767).astype(np.int16)):
        peak = max(peak, float(list(s.values())[0]))
    print(f"\n=== {label} ===")
    print(f"  rms: {rms:.4f}")
    print(f"  whisper: {text!r}")
    print(f"  wake peak: {peak:.3f}")
