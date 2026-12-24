"""JEV's ears and mouth — real-time edition, v8 (accuracy pass).

  ONE continuous mic stream -> AGC -> three parallel consumers:
    1. wake word detector (lazy-loaded, released during handling)
    2. silero VAD -> speech segments -> whisper worker (real-time STT)
    3. (playback pauses capture briefly so JEV doesn't hear himself)

  v8 accuracy upgrades:
    - PRE-ROLL BUFFER: the ~2.5s of audio BEFORE a segment opens is glued
      onto it, so the first word of a sentence is NEVER clipped again
      (mumbling starts below VAD radar; pre-roll catches the attack)
    - tuned VAD thresholds (open 0.40, hold 0.35) from live-call forensics
    - whisper: temperature=0, sports/news initial prompt, padded VAD edges
    - hard segment cap so a run-on utterance always lands

  listen_stream() yields transcription updates the moment they happen:
    ("partial", "...")
    ("final", "...")
"""
import queue
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd

from . import config

SAMPLES_PER_BLOCK = config.SAMPLE_RATE * config.BLOCK_MS // 1000  # 1280 = 80ms
PREROLL_BLOCKS = 32  # ~2.56s of pre-segment audio kept warm at all times
SEGMENT_CAP_BLOCKS = int(config.MAX_RECORD_S * 1000 / config.BLOCK_MS)


