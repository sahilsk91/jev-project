"""Persistent memory — JEV knows who she serves.

A tiny JSON-backed fact store:
  - remember_fact(text): extract + store a fact from natural speech
  - profile_block(): inject who you are into every brain prompt
  - search(text): recall facts relevant to the current utterance

Facts are short lines like "sahil's sister is called diya" or
"sahil prefers dark mode". Written to memory.json next to the code.
"""
import json
import re
import threading
import time

from . import config

_lock = threading.Lock()
_cache: list[dict] | None = None


def _load() -> list[dict]:
    global _cache
    if _cache is not None:
        return _cache
    try:
        with open(config.MEMORY_FILE) as f:
            _cache = json.load(f)
    except Exception:
        _cache = []
    return _cache


def _save():
    try:
        with open(config.MEMORY_FILE, "w") as f:
            json.dump(_cache, f, indent=1)
    except OSError:
        pass


def _clean_name(s: str) -> str:
    s = s.strip().rstrip(".,!?").strip()
    return s[:80]


def remember_fact(text: str) -> str | None:
    """Turn 'remember my sister is diya' / 'i like chai' into a stored fact.

    Returns a spoken confirmation, or None if nothing memory-worthy.
    """
    low = text.lower().strip()

    # name capture: "my name is X" / "call me X"
    m = re.search(r"\bmy name is (\w+)", low) or re.search(r"\bcall me (\w+)", low)
    if m:
        name = _clean_name(m.group(1))
        with _lock:
            facts = _load()
            facts[:] = [f for f in facts if f["k"] != "name"]
            facts.append({"k": "name", "v": name, "t": time.time()})
            _save()
        config.OWNER_NAME = name
        return f"Noted. Hello, {name}."

    # strip the command word, keep the fact
    fact = re.sub(r"^(hey )?(jev|jarvis)[, ]*", "", low)
    fact = re.sub(r"^(remember|note|don't forget) that ", "", fact)
    fact = re.sub(r"^remember ", "", fact)
    if not fact or len(fact) < 3:
        return None

    # prefix with owner for grounded retrieval later
    fact = f"{config.OWNER_NAME.lower()}: {fact}" if not fact.startswith(config.OWNER_NAME.lower()) else fact

    with _lock:
        facts = _load()
        # exact-duplicate suppression
        if any(f["v"] == fact for f in facts):
            return "I already knew that."
        facts.append({"k": "fact", "v": fact, "t": time.time()})
        if len(facts) > config.MEMORY_MAX_FACTS:
            del facts[: len(facts) - config.MEMORY_MAX_FACTS]
        _save()
    return f"Noted: {fact}."


def search(text: str, limit: int = 8) -> list[str]:
    """Facts whose keywords overlap the utterance (what/she remembers)."""
    low = text.lower()
    words = {w for w in re.findall(r"[a-z']{3,}", low)}
    hits: list[tuple[float, str]] = []
    with _lock:
        for f in _load():
            fw = set(re.findall(r"[a-z']{3,}", f["v"].lower()))
            ov = words & fw
            if ov:
                hits.append((len(ov), f["v"]))
    hits.sort(key=lambda x: -x[0])
    return [v for _, v in hits[:limit]]


def profile_block() -> str:
    """The 'who am I serving' block injected into the brain prompt."""
    with _lock:
        facts = list(_load())
    name = config.OWNER_NAME
    lines = []
    for f in facts:
        v = f["v"]
        if f["k"] == "name":
            name = v
        else:
            lines.append("- " + v)
    block = f"The person you serve is {name}."
    if lines:
        block += "\nThings you know about them:\n" + "\n".join(lines[-12:])
    return block


def count() -> int:
    with _lock:
        return len(_load())
