"""Offline smoke test: TTS synth -> STT round-trip -> wake word -> imports."""
import sys
import wave

import numpy as np

sys.path.insert(0, ".")

print("1. config imports...", flush=True)
from jev import config  # noqa: E402
from jev.voice import Voice  # noqa: E402
from jev.brain import parse_action  # noqa: E402
from jev import skills  # noqa: E402

v = Voice()

print("2. piper load...", flush=True)
v.load_tts()

print("3. piper synth -> wav...", flush=True)
with wave.open("/tmp/jev_tts_test.wav", "wb") as w:
    v._piper.synthesize_wav("JEV online. All systems nominal.", w)
print("   wrote /tmp/jev_tts_test.wav", flush=True)

print("4. faster-whisper load (downloads weights first run)...", flush=True)
v.load_stt()

with wave.open("/tmp/jev_tts_test.wav") as r:
    audio = np.frombuffer(r.readframes(r.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

print("5. transcribe round-trip...", flush=True)
heard = v.transcribe(audio)
print(f"   heard: {heard!r}", flush=True)

print("6. openwakeword load + zero-input predict...", flush=True)
v.load_wake_word()
scores = v._oww.predict(np.zeros(1280, dtype=np.int16))
print(f"   scores: { {k: round(float(s), 3) for k, s in scores.items()} }", flush=True)

print("7. brain.parse_action...", flush=True)
say, cmd = parse_action('{"say": "Opening Chrome.", "cmd": "xdg-open https://google.com"}')
assert say == "Opening Chrome." and cmd and "google" in cmd, (say, cmd)
print(f"   say={say!r} cmd={cmd!r}", flush=True)

print("8. skills.clean_for_tts...", flush=True)
clean = skills.clean_for_tts("**Hello** `world` — visit https://x.com\nand `rm -rf /` ```code```")
print(f"   clean={clean!r}", flush=True)

print("9. mic devices:", flush=True)
import sounddevice as sd  # noqa: E402

print(sd.query_devices(), flush=True)

assert "nominal" in heard.lower() or "online" in heard.lower(), f"round trip failed: {heard!r}"
print("ALL_OK", flush=True)
