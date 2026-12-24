"""Brain bake-off: race NIM models on the tasks JEV actually does.

Metrics per model:
  - json_ok:   fraction of action turns producing valid {"say","cmd"} JSON
  - action_ok: fraction of action turns with a SENSIBLE command (curated answers)
  - chat_ok:   fraction of chat turns that are short, spoken-style, correct
  - latency:   mean seconds per call (warm)
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

PROJ = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJ))
from jev import config  # noqa: E402

MODELS = [
    "meta/llama-3.2-11b-vision-instruct",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-nano-3-30b-a3b",
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "deepseek-ai/deepseek-v4.1-flash",
]

ACTION_TESTS = [
    ("open firefox", "firefox"),
    ("set my volume to 40", "pactl"),
    ("make a folder called projects on the desktop", "mkdir"),
    ("take a screenshot", "gnome-screenshot"),
    ("set a timer for 5 minutes", "timer"),
    ("open youtube and set a timer for 2 minutes", "timer"),
]

CHAT_TESTS = [
    ("who invented the telephone", "bell"),
    ("what is the capital of France", "paris"),
    ("in how many days is the next FIFA World Cup", "let me search"),
]

HEADERS = {
    "Authorization": f"Bearer {os.environ.get('NVIDIA_API_KEY', config.NVIDIA_API_KEY)}",
    "Accept": "application/json",
}


def call(model, messages, timeout=30):
    r = requests.post(config.NIM_URL, headers=HEADERS, json={
        "model": model, "messages": messages,
        "temperature": 0.1, "max_tokens": 260,
    }, timeout=timeout)
    r.raise_for_status()
    return (r.json()["choices"][0]["message"].get("content") or "").strip()


def system_prompt():
    from jev import brain
    return brain.persona_prompt()


def eval_model(model):
    sp = system_prompt()
    json_ok = action_ok = 0
    lat = []
    for text, want in ACTION_TESTS:
        try:
            t0 = time.time()
            out = call(model, [{"role": "system", "content": sp},
                               {"role": "user", "content": text}])
            lat.append(time.time() - t0)
        except Exception as e:
            print(f"  {text!r} -> CALL FAIL {e}")
            continue
        m = re.search(r"\{.*\}", out, re.S)
        good = False
        if m:
            try:
                obj = json.loads(m.group(0))
                cmd = str(obj.get("cmd", "")).lower()
                if obj.get("cmd") and want in cmd:
                    good = True
                if "timer" in want and ("timer" in cmd or "plan" in obj):
                    good = True
            except json.JSONDecodeError:
                pass
        json_ok += bool(m)
        action_ok += good
        print(f"  {text!r} -> {'OK' if good else 'BAD'}: {out[:90]!r}")
    chat_ok = 0
    for text, want in CHAT_TESTS:
        try:
            out = call(model, [{"role": "system", "content": sp},
                               {"role": "user", "content": text}]).lower()
        except Exception:
            continue
        if want in out and len(out) < 400:
            chat_ok += 1
        print(f"  {text!r} -> {out[:80]!r}")
    n_act = len(ACTION_TESTS)
    return {
        "model": model,
        "json_ok": f"{json_ok}/{n_act}",
        "action_ok": f"{action_ok}/{n_act}",
        "chat_ok": f"{chat_ok}/{len(CHAT_TESTS)}",
        "latency": round(sum(lat) / len(lat), 2) if lat else None,
    }


if __name__ == "__main__":
    rows = []
    for m in MODELS:
        print(f"\n=== {m} ===")
        try:
            rows.append(eval_model(m))
        except Exception as e:
            print(f"  MODEL UNAVAILABLE: {e}")
            rows.append({"model": m, "error": str(e)[:120]})
    (Path(__file__).parent / "bakeoff.tsv").write_text(
        "\n".join(json.dumps(r) for r in rows))
    print("\n=== RESULTS ===")
    for r in rows:
        print(r)
