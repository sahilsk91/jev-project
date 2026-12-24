"""JEV-CODE: the opencode-style agentic engine inside JEV.

Mirrors the opencode/Claude-Code doctrine found in Sahil's
~/.config/opencode/prompts/build.md:

  read before edit -> smallest correct change -> VERIFY with
  builds/tests -> fix what you break -> finish with a spoken summary.

The brain replies with ONE JSON tool call per turn; we execute it,
feed the observation back, and loop until it calls "finish" or the
step/time budget dies. Every phase is narrated (say_hook) so the
owner hears what she's doing, Jarvis-style.
"""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import config

HOME = Path.home()
WORKDIR = Path(os.environ.get("JEV_WORKDIR", HOME / "jev-project"))

# shell patterns that always require the destructive-probability gate
DANGEROUS = re.compile(
    r"\brm\s+-[a-z]*r|mkfs|dd\s+if=|>\s*/dev/sd|shutdown|reboot|git\s+push|"
    r"git\s+reset\s+--hard|sudo\s", re.I)

MAX_TOOL_CHARS = 4000


def _clip(out: str) -> str:
    out = out or ""
    if len(out) > MAX_TOOL_CHARS:
        return out[:MAX_TOOL_CHARS] + f"\n...[truncated, {len(out)} chars total]"
    return out