class Voice:
    def __init__(self):
        self._oww = None
        self._whisper = None
        self._whisper_fast = None
        self._piper = None
        self._syn_config = None
        self._vad = None
        self._q: queue.Queue = queue.Queue()
        self._stream = None
        self._last_wake = 0.0
        self._env = 0.01
        self._abort = False  # set by close_mic: kills any active listen_stream
        self._preroll: deque = deque(maxlen=PREROLL_BLOCKS)

    # ---------------- mic ----------------
    def _on_audio(self, indata, frames, t, status):
        if getattr(self, "_muted", False):
            return  # session closed / self-hearing guard: drop everything
        block = indata[:, 0].copy() * config.MIC_GAIN
        rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)) + 1e-9)
        # AGC with noise-floor guard: track envelope ONLY while it's likely
        # speech (above the tracked floor), so gain never rides up on silence.
        floor = getattr(self, "_floor", 0.002)
        if rms > floor * 3:
            self._env = 0.95 * self._env + 0.05 * rms
        else:
            self._env = 0.995 * self._env + 0.005 * rms
            self._floor = 0.98 * floor + 0.02 * rms
        gain = max(min(config.AGC_TARGET / (self._env + 1e-6), config.AGC_MAX_GAIN),
                   config.AGC_MIN_GAIN)
        # SOFT LIMITER: hard-clipped audio makes whisper hallucinate
        # ('thank you, thank you...'); tanh squashes peaks transparently
        block = np.tanh(block * gain).astype(np.float32)
        self._preroll.append(block)  # rolling glue buffer: audio since last consumed point
        self._q.put(block)

    def start_mic(self):
        self._stream = sd.InputStream(
            samplerate=config.SAMPLE_RATE, channels=1,
            dtype="float32", blocksize=SAMPLES_PER_BLOCK, callback=self._on_audio,
        )
        self._stream.start()

    def _get_block(self, timeout=1.0):
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def _drain(self):
        while not self._q.empty():
            self._q.get_nowait()

    # ---------------- wake word ----------------
    def load_wake_word(self):
        from openwakeword.model import Model
        self._oww = Model(wakeword_models=config.OWW_MODELS,
                          inference_framework="onnx")

    def release_wake_word(self):
        """Drop the onnxruntime engine (CTranslate2 collision safety)."""
        self._oww = None
        import gc
        gc.collect()

    @staticmethod
    def _to_int16(block: np.ndarray) -> np.ndarray:
        return (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16)

    def wait_for_wake(self) -> bool:
        """Block until the wake word fires. Lazily (re)loads the model."""
        if self._oww is None:
            self.load_wake_word()
        while True:
            block = self._get_block(timeout=0.5)
            if block is None:
                continue
            now = time.time()
            if now - self._last_wake < config.COOLDOWN_S:
                self._oww.predict(self._to_int16(block))
                continue
            scores = self._oww.predict(self._to_int16(block))
            for name, score in scores.items():
                score = float(score)
                now2 = time.time()
                if score >= 0.08 and now2 - getattr(self, "_last_hint", 0) > 2:
                    self._last_hint = now2
                    print(f"  (wake hint: {name}={score:.2f})", flush=True)
                if score >= config.WAKE_THRESHOLD:
                    self._last_wake = now
                    self._oww.reset()
                    self._drain()
                    return True

    # ---------------- VAD ----------------
    def _load_vad(self):
        if self._vad is not None:
            return
        from openwakeword.vad import VAD
        self._vad = VAD()
        self._vad.reset_states()

    def _forget_vad(self):
        """Reset VAD state so a past call's tail can't poison the next one."""
        if self._vad is not None:
            try:
                self._vad.reset_states()
            except Exception:
                pass

    def _vad_speech(self, blocks: list[np.ndarray]) -> float:
        """Mean speech probability over the given 80ms blocks."""
        self._load_vad()
        pcm = np.concatenate(blocks)
        return float(self._vad.predict(self._to_int16(pcm)))

    # ---------------- background whisper worker ----------------
    def load_stt(self):
        from faster_whisper import WhisperModel
        self._whisper = WhisperModel(config.STT_MODEL, device="cpu",
                                     compute_type="int8")
        # cheap model for throwaway partial transcriptions
        if config.STT_PARTIAL_MODEL != config.STT_MODEL:
            self._whisper_fast = WhisperModel(config.STT_PARTIAL_MODEL,
                                              device="cpu", compute_type="int8")
        else:
            self._whisper_fast = self._whisper

    def _trim(self, audio: np.ndarray) -> np.ndarray:
        idx = np.where(np.abs(audio) > 0.02)[0]
        if len(idx):
            pad = config.SAMPLE_RATE // 5
            return audio[max(0, idx[0] - pad): idx[-1] + pad]
        return audio

    def _stt_worker(self, jobs: queue.Queue, out: queue.Queue):
        while True:
            job = jobs.get()
            if job is None:
                return
            idx, audio = job
            # fractional idx => partial (cheap model); whole idx => final (good model)
            is_partial = not float(idx).is_integer()
            model = self._whisper_fast if is_partial else self._whisper
            try:
                trimmed = self._trim(audio)
                segments, _ = model.transcribe(
                    trimmed, language="en",
                    beam_size=1,  # race winner: beam=1 == beam=5 accuracy, 15% faster
                    # temperature LADDER: on garbled audio whisper retries at
                    # higher temp instead of looping hallucinations
                    # ('thank you, thank you, thank you' — never again)
                    temperature=[0.0, 0.2] if not is_partial else [0.0, 0.2],
                    vad_filter=not is_partial,
                    # generous pad: the internal VAD must NEVER trim the
                    # word-onsets our pipeline pre-roll just preserved
                    vad_parameters={"min_silence_duration_ms": 300,
                                    "speech_pad_ms": 320},
                    initial_prompt=None if is_partial else
                    "Voice commands to an AI assistant: Firefox, Chrome, Spotify, "
                    "terminal, screenshots, volume, brightness, timers, weather, "
                    "sports, reminders, folders, desktop.",
                    condition_on_previous_text=False,
                )
                text = " ".join(s.text for s in segments).strip()
            except Exception:
                text = ""
            out.put((idx, text))

    def listen_stream(self, window_s: float | None = None):
        """VAD-driven streaming listener with pre-roll glue.

        Segments speech by VAD (not fixed silence), transcribes each segment
        in a background worker, yields ("partial", text) as soon as each
        segment lands and ("final", text) when you stop talking.
        """
        window_s = window_s if window_s is not None else config.SESSION_S
        self._abort = False
        self._drain()
        # NOTE: pre-roll is deliberately NOT cleared here — it holds the last
        # ~2.5s of live mic audio, refreshed continuously by the callback.
        # Clearing it would clip the very first word of a call (fast talkers
        # who start speaking the instant the mic opens).
        self._load_vad()

        jobs: queue.Queue = queue.Queue()
        out: queue.Queue = queue.Queue()
        worker = threading.Thread(target=self._stt_worker, args=(jobs, out),
                                  daemon=True)
        worker.start()

        seg: list[np.ndarray] = []        # current speech segment (incl. pre-roll)
        trailing: list[np.ndarray] = []   # silence blocks after speech
        speech_run = 0                    # consecutive VAD-positive blocks
        silence_run = 0
        last_activity = time.time()       # SILENCE-based window: fresh words reset it
        last_partial = ""

        while time.time() - last_activity < window_s and not self._abort:
            block = self._get_block()
            if block is None:
                continue
            p = self._vad_speech([block])
            if p >= config.VAD_HOLD_P:
                last_activity = time.time()  # you're talking: call stays open

            if seg:
                # inside an utterance: keep blocks while VAD says maybe
                if p >= config.VAD_HOLD_P:
                    seg.extend(trailing)   # pause words are still words
                    trailing = []
                    seg.append(block)
                    silence_run = 0
                    # hard cap: never let one utterance run forever
                    if len(seg) >= SEGMENT_CAP_BLOCKS:
                        audio = np.concatenate(seg + trailing)
                        jobs.put((time.time(), audio))
                        seg, trailing, silence_run = [], [], 0
                        idx, text = out.get(timeout=30)
                        self._drain()
                        self._preroll.clear()  # consumed: no bleed into next segment
                        last_partial = ""
                        last_activity = time.time()
                        yield ("final", text) if text else (None, None)
                        continue
                else:
                    silence_run += 1
                    trailing.append(block)
                    if silence_run >= self._silence_blocks():
                        # utterance ended -> dispatch + emit verdict
                        audio = np.concatenate(seg + trailing)
                        jobs.put((time.time(), audio))
                        seg, trailing, speech_run = [], [], 0
                        silence_run = 0
                        idx, text = out.get(timeout=30)
                        self._drain()  # drop audio queued while JEV was answering
                        self._preroll.clear()  # consumed: no bleed into next segment
                        last_partial = ""
                        last_activity = time.time()
                        yield ("final", text) if text else (None, None)
                        continue
            else:
                # idle: decay counter on dips instead of hard reset —
                # real speech has gaps between words
                if p >= config.VAD_OPEN_P:
                    speech_run += 1
                else:
                    speech_run = max(0, speech_run - 1)
                if speech_run >= config.SPEECH_RUN_BLOCKS:
                    # PRE-ROLL GLUE: everything since the last consumed point
                    # (final dispatch / unmute) — mumbled word-onsets that
                    # opened the segment survive, with no cross-utterance bleed.
                    glue = list(self._preroll)
                    if glue and glue[-1] is block:
                        glue.pop()  # callback already queued this block — no double
                    seg = glue + [block]
                    trailing = []
                    silence_run = 0
                    speech_run = 0

            # progressive partial: transcribe what we have mid-utterance
            if seg and len(seg) % 15 == 0:
                snap = np.concatenate(seg)
                jobs.put((time.time() + 1e-6, snap))  # orders after finals
                idx, text = out.get(timeout=30)
                if text and text != last_partial:
                    last_partial = text
                    last_activity = time.time()
                    yield ("partial", text)

        # window closed (or abort): flush a pending segment rather than
        # discarding it — a hang-up should never eat a finished thought
        if seg:
            try:
                audio = np.concatenate(seg + trailing)
                jobs.put((time.time(), audio))
                idx, text = out.get(timeout=15)
                if text:
                    yield ("final", text)
            except Exception:
                pass
        self._preroll.clear()  # flushed or dropped: next listen starts clean
        worker.join(timeout=0.1)

    def _silence_blocks(self) -> int:
        return max(2, int(config.SILENCE_S * 1000 / config.BLOCK_MS))

    # ---------------- classic batch APIs (kept for gates/diagnostics) ----
    def record_command(self, max_s: float | None = None,
                       no_speech_timeout: float = 5.0) -> np.ndarray:
        chunks, silent_run = [], 0
        silent_limit = self._silence_blocks()
        started, got_speech = time.time(), False
        window = max_s if max_s is not None else config.MAX_RECORD_S
        while time.time() - started < window:
            block = self._get_block()
            if block is None:
                continue
            chunks.append(block)
            rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2) + 1e-9))
            if rms > config.SILENCE_RMS:
                got_speech, silent_run = True, 0
            else:
                silent_run += 1
                if got_speech and silent_run >= silent_limit:
                    break
                if not got_speech and time.time() - started > no_speech_timeout:
                    break
        audio = np.concatenate(chunks).astype(np.float32)
        self._drain()
        return audio

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self._whisper.transcribe(
            self._trim(audio), language="en", beam_size=1, vad_filter=False,
            condition_on_previous_text=False,
        )
        return " ".join(s.text for s in segments).strip()

    # ---------------- TTS (piper 1.8 API) ----------------
    def load_tts(self):
        from piper import PiperVoice
        from piper.config import SynthesisConfig
        self._piper = PiperVoice.load(str(config.PIPER_VOICE))
        self._syn_config = SynthesisConfig(length_scale=config.PIPER_LENGTH_SCALE)

    def speak(self, text: str, should_stop=None):
        """Blocking speak with cooperative cancellation (checked between chunks)."""
        if not text:
            return
        self._muted = True  # never hear ourselves
        try:
            out = sd.OutputStream(
                samplerate=self._piper.config.sample_rate,
                channels=1, dtype="int16",
            )
            out.start()
            for chunk in self._piper.synthesize(text, syn_config=self._syn_config):
                if should_stop is not None and should_stop():
                    break
                out.write(chunk.audio_int16_bytes)
            out.stop()
            out.close()
        except Exception as e:
            try:
                from piper.audio_playback import AudioPlayer
                with AudioPlayer(self._piper.config.sample_rate) as player:
                    for chunk in self._piper.synthesize(text):
                        if should_stop is not None and should_stop():
                            break
                        player.play(chunk.audio_int16_bytes)
            except Exception:
                try:
                    import wave
                    with wave.open("/tmp/jev_last.wav", "wb") as w:
                        self._piper.synthesize_wav(text, w)
                except Exception:
                    print(f"  [TTS failed: {e}]", flush=True)
        finally:
            self._muted = False
            # un-mute = clean slate: everything buffered predates JEV's answer
            # and was already transcribed. Prevents pre-answer bleed into the
            # user's next utterance.
            self._preroll.clear()


class Speaker:
    """Non-blocking speech queue with skip/cancel.

    say(text) enqueues; playback happens on a daemon thread and never
    blocks the caller. stop() drops everything queued AND kills the
    sentence currently playing (barge-in).
    """

    def __init__(self, voice: Voice):
        self._v = voice
        self._q: queue.Queue = queue.Queue()
        self._clear = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def say(self, text: str):
        if text:
            self._q.put(text)

    def stop(self):
        """Silence now: drop queue + cancel current sentence."""
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self._clear.set()

    def _loop(self):
        while True:
            text = self._q.get()
            if text is None:
                return
            self._clear.clear()
            self._v.speak(text, should_stop=self._clear.is_set)
