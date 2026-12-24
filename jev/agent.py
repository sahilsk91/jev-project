"""JEV's conversation engine — one turn, phone-call feel, harness power.

Design rules:
- NEVER block the caller: speech is a queue (Speaker), turns run in workers.
- Barge-in: Speaker.stop() kills current speech instantly.
- Parallelism: instinct + web fetch + brain all overlap.
- Session = phone call: open_mic() streams turns; close() mutes the mic.
- Plans: the brain can emit multi-step plans; each step runs in sequence.
- Memory: "remember X" is stored instantly; MEMORY: lines are captured.
"""
import json
import os
import queue
import random
import re
import subprocess
import threading
import time

from . import brain, config, instincts, jcode, memory, skills
from .voice import Speaker, Voice

ACKS = ["Yes, boss?", "I'm listening.", "At your service.", "Go ahead.",
        "Online and ready.", "Miss me already?", "Front and center.",
        "For you? Always.", "Talk to me.", "Reporting for duty."]
DONE_WORDS = ["Done.", "All set.", "Sorted.", "There you go.", "Easy.",
              "Consider it handled.", "And... done.", "Boom."]
CANCEL_WORDS = ["Cancelled.", "Stepped back.", "Nothing touched.",
                "Good call, stopped it."]
FAIL_WORDS = ["That didn't work.", "Hm. It fought back.", "Negative, boss."]
CONFIRM_WORDS = {"confirm", "confirmed", "yes", "do it", "proceed",
                 "go ahead", "yeah", "yep"}
EXIT_WORDS = {"exit", "quit", "goodbye", "bye", "hang up", "that's all"}
SEARCH_TRIGGER = "let me search"
TURN_BUDGET_S = 12.0
TIMER_STEP = re.compile(r"^timer:\s*(\d+(?:\.\d+)?)\s*[: ]\s*(.*)$", re.I)

_QUESTION = re.compile(
    r"^(who|what|when|where|why|how|which|in how many|is|are|do|does|did|"
    r"can|could|will|would|tell me)\b|\?$|\b(how many|how much|how long)\b", re.I)

# action JSON can arrive mid-stream (or fenced) — it must NEVER be read aloud
_JSON_FENCE = re.compile(r"```")
_JSON_OBJECT = re.compile(r"\{\s*\"(say|cmd|plan)\"\s*:")


def _is_question(low: str) -> bool:
    """Commands ('make a folder') must NEVER trigger a web-search rescue."""
    return bool(_QUESTION.search(low))


# opencode-style coding tasks: action verb + code object, or explicit signals
_CODE_VERB = re.compile(
    r"\b(fix|refactor|implement|debug|optimize|clean up|port|migrate|"
    r"write|create|build|add)\b", re.I)
_CODE_OBJECT = re.compile(
    r"\b(code|script|function|method|class|program|api|endpoint|cli|"
    r"bug|tests?|feature|component|module|repo|codebase|project)\b", re.I)
_CODE_EXPLICIT = re.compile(
    r"\b(in|across|from) (the )?(codebase|repo|project)\b|\bunit tests? for\b", re.I)


def _is_coding_task(low: str) -> bool:
    if _QUESTION.match(low):
        return bool(_CODE_EXPLICIT.search(low))
    return bool(_CODE_VERB.search(low) and _CODE_OBJECT.search(low))


