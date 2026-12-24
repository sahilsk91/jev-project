"""JEV configuration — edit this file to tune the agent."""
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent
HOME = Path.home()

# ---------- Owner (real-life Jarvis knows who he serves) ----------
OWNER_NAME = os.environ.get("JEV_OWNER_NAME", "Sahil")

# Personality: "classic" = dry butler, "witty" = firecracker with loyalty
PERSONALITY = "witty"
PERSONALITY_TEMP = 0.5  # higher = more colorful phrasing (0.2 = literal)

# ---------- Brain (NVIDIA NIM) ----------
NVIDIA_API_KEY = os.environ.get("NVIDIA_API_KEY", "")
# Bake-off winner (autoresearch/brain/bakeoff.tsv): mistral-nemotron —
# 0.4s warm, valid JSON, emits real multi-step plans.
NIM_MODEL = "mistralai/mistral-nemotron"
# Measured on this account (Sep 2026): gpt-oss-20b times out (75s+), the
# nemotron-30b pair 404s, so the chain is: llama-11b (proven) then
# nemotron-3-ultra-550b (2-10s, sharp) — each bounded by the race deadline.
NIM_FALLBACK_MODELS = [
    "meta/llama-3.2-11b-vision-instruct",
    "nvidia/nemotron-3-ultra-550b-a55b",
]
NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NIM_TIMEOUT = 40  # generous: cold starts can be slow
MAX_HISTORY = 14  # conversation turns sent to the brain

# ---------- Voice: the ears ----------
STT_MODEL = "small.en"  # tiny.en hallucinates on real speech; small is accurate
STT_PARTIAL_MODEL = "tiny.en"  # cheap model for mid-sentence partials only
SAMPLE_RATE = 16_000
BLOCK_MS = 80  # 80ms = 1280 samples = exactly one openWakeWord frame
MIC_GAIN = 1.0  # base gain (hardware is at 40% — keep software gentle)
AGC_TARGET = 0.08  # AGC normalizes speech to this RMS
AGC_MAX_GAIN = 2.0  # hard cap: never amplify the noise floor into clipping
AGC_MIN_GAIN = 0.15  # allow real attenuation: hot mics must NOT clip

# Wake word: community "hey jarvis" model — trigger phrase is "Hey Jarvis"
# (explicit path, since we ship the .onnx in jev/models/)
OWW_MODELS = [str(BASE / "models" / "hey_jarvis_v0.1.onnx")]
WAKE_THRESHOLD = 0.35  # lower (0.25) if it misses you; raise (0.6) if false triggers
COOLDOWN_S = 2.0  # ignore double-triggers

# Segmenting (tuned from live-call forensics on Sahil's mic):
VAD_OPEN_P = 0.40    # speech probability to OPEN a segment (was 0.5 — missed mumbles)
VAD_HOLD_P = 0.35    # keep the segment open while above this
SPEECH_RUN_BLOCKS = 2  # consecutive open frames (~160ms) to start a segment
SILENCE_S = 0.8      # VAD: silence this long ends one spoken utterance
MAX_RECORD_S = 14    # absolute cap on one utterance
SESSION_S = 180      # session ends after this much TOTAL silence (not call time)
CALL_ACTIVE_S = 240  # during her turn: sit out this long before calling it silence

# ---------- Speed tuning ----------
KEEPALIVE_S = 240  # ping the brain this often so its server stays warm
BRAIN_FAST_WAIT = 6.0  # how long to wait for the fast brain before fallback joins
STALL_WAIT_S = 5.0  # no first sentence by then -> rescue path

# ---------- TTS (Piper) ----------
PIPER_VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/amy/medium/en_US-amy-medium.onnx"
PIPER_VOICE = BASE / "models" / "en_US-amy-medium.onnx"
PIPER_JSON = BASE / "models" / "en_US-amy-medium.onnx.json"
PIPER_LENGTH_SCALE = 0.85  # <1.0 = faster, more energetic speech

# ---------- Harness (skills) ----------
TERMINAL = "x-terminal-emulator"  # what 'open terminal' launches
EDITOR = "xdg-open"  # fallback opener for files
SCREENSHOT_DIR = HOME / "Pictures" / "Screenshots"
TIMERS_FILE = BASE / "timers.json"
WEATHER_CITY = "Mumbai"  # fallback for 'what's the weather' — put your city here
TTS_ENABLED = True       # master TTS switch (spoken confirmations)
TTS_ON_ACTIONS = True    # speak confirmations after actions

# ---------- System-1 instincts (jev-mcp bridge) ----------
# The bridge (~/.config/jev-mcp/server.mjs) is a free local MCP server that
# classifies yes/no judgments with calibrated probabilities. Used for:
#   safety gate on shell commands (chatter filter is OFF in calls: trust).
JEVD_ENABLED = True
JEVD_BRIDGE = Path.home() / ".config" / "jev-mcp" / "server.mjs"
JEVD_TIMEOUT = 8.0
JEVD_DESTRUCTIVE_CONFIRM = 0.6  # P(destroy) above this -> JEV asks for confirmation

# ---------- Memory (persistent — this is what makes her KNOW you) ----------
MEMORY_FILE = BASE / "memory.json"
MEMORY_MAX_FACTS = 200
MEMORY_TRIGGERS = ("remember", "my name is", "call me", "i like", "i prefer",
                   "i hate", "i love", "don't", "my ", "i'm ", "i am ")

# ---------- Misc ----------
NOTIFY = True  # desktop notifications for actions
NARRATE = True  # JEV talks through what he's doing, Jarvis-style
LOG_FILE = BASE / "jev.log"
