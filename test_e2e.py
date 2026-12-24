"""End-to-end JEV test: wake -> listen -> brain -> speak.

Say 'Hey Jarvis' then: 'what is the capital of France'
"""
import os
import sys
import time

sys.path.insert(0, os.path.expanduser("~/jev-project"))

from jev import brain, config, skills  # noqa: E402
from jev.voice import Voice  # noqa: E402

v = Voice()
print("loading stack...")
v.load_tts()
v.load_stt()
v.load_wake_word()
v.start_mic()
print(f"\n🎤 SAY 'HEY JARVIS' NOW (waiting up to 15s)...\n")

t0 = time.time()
woke = False
while time.time() - t0 < 15:
    s = v.wake_scores()
    if s:
        score = max(float(x) for x in s.values())
        if int((time.time() - t0) * 4) % 4 == 0:  # ~1/sec progress
            print(f"  ...score {score:.3f}", flush=True)
        if score >= config.WAKE_THRESHOLD:
            woke = True
            break

if not woke:
    print("\n❌ WAKE NOT DETECTED in 15s. Try calibrate_wake.py and raise MIC_GAIN.")
    sys.exit(1)

print("\n⚡ WAKE DETECTED! Speak your command...")
audio = v.record_command()
text = v.transcribe(audio)
print(f"  heard: {text!r}")

if not text:
    print("❌ nothing transcribed")
    sys.exit(1)

reflex = skills.quick(text.lower())
if reflex:
    reply = reflex
    print(f"  (reflex) {reply}")
else:
    raw = brain.ask(text)
    reply, cmd = brain.parse_action(raw)
    if cmd:
        skills.run_shell(cmd)
    print(f"  brain: {reply!r}")

v.speak(skills.clean_for_tts(reply))
print("\n✅ E2E COMPLETE — JEV heard, thought, and spoke.")
