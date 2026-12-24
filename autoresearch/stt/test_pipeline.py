"""E2E pipeline test: corpus clips -> Voice (VAD+AGC+preroll) -> finals -> WER.

Simulates the mic by feeding float32 blocks into the Voice queue at real
time rate, exactly as _on_audio would after AGC. The AGC is bypassed by
scaling clips to a realistic speech RMS (0.08) first.
"""
import json
import os
import queue
import sys
import time
from pathlib import Path

import numpy as np

PROJ = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJ))
sys.path.insert(0, str(PROJ / "autoresearch" / "stt"))

from eval_lib import DEGRADES, wer  # noqa: E402
from jev import config  # noqa: E402
from jev.voice import Voice  # noqa: E402

v = Voice()
v.load_stt()
v._load_vad()

corpus, man = {}, {}
for kf in sorted((PROJ / "autoresearch" / "stt" / "corpus").glob("p*.npy")):
    key = kf.stem
    corpus[key] = np.load(kf)
man = json.loads((PROJ / "autoresearch" / "stt" / "corpus" / "manifest.json").read_text())

BLOCKS = config.SAMPLE_RATE * config.BLOCK_MS // 1000

# simulate a mic that was already open before the first clip: pre-roll warm
v._preroll.extend([np.zeros(BLOCKS, dtype=np.float32)] * 8)

total_w = total_err = 0
lat_sum = 0.0
fails = []

# The listen_stream consumes from v._q; feed blocks and collect finals.
# We run one clip at a time: fill queue -> read finals with a timeout.
for key, clean in corpus.items():
    for dk in ("clean", "quiet", "noisy", "hot"):
        audio = DEGRADES[dk](clean)
        # normalize to realistic speech RMS as AGC would
        rms = float(np.sqrt(np.mean(audio ** 2)) + 1e-9)
        audio = audio * (0.08 / rms) if rms > 1e-4 else audio
        audio = np.clip(audio, -1.0, 1.0)

        v._drain()
        v._forget_vad()

        # feed in 80ms blocks: short lead pad, 1.2s tail so the segment can
        # close NATURALLY (0.8s silence rule) instead of relying on abort-flush
        pad = np.zeros(BLOCKS * 3, dtype=np.float32)
        tail = np.zeros(BLOCKS * 15, dtype=np.float32)
        stream = np.concatenate([pad, audio, tail])
        finals = []
        t0 = time.time()
        gen = v.listen_stream(window_s=25)
        # feed audio in a thread while the generator consumes
        import threading

        def feeder():
            # feed at REAL-TIME cadence (like a mic) so the generator's
            # startup _drain() can't eat the clip; mimic _on_audio by
            # filling the pre-roll buffer alongside the queue
            for i in range(0, len(stream) - BLOCKS + 1, BLOCKS):
                blk = stream[i:i + BLOCKS]
                v._preroll.append(blk)
                v._q.put(blk)
                time.sleep(config.BLOCK_MS / 1000)
            time.sleep(1.0)  # segment has already closed naturally by now
            v._abort = True  # end this clip's listen window

        th = threading.Thread(target=feeder, daemon=True)
        th.start()
        try:
            for kind, text in gen:
                if kind == "final" and text:
                    finals.append(text)
        except Exception:
            pass
        dt = time.time() - t0
        lat_sum += dt

        hyp = " ".join(finals).strip()
        ref = man[key]
        e = wer(ref, hyp)
        total_w += len(ref.split())
        total_err += e * len(ref.split())
        if e > 0.3:
            fails.append((key, dk, round(e, 2), ref, hyp[:60]))

n = len(corpus) * 4
print(f"\nE2E pipeline WER: {total_err / max(total_w, 1):.3f} "
      f"over {n} clips, avg wall {lat_sum/n:.1f}s/clip")
print("worst offenders (WER>0.3):")
for f in fails[:8]:
    print("  ", f)
