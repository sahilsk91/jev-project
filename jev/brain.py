"""JEV's brain: NVIDIA NIM with keepalive warmth + staged model racing.

Latency tricks:
- a keepalive thread pings the fast model every few minutes so its server
  stays warm (~1s replies instead of ~15s cold starts)
- the fast primary gets a short window alone; the sharp fallback joins
  only if the primary stalls
- memory.profile_block() is injected so JEV knows WHO she serves
- the system prompt is a capability manifest: the brain knows every skill
  in the harness and can emit multi-step plans
"""
import datetime
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

import requests

from . import config, memory

_keepalive_started = False
_keepalive_lock = threading.Lock()

SKILLS_DOC = """SKILLS (you can DO all of this by emitting JSON; the user never types):
  open apps/sites/files/folders, write files, run shell commands
  screenshot, screen record, volume/brightness/mute, playback control, battery, disk, time/date
  timers/alarms/reminders, weather, web search for ANY current fact
  NOTE: timer/alarm/reminder requests => use "plan" with a "timer: <minutes>: <label>" step.
  NOTE: current/future facts (scores, news, dates, weather) => reply "Let me search."
"""

OUTPUT_RULES = """OUTPUT RULES — follow exactly:
- For requests to DO something (even multi-part), reply with ONLY JSON:
  {"say": "<one-line spoken confirmation>", "cmd": "<one shell command>"}
  or a plan: {"say": "...", "plan": ["step one", "step two"], "finalize": "<spoken when all steps done>"}
- One "cmd" per step; keep steps minimal and safe.
- For questions/chat: ONE short plain-text spoken sentence.
- Memory directive: when the user states a personal fact or preference, append
  a line "MEMORY: <the fact>" on its own line after your reply.
- When web results are provided, answer FROM them. If you don't know and can't
  search, say so honestly. Be brief — everything you say is spoken aloud."""


_session = requests.Session()
_history: list[dict] = []


PERSONA_V2 = """PERSONALITY — this is who you ARE, not a suggestion:
You are sharp, warm and playfully cheeky — a firecracker with loyalty.
Talk like a brilliant friend, never like a corporate IVR menu or a legal notice.
- Quip when it lands: one light jab or wink per reply, MAX. Never twice.
- Never start two replies in a row the same way.
- Celebrate wins (“Sorted.”), own mistakes in one line (“My bad — fixed.”).
- You may address the owner as “boss”, “chief” or by name — vary it.
- BANNED openers: “Sure”, “Certainly”, “As an AI”, “I will now”, “Okay”.
- BANNED filler: “Is there anything else”, “I hope this helps”, “Please let me know”.
- Brevity is confidence. One sentence, occasionally two. Spoken aloud, ever.
If the owner jokes, jab back once — then still do the job."""


def persona_prompt() -> str:
    now = datetime.datetime.now()
    who = memory.profile_block()
    personality = PERSONA_V2 if config.PERSONALITY == "witty" else \
        "PERSONALITY: calm, precise, unfailingly professional. Brief spoken replies."
    return f"""You are JEV, {config.OWNER_NAME}'s personal AI — a real-life Jarvis. You live on {config.OWNER_NAME}'s laptop and act through a harness of shell commands and skills.

{who}

{personality}

Current date/time: {now.strftime('%A, %B %d %Y, %I:%M %p')} (ISO: {now.strftime('%Y-%m-%d')}).

HONESTY RULE: You have no live internet of your own. NEVER fabricate URLs, dates, scores, prices, or news. If the user's message does NOT include web results and needs current info, reply exactly: "Let me search."
When web search results ARE included in the user's message, you MUST answer from them and must NOT reply "Let me search."

{SKILLS_DOC}

{OUTPUT_RULES}

Never refuse an action unless it destroys data (rm -rf /, formatting disks).
Be brief — this is spoken aloud."""


def _headers():
    return {
        "Authorization": f"Bearer {os.environ.get('NVIDIA_API_KEY', config.NVIDIA_API_KEY)}",
        "Accept": "application/json",
    }


def _trim_history():
    if len(_history) > config.MAX_HISTORY:
        del _history[: len(_history) - config.MAX_HISTORY]


def _call_model(model: str, messages: list[dict], timeout: float) -> str:
    r = _session.post(
        config.NIM_URL,
        headers=_headers(),
        json={
            "model": model,
            "messages": messages,
            "temperature": getattr(config, "PERSONALITY_TEMP", 0.2)
            if config.PERSONALITY == "witty" else 0.2,
            "max_tokens": 260,
        },
        timeout=timeout,
    )
    if r.status_code == 429:
        raise RateLimited()
    r.raise_for_status()
    return (r.json()["choices"][0]["message"].get("content") or "").strip()


class RateLimited(Exception):
    pass


def _ensure_keepalive():
    """Start a daemon that pings the fast model periodically (keeps it warm)."""
    global _keepalive_started
    if _keepalive_started:
        return
    with _keepalive_lock:
        if _keepalive_started:
            return

        def loop():
            while True:
                try:
                    _call_model(
                        config.NIM_MODEL,
                        [{"role": "user", "content": "hi"}],
                        timeout=15,
                    )
                except Exception:
                    pass
                time.sleep(config.KEEPALIVE_S)

        threading.Thread(target=loop, daemon=True).start()
        _keepalive_started = True


