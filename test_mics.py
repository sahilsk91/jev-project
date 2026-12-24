"""Record from BOTH mics at once; see which one hears speech.

Say 'Hey Jarvis, testing testing' a few times during the 8s window.
"""
import os
import sys
import time
import wave

import numpy as np
import sounddevice as sd

sys.path.insert(0, os.path.expanduser("~/jev-project"))
from jev import config  # noqa: E402
from jev.voice import Voice  # noqa: E402

SOURCES = {
    "INTERNAL": "ALC257",    # PortAudio name substring for the laptop mic
    "USB": "USB Audio",      # JieLi USB mic
}

def resolve_device(sub: str) -> int:
    for d in sd.query_devices():
        if sub.lower() in d["name"].lower() and d["max_input_channels"] > 0:
            return d["index"]
    raise RuntimeError(f"no input device matching {sub!r}")

v = Voice()
v.load_stt()
v.load_wake_word()

for label, sub in SOURCES.items():
    dev = resolve_device(sub)
    print(f"\n=================== {label}: {sd.query_devices()[dev]['name']} (idx {dev}) ===================")
    q = []

    def cb(indata, frames, t, status):
        q.append(indata[:, 0].copy())

    with sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1,
                        dtype="float32", blocksize=1600, callback=cb,
                        device=dev):
        print("🎤 8s — say 'Hey Jarvis, testing testing'!")
        t0 = time.time()
        while time.time() - t0 < 8:
            time.sleep(0.2)
            if q:
                b = q[-1]
                rms = float(np.sqrt(np.mean(b.astype(np.float64) ** 2)))
                print(f"  [{time.time()-t0:4.1f}s] level {'#' * int(min(rms*300, 50)):<50} {rms:.4f}", flush=True)

    audio = np.concatenate(q).astype(np.float32)
    wav_path = f"/tmp/mic_{label}.wav"
    with wave.open(wav_path, "wb") as w:
        w.setframerate(config.SAMPLE_RATE)
        w.setnchannels(1)
        w.setsampwidth(2)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())

    text = v.transcribe(audio)
    peak = 0.0
    for s in v._oww.predict_clip((np.clip(audio, -1, 1) * 32767).astype(np.int16)):
        peak = max(peak, float(list(s.values())[0]))
    print(f"  ▸ whisper: {text!r}")
    print(f"  ▸ hey_jarvis peak: {peak:.3f}")

print("\n=== summary ===")
for label in SOURCES:
    print(f"  {label}: /tmp/mic_{label}.wav")
