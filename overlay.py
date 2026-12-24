"""JEV Overlay — the phone-call UI.

Run:  python overlay.py
  • small always-on-top button (bottom-right, draggable)
  • click -> fullscreen call overlay, mic opens, JEV greets you
  • live captions of what she hears + what she says
  • Esc, X button, or 'bye' -> call ends, mic MUTES completely
"""
import os
import queue
import sys
import threading
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev.agent import Agent  # noqa: E402
from jev import config  # noqa: E402

BG = "#0b0f14"
FG = "#e6edf3"
ACCENT = "#58a6ff"
MUTED = "#8b949e"


class Overlay:
    def __init__(self):
        self.agent = Agent()
        self.events: queue.Queue = queue.Queue()
        self.in_call = False
        self._build_button()
        self._preload()

    # ---------- UI: idle button ----------
    def _build_button(self):
        self.root = tk.Tk()
        self.root.title("JEV")
        self.root.attributes("-topmost", True)
        self.root.overrideredirect(True)  # borderless
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"120x48+{sw-140}+{sh-90}")
        self.root.configure(bg=BG)

        self.btn = tk.Button(
            self.root, text="🎤 JEV", font=("Segoe UI", 13, "bold"),
            bg=ACCENT, fg="#0b0f14", activebackground="#79b8ff",
            relief="flat", command=self.start_call,
        )
        self.btn.pack(fill="both", expand=True)
        self.btn.bind("<ButtonPress-1>", self._press)
        self.btn.bind("<ButtonRelease-1>", self._release)

        self._dx = self._dy = 0
        self.btn.bind("<B1-Motion>", self._drag)

    def _press(self, e):
        self._dx, self._dy = e.x, e.y

    def _drag(self, e):
        x = self.root.winfo_x() + e.x - self._dx
        y = self.root.winfo_y() + e.y - self._dy
        self.root.geometry(f"+{x}+{y}")

    def _release(self, e):
        # treat as click if barely moved
        if abs(e.x - self._dx) < 4 and abs(e.y - self._dy) < 4:
            self.start_call()

    # ---------- UI: call overlay ----------
    def _build_call(self):
        self.call = tk.Toplevel(self.root)
        self.call.attributes("-topmost", True)
        self.call.attributes("-fullscreen", True)
        self.call.configure(bg=BG)
        self.call.focus_force()

        tk.Label(self.call, text="JEV — LIVE", font=("Segoe UI", 16, "bold"),
                 bg=BG, fg=ACCENT).pack(pady=(60, 8))
        self.status = tk.Label(self.call, text="listening…", font=("Segoe UI", 12),
                               bg=BG, fg=MUTED)
        self.status.pack()
        self.heard = tk.Label(self.call, text="", font=("Segoe UI", 22),
                              bg=BG, fg=FG, wraplength=900, justify="center")
        self.heard.pack(pady=40, padx=60)
        self.jev_line = tk.Label(self.call, text="", font=("Segoe UI", 16),
                                 bg=BG, fg=MUTED, wraplength=900, justify="center")
        self.jev_line.pack(pady=(0, 30))

        tk.Button(self.call, text="✕  End call (Esc)", font=("Segoe UI", 12, "bold"),
                  bg="#f85149", fg="white", relief="flat", command=self.end_call,
                  padx=24, pady=8).pack(side="bottom", pady=50)
        self.call.bind("<Escape>", lambda e: self.end_call())

    # ---------- agent thread ----------
    def _preload(self):
        def load():
            self.agent.boot()
            self.events.put({"type": "ready"})
        threading.Thread(target=load, daemon=True).start()

    def _event_pump(self):
        try:
            while True:
                ev = self.events.get_nowait()
                t = ev["type"]
                if t == "ready":
                    self.btn.configure(text="🎤 JEV", state="normal")
                elif t == "partial":
                    self.heard.configure(text=ev["text"], fg=MUTED)
                elif t == "final":
                    self.heard.configure(text=ev["text"], fg=FG)
                    self.status.configure(text="thinking…")
                elif t == "say":
                    self.jev_line.configure(text=ev["text"])
                    self.status.configure(text="speaking…")
        except queue.Empty:
            pass
        if self.in_call:
            self.root.after(80, self._event_pump)

    def _agent_session(self):
        def on_event(ev):
            if ev["type"] == "say":
                self.events.put(ev)
            elif ev["type"] in ("partial", "final"):
                self.events.put(ev)

        try:
            self.agent.session(on_event=on_event)
        except Exception as e:
            self.events.put({"type": "say", "text": f"Session error: {e}"})
        finally:
            self.events.put({"type": "closed"})

    def start_call(self):
        if self.in_call:
            return
        self.in_call = True
        self._build_call()
        self.root.withdraw()  # hide the button while in call
        self._event_pump()
        threading.Thread(target=self._agent_session, daemon=True).start()

    def end_call(self):
        if not self.in_call:
            return
        self.in_call = False
        self.agent.close_mic()   # INSTANT: speech stops + mic muted
        try:
            self.call.destroy()
        except Exception:
            pass
        self.root.deiconify()    # button back

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Overlay().run()