class CodeAgent:
    """One coding task -> autonomous tool loop -> spoken summary."""

    def __init__(self, say_hook=None, ask_hook=None, log=None,
                 workdir: Path | None = None):
        self.say = say_hook or (lambda t: None)   # narrate phases
        self.ask = ask_hook or (lambda t: True)   # destructive confirmation
        self.log = log or (lambda m: None)
        self.cwd = Path(workdir or WORKDIR)

    # ---------------- tools ----------------
    def _t_bash(self, arg: str) -> str:
        if DANGEROUS.search(arg):
            if not self.ask(f"Run this potentially destructive command?\n{arg}"):
                return "DENIED by owner."
        try:
            p = subprocess.run(
                arg, shell=True, capture_output=True, text=True, timeout=90,
                cwd=str(self.cwd),
                env={**os.environ, "DISPLAY": ":0"},
            )
            out = (p.stdout or "") + (f"\n[stderr] {p.stderr}" if p.stderr.strip() else "")
            return _clip(f"exit={p.returncode}\n{out.strip()}")
        except subprocess.TimeoutExpired:
            return "TIMED OUT after 90s"

    def _t_read(self, arg: str) -> str:
        parts = arg.split()
        path = self._resolve(parts[0])
        off = int(parts[1]) - 1 if len(parts) > 1 and parts[1].isdigit() else 0
        lim = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 120
        try:
            lines = path.read_text(errors="replace").splitlines()
        except Exception as e:
            return f"ERROR: {e}"
        if off >= len(lines):
            return f"ERROR: offset beyond EOF ({len(lines)} lines)"
        chunk = lines[off: off + lim]
        head = f"[{path} lines {off+1}-{min(off+lim, len(lines))} of {len(lines)}]"
        return _clip(head + "\n" + "\n".join(chunk))

    def _t_write(self, arg: str) -> str:
        try:
            obj = json.loads(arg)
            path, content = self._resolve(obj["path"]), obj["content"]
        except Exception as e:
            return f"ERROR: bad write payload ({e})"
        try:
            existed = path.exists()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            return f"OK: wrote {len(content)} chars to {path}" + \
                   (" (overwrote)" if existed else " (new file)")
        except Exception as e:
            return f"ERROR: {e}"

    def _t_edit(self, arg: str) -> str:
        try:
            obj = json.loads(arg)
            path = self._resolve(obj["path"])
            old, new = obj["old"], obj["new"]
        except Exception as e:
            return f"ERROR: bad edit payload ({e})"
        try:
            text = path.read_text(errors="replace")
        except Exception as e:
            return f"ERROR: {e}"
        n = text.count(old)
        if n == 0:
            return "ERROR: old string not found — READ the file first, then retry exactly."
        if n > 1:
            return f"ERROR: old string matches {n} places — include more context to make it unique."
        path.write_text(text.replace(old, new, 1))
        return f"OK: edited {path}"

    def _t_glob(self, arg: str) -> str:
        pat = arg.strip() or "**/*"
        try:
            hits = sorted(str(p) for p in self.cwd.glob(pat)
                          if p.is_file())[:60]
            return _clip("\n".join(hits) or "NO MATCHES")
        except Exception as e:
            return f"ERROR: {e}"

    def _t_grep(self, arg: str) -> str:
        parts = arg.split(maxsplit=1)
        if not parts:
            return "ERROR: grep needs a pattern"
        flags = "-n"  # line numbers
        # models love wrapping patterns in quotes/brackets — strip the noise
        pattern = parts[0].strip("<>'\"`")
        path_part = parts[1].strip("<>'\"`") if len(parts) > 1 else "."
        target = self._resolve(path_part)
        try:
            p = subprocess.run(
                ["grep", "-rn", "--include=*", pattern, str(target)],
                capture_output=True, text=True, timeout=20,
            )
            return _clip(p.stdout.strip() or "NO MATCHES")
        except subprocess.TimeoutExpired:
            return "grep TIMED OUT"

    def _resolve(self, s: str) -> Path:
        s = s.strip().strip("'\"")
        p = Path(s).expanduser()
        return p if p.is_absolute() else (self.cwd / p)

    TOOLS = {
        "bash": ("run a shell command (builds, tests, git status/diff/log)",
                 _t_bash),
        "read": ("read a file: '<path> [start_line] [num_lines]'",
                 _t_read),
        "write": ("create/overwrite a file: {\"path\": ..., \"content\": ...}",
                  _t_write),
        "edit": ("exact string replace: {\"path\": ..., \"old\": ..., \"new\": ...} — READ the file first",
                 _t_edit),
        "glob": ("list files matching a pattern, e.g. 'src/**/*.py'", _t_glob),
        "grep": ("search code: '<pattern> [path]'", _t_grep),
    }

    # ---------------- the loop ----------------
    def run(self, task: str, max_steps: int = 16,
            budget_s: float = 420.0) -> str:
        """Execute a coding task. Returns the final spoken summary."""
        from . import brain

        tools_doc = "\n".join(
            f'  {{"tool": "{n}", "arg": <{d[0]}>}}' for n, d in self.TOOLS.items())
        sys_prompt = f"""You are JEV-CODE, an autonomous coding agent working in {self.cwd}.
You are NOT a chatbot. You DO the work with tools, one tool call per turn.

TOOLS — reply with ONLY ONE of these JSON objects per turn:
{tools_doc}
  {{"tool": "finish", "arg": "<2-sentence summary of what changed and how it was verified>"}}

DOCTRINE (opencode-style, non-negotiable):
- READ before EDIT. Never edit a file you haven't read this task.
- Smallest correct change. No drive-by refactors, no gold-plating.
- After edits: VERIFY — run the relevant build/tests (bash), fix what you break.
- Never invent file paths or test results you didn't observe.
- If stuck after 2 tries at something, finish and say what's blocking.
- Task is DONE only when: code changed AND verification ran (or is impossible + said so).

ENVIRONMENT FACTS (already verified on this machine):
- python interpreter: python3  (there is NO 'python' alias)
- pytest is installed; test files are pytest-style (plain assert functions)
  -> run tests with:  python3 -m pytest -q
- working directory: {self.cwd}

Owner's task: {task}"""

        messages = [{"role": "system", "content": sys_prompt},
                    {"role": "user", "content": "Task: " + task}]
        t0 = time.time()
        final = "Task ended without a summary."

        for step in range(1, max_steps + 1):
            if time.time() - t0 > budget_s:
                self.say("Time budget hit — wrapping up.")
                break

            raw = brain.ask_raw(messages, timeout=30)
            reply = raw.strip()
            if not reply:
                messages.append({"role": "user",
                                 "content": "(empty reply — continue with the next JSON tool call)"})
                continue

            messages.append({"role": "assistant", "content": reply})

            m = re.search(r"\{.*\}", reply, re.S)
            if not m:
                messages.append({"role": "user",
                                 "content": "Invalid reply. You must reply with ONE JSON tool call like: "
                                            '{"tool": "bash", "arg": "ls"} or {"tool": "finish", "arg": "summary"}'})
                continue
            try:
                call = json.loads(m.group(0))
                tool = str(call.get("tool", "")).lower()
                arg = call.get("arg", "")
                arg = json.dumps(arg) if isinstance(arg, dict) else str(arg)
            except json.JSONDecodeError:
                messages.append({"role": "user",
                                 "content": f"Bad JSON: {reply[:200]} — reply with ONE valid JSON tool call."})
                continue

            if tool == "finish":
                final = str(arg) or final
                break

            fn = self.TOOLS.get(tool)
            if fn is None:
                messages.append({"role": "user",
                                 "content": f"Unknown tool '{tool}'. Valid tools: {', '.join(self.TOOLS)}, finish."})
                continue

            self.log(f"jcode step {step}: {tool} {arg[:90]}")
            obs = fn[1](self, arg)
            self.log(f"jcode -> {obs[:150]}")
            messages.append({"role": "user",
                             "content": f'Tool result:\n{obs}\n\nReply with the NEXT single JSON tool call.'})
            # light narration so the owner can follow along
            if tool in ("write", "edit"):
                self.say("Writing code." if tool == "write" else "Editing.")
            elif tool == "bash" and re.search(r"\b(test|pytest|npm|make|tsc|cargo|go)\b", arg):
                self.say("Running verification.")

        # budget exhausted without finish: demand a spoken summary anyway
        if final == "Task ended without a summary." and messages:
            messages.append({"role": "user",
                             "content": "Time is up. Call finish NOW with a 2-sentence "
                                        "summary of what you changed and what verification "
                                        "you ran."})
            raw = brain.ask_raw(messages, timeout=20)
            m = re.search(r"\{.*\}", raw, re.S)
            if m:
                try:
                    call = json.loads(m.group(0))
                    if str(call.get("tool", "")) == "finish":
                        final = str(call.get("arg", "")) or final
                except json.JSONDecodeError:
                    final = raw[:300]
        return final
