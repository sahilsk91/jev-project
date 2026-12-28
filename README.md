# JEV 8.0: The Harness

A voice-controlled assistant for Linux. Press a button, talk like a human, she does the work.

The design rule is that she is deaf unless you press the button. No always-on microphone daemon, no wake word guessing in the background. If the overlay is closed, nothing is listening.

```
┌──────────────────────────────────────────────────────────┐
│  🎤 BUTTON  →  full-screen call overlay                  │
│     you talk naturally (interrupt anytime)               │
│                                                          │
│  EARS      silero VAD + pre-roll buffer (no clipped      │
│            first words) + whisper small.en, streamed     │
│            word-by-word WHILE you speak                  │
│  BRAIN     NVIDIA NIM llama-3.2-11b (warm, 1s) +         │
│            gpt-oss-20b fallback race + capability        │
│            manifest + YOUR memory injected               │
│  INSTINCT  jev-mcp bridge → calibrated P(destructive)    │
│            gate before any risky command                 │
│  HANDS     20+ instant skills + shell harness +          │
│            multi-step plans + timers that fire           │
│  MEMORY    memory.json — tell her things once, she       │
│            knows them forever                            │
│                                                          │
│  Esc / "bye"  →  mic is HARD-MUTED. She hears nothing.   │
└──────────────────────────────────────────────────────────┘
```

## Launch (the button)
```bash
~/jev-project/launch_overlay.sh
```
Small draggable **🎤 JEV** button, bottom-right of your screen. Click → call
overlay → talk. Esc / ✕ / say "bye" → total silence until you click again.
(App-menu entry installed: **JEV**.)

## What she can do right now
| Say this | What happens |
|---|---|
| "make a folder called work on the desktop and set a timer for 10 minutes" | multi-step plan, 0.8s |
| "remember my sister's name is diya" | stored forever, injected into every future answer |
| "in how many days is the next FIFA World Cup" | real web search (Wikipedia API, keyless) + grounded answer |
| "what's the weather" | instant, wttr.in, your city from config |
| "record my screen for 30 seconds" | ffmpeg recording → Pictures/Screenshots |
| "take a screenshot" | saved + clipboard, instant |
| "volume 30" / "mute" / "brightness 20" | instant reflexes, zero network |
| "next song" / "pause the music" | playerctl media keys |
| "minimize all windows" | xdotool show-desktop |
| "delete the test folder on my desktop" | System-1 instinct judges it → asks you to say "confirm" out loud |
| "set a timer for 5 minutes" | fires a REAL alarm (notification + chime) even mid-conversation |
| "Sahil, remember my exams start Monday" | name-stripped, stored instantly |

## The stack
| Part | Tech | Local? |
|---|---|---|
| Ears | faster-whisper `small.en` + silero VAD + pre-roll buffer | 100% |
| Mouth | Piper TTS (`amy`, 0.85 speed) | 100% |
| Brain | NVIDIA NIM `llama-3.2-11b` + `gpt-oss-20b` race, keepalive-warmed | API |
| Instinct | `~/.config/jev-mcp/server.mjs` (jev_decide, calibrated probabilities) | 100% |
| Memory | `jev/memory.json` | 100% |
| Search | Wikipedia API → DDG-lite fallback (both keyless) | — |

## Latency receipts (measured)
| Turn | Time |
|---|---|
| Memory / reflexes | **0.00s** |
| Multi-step plan | **0.77s** |
| Grounded web fact | **~6–8s** (search 2s + brain 5s, hard-capped) |
| First sentence of chat reply | streamed while brain still generating |

## Memory
```bash
cat ~/jev-project/jev/memory.json        # everything she knows about you
rm ~/jev-project/jev/memory.json         # lobotomy (she'll rebuild it)
```
Tell her: *"remember that I prefer Firefox"* / *"my name is Sahil"* /
*"call me boss"*, or just talk; the brain appends `MEMORY:` lines when you
state something personal.

## Tuning
Everything lives in `~/jev-project/jev/config.py`:
- `WEATHER_CITY`, put your city there
- `VAD_OPEN_P` (0.40) / `SILENCE_S` (0.8), ear sensitivity
- `OWNER_NAME`, what she calls you
- `TTS_ON_ACTIONS`, whether she narrates every action

## Tests
```bash
python test_harness.py    # reflexes, timers, memory, gates, plan parsing
python test_agent8.py     # full turns: memory → plan → reflex → search
```

## One-time setup (already done on this machine)
```bash
conda activate jev && pip install -r requirements.txt
echo 'NVIDIA_API_KEY=nvapi-xxxx' > ~/.jev_keys   # keep this out of the repo
./download_models.sh
```

## Honest limits

The brain is an API call, so latency depends on NVIDIA NIM being warm and reachable. Local STT and TTS work offline, but the fallback model and the 63 MB Piper voice are intentionally not committed here. Run `download_models.sh` on the machine that will speak.

`jev/memory.json` is plain text and stores whatever personal facts you tell her. The destructive-command gate asks for a spoken confirmation, but it is a probability score rather than a sandbox. Do not give her credentials or let her loose on a directory you cannot afford to lose.

The old always-on `jev-agent` systemd service is disabled. JEV is deaf unless you press the button. That is the point.
