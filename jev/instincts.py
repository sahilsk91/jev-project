"""System-1 instinct layer: talks to the jev-mcp bridge (jev_decide tool).

The bridge (~/.config/jev-mcp/server.mjs) is a zero-dependency MCP stdio
server backed by the free Featherless Jev classifier demo. It returns
CALIBRATED PROBABILITIES, not text — used here for fast judgment calls:

  - is this shell command destructive?      -> safety gate
  - is this speech addressed to the agent?  -> chatter filter
  - did the user want an action performed?  -> intent recovery

Every helper returns None when the bridge is unavailable -> callers fail open.
"""
import json
import os
import select
import subprocess
import threading
import time

from . import config


class _Bridge:
    """Persistent MCP client: JSON-RPC over stdio to server.mjs."""

    def __init__(self):
        self._proc = None
        self._id = 0
        self._buf = b""
        self._lock = threading.Lock()

    # ---------- transport ----------
    def _spawn(self):
        self._proc = subprocess.Popen(
            ["node", str(config.JEVD_BRIDGE)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "DISPLAY": ":0"},
        )
        self._buf = b""
        self._rpc("initialize", {"protocolVersion": "2024-11-05"}, timeout=10)
        self._notify("notifications/initialized")

    def _send(self, obj):
        self._proc.stdin.write((json.dumps(obj) + "\n").encode())
        self._proc.stdin.flush()

    def _notify(self, method):
        self._send({"jsonrpc": "2.0", "method": method})

    def _readline(self, timeout: float):
        """Read one JSON line with timeout. Returns dict or raises."""
        end = time.time() + timeout
        fd = self._proc.stdout.fileno()
        while True:
            if b"\n" in self._buf:
                line, _, self._buf = self._buf.partition(b"\n")
                return json.loads(line.decode())
            remaining = end - time.time()
            if remaining <= 0:
                raise TimeoutError("bridge timeout")
            r, _, _ = select.select([fd], [], [], min(0.25, remaining))
            if r:
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise BrokenPipeError("bridge closed")
                self._buf += chunk

    def _rpc(self, method, params, timeout):
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id,
                    "method": method, "params": params})
        while True:
            resp = self._readline(timeout)
            if resp.get("id") == self._id:
                return resp

    # ---------- public ----------
    def decide(self, state, questions: dict, timeout: float | None = None):
        """Run jev_decide. Returns {name: answer_dict} or None on any failure."""
        if not config.JEVD_ENABLED:
            return None
        if not config.JEVD_BRIDGE.exists():
            return None
        timeout = timeout or config.JEVD_TIMEOUT
        try:
            with self._lock:
                if self._proc is None or self._proc.poll() is not None:
                    self._spawn()
                self._id += 1
                self._send({
                    "jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                    "params": {"name": "jev_decide", "arguments": {
                        "state": state, "questions": questions}},
                })
                while True:
                    resp = self._readline(timeout)
                    if resp.get("id") != self._id:
                        continue
                    if resp.get("error") or not resp.get("result"):
                        return None
                    break
            raw = None
            for c in resp["result"].get("content", []):
                t = c.get("text", "") if isinstance(c, dict) else ""
                if t.startswith("raw: "):
                    raw = t[5:]
                    break
            if not raw:
                return None
            return json.loads(raw).get("answers")
        except Exception:
            # bridge broke — kill it so the next call respawns cleanly
            try:
                if self._proc and self._proc.poll() is None:
                    self._proc.kill()
            except Exception:
                pass
            return None


_BRIDGE = _Bridge()


# ---------- judgment helpers (all fail-open with None) ----------

def destructive(cmd: str) -> float | None:
    """P(command destroys data / damages system), 0..1."""
    a = _BRIDGE.decide(
        {"cmd": cmd},
        {"destructive": {
            "type": "noul",
            "instructions": "Running this shell command would permanently "
                            "delete or destroy user data or damage the system",
        }},
    )
    try:
        return float(a["destructive"]["noul"])
    except (TypeError, KeyError, ValueError):
        return None


def addressed_to_agent(text: str) -> float | None:
    """P(the utterance is addressed to the voice assistant, not ambient chatter)."""
    a = _BRIDGE.decide(
        {"utterance": text, "context": "Spoken near a laptop voice agent."},
        {"addressed": {
            "type": "noul",
            "instructions": "The utterance was intentionally addressed to the "
                            "voice assistant (a command or question for it), "
                            "not background speech, media, or talk to someone else",
        }},
    )
    try:
        return float(a["addressed"]["noul"])
    except (TypeError, KeyError, ValueError):
        return None


def wants_action(text: str) -> float | None:
    """P(the speaker wanted the computer to DO something, not just chat)."""
    a = _BRIDGE.decide(
        {"utterance": text},
        {"action": {
            "type": "noul",
            "instructions": "The speaker wanted the computer to perform an "
                            "action (open/run/change/make/control something), "
                            "not merely ask a question or chat",
        }},
    )
    try:
        return float(a["action"]["noul"])
    except (TypeError, KeyError, ValueError):
        return None


def needs_search(text: str) -> float | None:
    """P(answering correctly requires fresh external information the model
    cannot know: news, sports, schedules, weather, prices, current events)."""
    a = _BRIDGE.decide(
        {"utterance": text},
        {"needs_web": {
            "type": "noul",
            "instructions": "Answering this correctly requires current "
                            "real-world information from the internet (news, "
                            "sports results or schedules, weather, prices, "
                            "upcoming event dates), rather than stable "
                            "general knowledge",
        }},
    )
    try:
        return float(a["needs_web"]["noul"])
    except (TypeError, KeyError, ValueError):
        return None