class Agent:
    def __init__(self, log_file=None, on_event=None):
        self.v = Voice()
        self.spk = Speaker(self.v)
        self.log_file = log_file or config.LOG_FILE
        self._session_open = False
        self.on_event = on_event  # UI hook: {'type': 'say'|'partial'|'final', ...}

    # ---------- plumbing ----------
    def log(self, msg: str):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        try:
            with open(self.log_file, "a") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def notify(self, title: str, body: str):
        if config.NOTIFY:
            subprocess.run(["notify-send", "-a", "JEV", title, body],
                           timeout=5, env={**os.environ, "DISPLAY": ":0"})

    def _emit(self, ev: dict):
        if self.on_event:
            try:
                self.on_event(ev)
            except Exception:
                pass

    def say(self, text: str):
        if not config.TTS_ENABLED:
            return
        clean = skills.clean_for_tts(text)
        if clean:
            print(f"  🔊 {clean}", flush=True)
            self._emit({"type": "say", "text": clean})
            self.spk.say(clean)

    # ---------- lifecycle ----------
    def boot(self):
        print("▸ loading TTS (piper)...", flush=True)
        self.v.load_tts()
        print("▸ loading STT (faster-whisper)...", flush=True)
        self.v.load_stt()
        print("▸ opening mic (muted until a session opens)...", flush=True)
        self.v.start_mic()
        self.v._muted = True  # idle = DEAF by design; only sessions listen
        skills._ensure_timer_watcher()
        # warm the brain NOW so the first press of the button is instant
        try:
            brain._ensure_keepalive()
            brain._call_model(config.NIM_MODEL,
                              [{"role": "user", "content": "hi"}], timeout=20)
            print("▸ brain warm ✓", flush=True)
        except Exception:
            pass
        if memory.count():
            print(f"▸ memory loaded: {memory.count()} facts about "
                  f"{config.OWNER_NAME}", flush=True)

    def open_mic(self):
        self.v._muted = False
        self._session_open = True

    def close_mic(self):
        """Phone call ended: silence speech + stop listening. Total."""
        self.spk.stop()
        self.v._abort = True      # kill any in-flight listen_stream instantly
        self.v._muted = True
        self._session_open = False
        self.v._drain()
        self.v._forget_vad()      # no stale VAD state poisons the next call

    def _voice_confirm(self, question: str) -> bool:
        """Ask out loud, listen for confirm/cancel (used by jcode's gate)."""
        self.say(question.split("\n")[0][:120])
        self.say("Say confirm or cancel.")
        try:
            audio = self.v.record_command(max_s=6)
            answer = self.v.transcribe(audio).lower()
        except Exception:
            return False
        self.log(f"voice confirm answer: {answer!r}")
        return any(w in answer for w in CONFIRM_WORDS)

    # ---------- memory hooks ----------
    def _try_memory(self, low: str) -> str | None:
        """Instant memory capture for 'remember...' style lines."""
        if low.startswith(("remember", "note that", "don't forget")) or \
           "my name is" in low or "call me " in low:
            return memory.remember_fact(low)
        return None

    def _harvest_memory(self, reply: str):
        for m in re.finditer(r"MEMORY:\s*(.+)", reply):
            fact = m.group(1).strip()
            if fact:
                memory.remember_fact(fact)

    # ---------- plans ----------
    def _run_plan(self, steps: list[str], finalize: str | None):
        ok_all = True
        for i, raw in enumerate(steps, 1):
            step = re.sub(r"^cmd:\s*", "", raw.strip(), flags=re.I)
            tm = TIMER_STEP.match(step)
            if tm:
                mins = float(tm.group(1))
                self.say(skills.start_timer(mins, tm.group(2).strip()))
                continue
            if skills.RISKY.search(step):
                pd = instincts.destructive(step)
                if pd is not None and pd >= config.JEVD_DESTRUCTIVE_CONFIRM:
                    if not self._confirm_gate(step):
                        self.say("Stopped the plan, boss.")
                        return
            ok, out = skills.run_shell(step)
            self.log(f"plan step {i}/{len(steps)} "
                     f"({'ok' if ok else 'FAIL'}) -> {step} :: {out[:80]}")
            if not ok:
                ok_all = False
                self.say(f"Step {i} failed, stopping there.")
                return
        if config.TTS_ON_ACTIONS:
            self.say(finalize or (random.choice(DONE_WORDS) if ok_all
                                  else "Finished, with hiccups."))

    # ---------- one conversational turn ----------
    def _confirm_gate(self, cmd: str) -> bool:
        self.say("That command could destroy data. Say confirm to proceed, or cancel.")
        audio = self.v.record_command(max_s=6)
        answer = self.v.transcribe(audio).lower()
        self.log(f"confirm answer: {answer!r}")
        return any(w in answer for w in CONFIRM_WORDS)

    def _grounded_answer(self, question: str) -> str | None:
        """Fetch web facts + grounded brain answer. Caller speaks the result."""
        t0 = time.time()
        results_box: dict = {}

        def fetch():
            results_box["r"] = skills.web_search(question)

        th = threading.Thread(target=fetch, daemon=True)
        th.start()
        th.join(timeout=10)
        results = results_box.get("r")
        if not results:
            self.log(f"search({time.time()-t0:.1f}s): NO RESULTS")
            return "I couldn't find anything on the web right now."
        self.log(f"search({time.time()-t0:.1f}s): {results[:100]}...")
        answer = brain.ask(
            f"Web search results for: {question}\n\n{results}\n\n"
            "Answer the original question from these results in ONE short "
            "spoken sentence. If they don't contain it, say you couldn't find it.",
            retries=1, timeout=15,
        )
        self._harvest_memory(answer)
        self.log(f"brain-grounded({time.time()-t0:.1f}s): {answer[:140]}")
        if SEARCH_TRIGGER in answer.lower():
            # results didn't contain the answer — NEVER return silence
            return "I searched the web but couldn't find a clear answer on that, boss."
        say, _cmd, _plan, _fin = brain.parse_action(answer)
        return say

    def handle(self, text: str) -> str | None:
        """One turn. Returns 'exit' | None. Speech is async; never blocks."""
        t0 = time.time()
        low = text.lower().strip().rstrip(".!?")
        # strip a leading owner name: "sahil, remember..." -> "remember..."
        low = re.sub(rf"^\s*{re.escape(config.OWNER_NAME.lower())}[\s,]+", "", low)
        self.log(f"heard: {text!r}")

        if low in EXIT_WORDS:
            self.say("Going dark, boss.")
            return "exit"

        # 1) memory first — knowing you outranks everything
        mem = self._try_memory(low)
        if mem:
            self.log(f"memory stored ({time.time()-t0:.2f}s)")
            self.say(mem)
            return None

        # 2) instant reflexes
        reflex = skills.quick(low)
        if reflex:
            self.log(f"reflex ({time.time()-t0:.2f}s)")
            self.say(reflex)
            return None

        # 2.5) opencode-style agentic coding task -> autonomous work loop
        if _is_coding_task(low):
            self.say("On it — opening the workbench.")
            self.log(f"jcode task: {text!r}")
            ca = jcode.CodeAgent(
                say_hook=self.say,
                ask_hook=self._voice_confirm,
                log=self.log,
            )
            summary = ca.run(text)
            self.say(summary or "Done.")
            self.log(f"jcode done ({time.time()-t0:.1f}s)")
            return None

        # 3) brain: stream sentences as they land; instincts run in parallel
        sents: queue.Queue = queue.Queue()
        search_box: dict = {}

        def worker():
            try:
                for s in brain.ask_stream(text):
                    sents.put(("s", s))
            except Exception as e:
                sents.put(("e", str(e)))
            sents.put(None)

        def instinct():
            try:
                search_box["p"] = instincts.needs_search(text)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()
        threading.Thread(target=instinct, daemon=True).start()

        parts: list[str] = []
        spoken = False
        first_wait = config.STALL_WAIT_S
        while True:
            try:
                item = sents.get(timeout=first_wait)
                first_wait = TURN_BUDGET_S  # once flowing, keep the budget
            except queue.Empty:
                # STALL RESCUE: search only real QUESTIONS; commands get the
                # fallback model (a wikiHow answer for 'make a folder' helps no one)
                self.log("brain stalled — rescue path")
                if _is_question(low) and (search_box.get("p") or 0) >= 0.7:
                    self.say("Checking the web.")
                    ans = self._grounded_answer(text)
                    if ans:
                        self.say(ans)
                    return None
                reply = brain._race(text, timeout=12)
                self._harvest_memory(reply or "")
                if reply and SEARCH_TRIGGER in reply.lower():
                    self.say("Checking the web.")
                    ans = self._grounded_answer(text)
                    if ans:
                        self.say(ans)
                    return None
                self.say(skills.clean_for_tts(reply) if reply
                         else "My brain is not responding right now.")
                return None
            if item is None:
                break
            kind, val = item
            if kind != "s" or not val:
                continue
            parts.append(val)
            self._harvest_memory(val)
            joined = " ".join(parts)
            if joined.lstrip().startswith("{"):
                continue  # action JSON: don't speak fragments
            if _JSON_FENCE.search(val) or _JSON_OBJECT.search(joined):
                continue  # fenced/mid-stream JSON: never read aloud ('echo' included)
            if SEARCH_TRIGGER in val.lower():
                continue  # honesty tripwire: don't SAY it, DO it (below)
            self.say(val)  # phone-call feel: answer while still generating
            spoken = True

        reply = " ".join(parts).strip()

        # honesty tripwire -> grounded search turn
        if SEARCH_TRIGGER in reply.lower():
            self.say("Checking the web.")
            ans = self._grounded_answer(text)
            if ans:
                self.say(ans)
            return None

        if not reply:
            self.say("My brain is not responding right now.")
            return None

        say, cmd, plan, finalize = brain.parse_action(reply)

        if plan:
            self.say(say or "On it.")
            self._run_plan(plan, finalize)
        elif cmd:
            if skills.RISKY.search(cmd):
                pd = instincts.destructive(cmd)
                self.log(f"safety gate: "
                         f"destructive={'?' if pd is None else round(pd, 2)} "
                         f"cmd={cmd!r}")
                if pd is not None and pd >= config.JEVD_DESTRUCTIVE_CONFIRM:
                    if not self._confirm_gate(cmd):
                        self.say(random.choice(CANCEL_WORDS))
                        return None
                    self.say("Doing it now.")
            self.say(say or "On it.")
            ok, out = skills.run_shell(cmd)
            self.log(f"cmd({'ok' if ok else 'FAIL'}) -> {cmd} :: {out[:100]}")
            if config.TTS_ON_ACTIONS:
                self.say(random.choice(DONE_WORDS) if ok
                         else random.choice(FAIL_WORDS))
        elif not spoken:
            self.say(say or reply)

        self.log(f"turn ({time.time()-t0:.2f}s)")
        return None

    # ---------- phone-call session ----------
    def session(self, on_event=None):
        """One open conversation. Ends on 'bye' or sustained silence.

        on_event(dict) is called with {'type': 'partial'|'final'|'say'}
        for UI updates. The call lasts as long as the conversation does:
        every fresh word restarts the silence window.
        """
        if not self._session_open:
            self.open_mic()
        if self.v._oww is not None:
            self.v.release_wake_word()
        if on_event:
            self.on_event = on_event
        self.say(random.choice(ACKS))

        first = True
        for kind, text in self.v.listen_stream():
            if on_event:
                on_event({"type": kind, "text": text})
            if kind == "partial":
                continue
            if kind != "final" or not text:
                continue
            if self.handle(text) == "exit":
                break
            first = False
        self.close_mic()
        self.log("session closed — mic muted")
