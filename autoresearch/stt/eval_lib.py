"""STT eval lab: Piper-synthesized corpus + mic-realistic degradation + WER.

The autoresearch metric: word error rate (WER) over the corpus.
Lower is better. Every variant is scored with the SAME audio, SAME seed.
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

PROJ = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJ))

SAMPLE_RATE = 16000
CORPUS_DIR = PROJ / "autoresearch" / "stt" / "corpus"

PHRASES = [
    "in how many days is the next FIFA World Cup",
    "who invented the telephone",
    "what time is it",
    "take a screenshot",
    "make a folder called projects on the desktop",
    "remember that my exams start on Monday",
    "what's the weather in Mumbai",
    "open firefox and set a timer for five minutes",
    "who won the last champions league final",
    "volume thirty",
    "delete the test folder on my desktop",
    "what do you know about me",
    "how much disk space is free",
    "hey Jarvis what time is it",
]

DEGRADES = {
    "clean": lambda a: a,
    "quiet": lambda a: a * 0.25,                      # mumbling across the room
    "noisy": lambda a: a * 0.4 + _noise(a, 0.01),     # fan hiss + quiet speech
    "hot":   lambda a: np.clip(a * 1.8, -1.0, 1.0),   # gain pushed into soft clip
}


def _noise(a, amp):
    rng = np.random.default_rng(7)
    return rng.normal(0, amp, len(a)).astype(np.float32)


def build_corpus():
    """Synthesize each phrase with Piper, save clean float32 .npy per phrase."""
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    from piper import PiperVoice
    v = PiperVoice.load(str(PROJ / "jev" / "models" / "en_US-amy-medium.onnx"))
    manifest = {}
    for i, phrase in enumerate(PHRASES):
        chunks = []
        for ch in v.synthesize(phrase):
            chunks.append(np.frombuffer(ch.audio_int16_bytes, dtype=np.int16))
        pcm = np.concatenate(chunks).astype(np.float32) / 32767.0
        np.save(CORPUS_DIR / f"p{i:02d}.npy", pcm)
        manifest[f"p{i:02d}"] = phrase
    (CORPUS_DIR / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"corpus: {len(manifest)} phrases synthesized")


def load_corpus():
    man = json.loads((CORPUS_DIR / "manifest.json").read_text())
    return {k: np.load(CORPUS_DIR / f"{k}.npy") for k in man}, man


def apply_degrade(audio, kind):
    return DEGRADES[kind](audio).astype(np.float32)


def wer(ref: str, hyp: str) -> float:
    """Word error rate: edit distance over word tokens."""
    rw, hw = ref.lower().translate(str.maketrans("", "", ",.!?")).split(), \
        hyp.lower().translate(str.maketrans("", "", ",.!?")).split()
    if not rw:
        return 0.0 if not hw else 1.0
    prev = list(range(len(hw) + 1))
    for i, r in enumerate(rw, 1):
        cur = [i] + [0] * len(hw)
        for j, h in enumerate(hw, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (r != h))
        prev = cur
    return prev[-1] / len(rw)


def run_variant(stt_model: str, beam: int, use_prompt: bool,
                models: dict) -> dict:
    """Score one whisper config over the whole degraded corpus."""
    from faster_whisper import WhisperModel
    wm = WhisperModel(stt_model, device="cpu", compute_type="int8")
    prompt = ("Voice commands to an AI assistant: apps, volume, timers, weather, "
              "sports, reminders, screenshots.") if use_prompt else None
    corpus, man = load_corpus()
    total_w, total_err, t_transcribe = 0, 0, 0.0
    details = []
    for key, clean in corpus.items():
        for dk, fn in DEGRADES.items():
            audio = fn(clean)
            t0 = time.time()
            segs, _ = wm.transcribe(
                audio, language="en", beam_size=beam,
                temperature=0.0, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300,
                                "speech_pad_ms": 120},
                initial_prompt=prompt,
                condition_on_previous_text=False,
            )
            text = " ".join(s.text for s in segs).strip()
            t_transcribe += time.time() - t0
            e = wer(man[key], text)
            total_w += len(man[key].split())
            total_err += e * len(man[key].split())
            details.append((key, dk, round(e, 2), text[:50]))
    n = len(corpus) * len(DEGRADES)
    return {
        "model": stt_model, "beam": beam, "prompt": use_prompt,
        "wer": round(total_err / max(total_w, 1), 4),
        "avg_latency_s": round(t_transcribe / n, 2),
        "details": details,
    }


if __name__ == "__main__":
    if "--build" in sys.argv:
        build_corpus()