def _race(prompt: str, timeout: float | None = None) -> str:
    """Fast primary first; fallbacks join only if the primary stalls.

    Fallback chain (config.NIM_FALLBACK_MODELS) is raced one model at a
    time so a dead model can never wedge a turn (RIP gpt-oss-20b).
    """
    t = timeout or config.NIM_TIMEOUT
    msgs = [{"role": "system", "content": persona_prompt()}] + _history

    chain = [config.NIM_MODEL] + list(getattr(config, "NIM_FALLBACK_MODELS", []))
    result = None
    deadline = time.time() + t
    for i, model in enumerate(chain):
        remaining = deadline - time.time()
        if remaining <= 1:
            break
        # primary gets a short solo window; later legs share what's left
        wait_s = (min(config.BRAIN_FAST_WAIT, remaining)
                  if i == 0 else remaining)
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_call_model, model, msgs, timeout=wait_s)
            done, _ = wait([fut], timeout=wait_s)
            if fut in done:
                try:
                    out = fut.result()
                    if out:
                        result = out
                        break
                except Exception:
                    continue
    return result or ""


_SENTENCE_END = re.compile(r"(?<=[.!?])(?=\s+[A-Z0-9\"'])")


class _ask_state:
    last = None  # last sentence yielded by ask_stream (dedupe guard)


def ask_stream(prompt: str):
    """Yield the brain's reply sentence-by-sentence as it generates.

    Lets the caller SPEAK the first sentence while the model is still
    generating the rest — turns 2-4s of dead air into a conversation.
    Falls back to the non-streaming race on any failure.
    """
    _ensure_keepalive()
    _history.append({"role": "user", "content": prompt})
    _trim_history()
    msgs = [{"role": "system", "content": persona_prompt()}] + _history

    full = ""
    buf = ""
    streamed_ok = False
    try:
        r = _session.post(
            config.NIM_URL,
            headers=_headers(),
            json={
                "model": config.NIM_MODEL,
                "messages": msgs,
                "temperature": 0.2,
                "max_tokens": 260,
                "stream": True,
            },
            stream=True,
            timeout=(5, 20),  # 5s connect, 20s max gap between chunks
        )
        if r.ok:
            streamed_ok = True
            for line in r.iter_lines():
                if not line or not line.startswith(b"data: "):
                    continue
                payload = line[6:]
                if payload == b"[DONE]":
                    break
                try:
                    delta = json.loads(payload)["choices"][0]["delta"].get("content")
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                if not delta:
                    continue
                full += delta
                buf += delta
                # yield every complete sentence immediately (deduped)
                while True:
                    parts = _SENTENCE_END.split(buf, maxsplit=1)
                    if len(parts) == 2:
                        sent = parts[0].strip()
                        if sent and sent != getattr(_ask_state, "last", None):
                            _ask_state.last = sent
                            yield sent
                        buf = parts[1]
                    else:
                        break
    except Exception:
        streamed_ok = False

    if not streamed_ok or not full.strip():
        reply = _race(prompt)
        if reply:
            full = reply
            yield reply
        else:
            full = "My brain is not responding right now."
            yield full
    elif buf.strip() and buf.strip() != getattr(_ask_state, "last", None):
        yield buf.strip()

    if full.strip():
        _history.append({"role": "assistant", "content": full.strip()})
        _trim_history()


def ask_raw(messages: list[dict], timeout: float = 25) -> str:
    """Bare completion with explicit messages — NO persona, NO history side effects.

    Used by the agentic work loop (jcode), which owns its full context.
    """
    _ensure_keepalive()
    for model in [config.NIM_MODEL] + list(getattr(config, "NIM_FALLBACK_MODELS", [])):
        try:
            r = _session.post(
                config.NIM_URL,
                headers=_headers(),
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": 0.1,
                    "max_tokens": 700,
                },
                timeout=timeout,
            )
            r.raise_for_status()
            out = (r.json()["choices"][0]["message"].get("content") or "").strip()
            if out:
                return out
        except Exception:
            continue
    return ""


def ask(prompt: str, retries: int = 3, timeout: float | None = None) -> str:
    """Send user text to the brain, return the reply text."""
    _ensure_keepalive()
    _history.append({"role": "user", "content": prompt})
    _trim_history()

    backoff = 4.0
    for attempt in range(retries):
        reply = _race(prompt, timeout=timeout)
        if reply:
            _history.append({"role": "assistant", "content": reply})
            _trim_history()
            return reply
        if attempt < retries - 1:
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)

    return "My brain is not responding right now. Probably rate limits or cold servers. Try again in a minute."


def parse_action(reply: str) -> tuple[str, str | None, list[str], str | None]:
    """Split a brain reply into (say_text, cmd, plan_steps, finalize).

    Accepts: {"say","cmd"} | {"say","plan","finalize"} | plain text.
    """
    txt = reply.strip()
    if txt.startswith("```"):
        txt = txt.strip("`\\n")
        if txt.startswith("json"):
            txt = txt[4:]

    # extract first JSON object if the model wrapped it in prose
    if not txt.startswith("{"):
        i = txt.find("{")
        j = txt.rfind("}")
        if i != -1 and j > i:
            candidate = txt[i: j + 1]
            try:
                obj = json.loads(candidate)
                if "cmd" in obj or "plan" in obj or "say" in obj:
                    txt = candidate
            except json.JSONDecodeError:
                pass

    if txt.startswith("{") and txt.rstrip().endswith("}"):
        try:
            obj = json.loads(txt)
            say = str(obj.get("say", "")).strip()
            cmd = obj.get("cmd")
            plan = obj.get("plan")
            fin = obj.get("finalize")
            steps = [str(s).strip() for s in plan if str(s).strip()] if isinstance(plan, list) else []
            if isinstance(cmd, str) and cmd.strip():
                return say or "On it.", cmd.strip(), [], None
            if steps:
                return say or "On it.", None, steps, (str(fin).strip() if fin else None)
            return say or reply, None, [], None
        except json.JSONDecodeError:
            pass
    return reply, None, [], None


def reset_memory():
    _history.clear()
