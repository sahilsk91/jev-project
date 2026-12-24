"""JEV's hands: run commands, quick skills, web search, TTS cleanup."""
import datetime
import glob
import html as html_mod
import json
import os
import re
import shutil
import subprocess
import threading
import time

import requests

from . import config

# Commands JEV refuses outright (defense-in-depth; the brain is told too)
BANNED = re.compile(
    r"\brm\s+(-[a-z]*[rf][a-z]*\s+)+/(?!home)|mkfs|dd\s+if=|:\(\)\{|>\s*/dev/sd|shutdown|reboot|init\s+0",
    re.IGNORECASE,
)

# Cheap heuristic: only commands matching this get the expensive classifier
# safety gate. Everything else is presumed safe (xdg-open, pactl, mkdir...).
RISKY = re.compile(
    r"\b(rm|dd|mkfs|shred|truncate|chmod|chown|mv|cp|curl|wget|apt|dnf|pacman|"
    r"kill|pkill|killall|sudo|su|format|wipe|fdisk|parted|>|>>|tee)\b|\|",
    re.IGNORECASE,
)


def run_shell(cmd: str, timeout: int = 15, bg: bool = False) -> tuple[bool, str]:
    """Run a shell command safely. Returns (ok, output_snippet).

    bg=True: detach the process (screen recordings, long downloads) and
    return immediately.
    """
    if BANNED.search(cmd):
        return False, "That command is on my blacklist."
    try:
        if bg:
            subprocess.Popen(
                cmd, shell=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
                env={**__import__("os").environ, "DISPLAY": ":0"},
            )
            return True, "started"
        p = subprocess.run(
            cmd, shell=True, capture_output=True, text=True,
            timeout=timeout,
            env={**__import__("os").environ, "DISPLAY": ":0"},
        )
        out = (p.stdout or p.stderr or "").strip()
        return p.returncode == 0, out[:400]
    except subprocess.TimeoutExpired:
        return False, "Command timed out."


# ---------- Timers (real Jarvis alarms) ----------

_timers: list[dict] = []
_timers_lock = threading.Lock()
_watcher_started = False


def _load_timers():
    global _timers
    try:
        with open(config.TIMERS_FILE) as f:
            _timers = json.load(f)
    except Exception:
        _timers = []


def _save_timers():
    try:
        with open(config.TIMERS_FILE, "w") as f:
            json.dump(_timers, f)
    except OSError:
        pass


def _watch_timers():
    """Daemon: fire due timers with a desktop notification + alarm sound."""
    while True:
        now = time.time()
        with _timers_lock:
            due = [t for t in _timers if t["due"] <= now]
            if due:
                _timers[:] = [t for t in _timers if t["due"] > now]
                _save_timers()
        for t in due:
            label = t.get("label") or "Timer"
            print(f"  ⏰ TIMER: {label}", flush=True)
            run_shell(
                f"notify-send -a JEV -u critical '⏰ {label}' 'Time is up, {config.OWNER_NAME}.'",
                timeout=5,
            )
            # audible chime (freedesktop alarm), best-effort
            for snd in ("/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga",
                        "/usr/share/sounds/freedesktop/stereo/complete.oga"):
                if os.path.exists(snd):
                    run_shell(f"paplay '{snd}'", timeout=8)
                    break
        time.sleep(3)


def _ensure_timer_watcher():
    global _watcher_started, _timers
    if _watcher_started:
        return
    _load_timers()
    threading.Thread(target=_watch_timers, daemon=True).start()
    _watcher_started = True


def start_timer(minutes: float, label: str = "") -> str:
    _ensure_timer_watcher()
    if minutes <= 0 or minutes > 24 * 60:
        return "That timer doesn't make sense."
    with _timers_lock:
        _timers.append({"due": time.time() + minutes * 60, "label": label})
        _save_timers()
    if minutes < 1:
        return f"Timer set: {int(minutes * 60)} seconds."
    if minutes == int(minutes):
        return f"Timer set for {int(minutes)} minutes."
    return f"Timer set for {minutes:g} minutes."

def _vol(step: int):
    run_shell(f"pactl set-sink-volume @DEFAULT_SINK@ {step:+d}%")


_NUMWORDS = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
             "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
             "ten": "10", "eleven": "11", "twelve": "12", "fifteen": "15",
             "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50",
             "sixty": "60", "seventy": "70", "eighty": "80", "ninety": "90",
             "hundred": "100"}


def _words_to_nums(t: str) -> str:
    """'volume thirty' -> 'volume 30' so spoken numbers hit the digit regexes."""
    for w, d in _NUMWORDS.items():
        t = re.sub(rf"\b{w}\b", d, t)
    return t


def quick(text: str) -> str | None:
    """Instant reflexes. Returns spoken response if handled, else None."""
    t = _words_to_nums(text.lower().strip())

    # zero-latency info reflexes — no brain, no network
    now = datetime.datetime.now()
    if re.search(r"\btime\b", t) and "timer" not in t:
        h = now.strftime("%I").lstrip("0")
        return f"It's {h}:{now.strftime('%M %p')}."
    if "date" in t or "day is it" in t:
        return now.strftime("Today is %A, %B %d.")
    if "battery" in t:
        try:
            bats = sorted(glob.glob("/sys/class/power_supply/BAT*"))
            if bats:
                cap = int(open(f"{bats[0]}/capacity").read().strip())
                st = open(f"{bats[0]}/status").read().strip().lower()
                return f"Battery at {cap} percent, {st}."
        except OSError:
            pass
        return "I can't find a battery."
    if "disk" in t and ("space" in t or "storage" in t):
        u = shutil.disk_usage("/")
        free_pct = round(100 * u.free / u.total)
        return f"You have {free_pct} percent of your disk free."

    if m := re.search(r"\b(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\b", t):
        v = max(0, min(100, int(m.group(1))))
        run_shell(f"pactl set-sink-volume @DEFAULT_SINK@ {v}%")
        return f"Volume {v} percent."
    if "volume up" in t or "louder" in t:
        _vol(10); return "Louder."
    if "volume down" in t or "quieter" in t:
        _vol(-10); return "Quieter."
    if "mute" in t and "unmute" not in t:
        run_shell("pactl set-sink-mute @DEFAULT_SINK@ 1"); return "Muted."
    if "unmute" in t:
        run_shell("pactl set-sink-mute @DEFAULT_SINK@ 0"); return "Unmuted."

    if m := re.search(r"brightness\s+(?:to\s+)?(\d{1,3})\b", t):
        v = max(1, min(100, int(m.group(1))))
        run_shell(f"brightnessctl set {v}%")
        return f"Brightness {v} percent."
    if "brighter" in t or "brightness up" in t:
        run_shell("brightnessctl set +10%"); return "Brighter."
    if "darker" in t or "brightness down" in t:
        run_shell("brightnessctl set 10%-"); return "Darker."

    if t in {"screenshot", "take a screenshot", "take screenshot",
             "make a screenshot"} or (
            "screenshot" in t and t.startswith(("take", "make"))):
        import time as _t
        config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = config.SCREENSHOT_DIR / f"shot_{_t.strftime('%Y%m%d_%H%M%S')}.png"
        ok, _ = run_shell(f"gnome-screenshot -f '{path}'", timeout=8)
        run_shell(f"xclip -selection clipboard -t image/png -i '{path}'")
        return f"Screenshot saved to Pictures and copied to clipboard." if ok else "Screenshot failed."

    # screen recording: "record my screen for 30 seconds"
    if m := re.search(r"record (?:my )?screen(?: for (\d+) seconds?)?", t):
        secs = int(m.group(1) or 15)
        config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = config.SCREENSHOT_DIR / f"rec_{int(time.time())}.mp4"
        w, h = _screen_size()
        ok, _ = run_shell(
            f"nohup ffmpeg -y -f x11grab -video_size {w}x{h} -i :0.0 "
            f"-t {secs} -c:v libx264 -preset ultrafast '{path}' >/dev/null 2>&1 &",
            timeout=5,
        )
        return f"Recording the screen for {secs} seconds." if ok else "Screen record failed."

    if "clipboard" in t and ("read" in t or "what" in t or "say" in t):
        ok, out = run_shell("xclip -selection clipboard -o", timeout=5)
        if ok and out:
            return f"Clipboard says: {out[:200]}"
        return "Clipboard is empty."

    # media keys: "next song", "pause the music"
    if re.search(r"\b(next|skip) (song|track|music)\b", t):
        run_shell("playerctl next"); return "Skipped."
    if re.search(r"\b(previous|back) (song|track|music)\b", t):
        run_shell("playerctl previous"); return "Previous track."
    if re.search(r"\b(pause|resume|play.?pause)\b", t) and any(
            w in t for w in ("music", "song", "video", "playback", "it")):
        run_shell("playerctl play-pause"); return "Toggled playback."

    # window management: minimize all / show desktop
    if re.search(r"(minimi[sz]e|hide) (all|everything|windows)", t) or "show desktop" in t:
        run_shell("xdotool key --clearmodifiers super+d"); return "Desktop clear."

    # timers + weather: instant ONLY when the utterance is purely about them.
    # Mixed requests ("open youtube and set a timer") go to the brain for a plan.
    other_action = re.search(
        r"\b(open|launch|play|close|delete|remove|write|run|search|take|kill|"
        r"make|create|move|copy|download|install|shutdown)\b", t)
    if not other_action:
        if m := re.search(r"(?:timer|alarm) for (\d+(?:\.\d+)?)\s*(minutes?|mins?|m\b|seconds?|secs?|s\b|hours?|h\b)", t):
            val = float(m.group(1)); unit = m.group(2)
            mins = val * 60 if unit.startswith("h") else val if unit.startswith("m") else val / 60
            label_m = re.search(r"(?:to|for) (.+)$", t)
            return start_timer(mins, label_m.group(1) if label_m else "")
        if m := re.search(r"remind me in (\d+(?:\.\d+)?)\s*(minutes?|mins?|hours?|seconds?)\b(.*)", t):
            val = float(m.group(1)); unit = m.group(2)
            mins = val * 60 if unit.startswith("h") else val if unit.startswith("m") else val / 60
            rest = m.group(3).strip()
            label = re.sub(r"^(to|that|about)\s+", "", rest).rstrip(".!") if rest else ""
            return start_timer(mins, label or "Reminder")
        if "weather" in t and not any(w in t for w in ("search", "look up")):
            return weather()

    # generic "open X" fast-path for known apps
    apps = {
        "chrome": "google-chrome", "chromium": "chromium", "firefox": "firefox",
        "files": "xdg-open .", "terminal": config.TERMINAL, "calculator": "gnome-calculator",
        "spotify": "spotify", "code": "code", "vs code": "code", "obsidian": "obsidian",
    }
    if t.startswith(("open ", "launch ", "start ")):
        target = t.removeprefix("open ").removeprefix("launch ").removeprefix("start ").strip()
        # STT mangles app names ("fire fucks" -> firefox) — fuzzy match first
        for name, cmd in apps.items():
            if name in target or (len(name) > 4 and name[:4] in target):
                ok, _ = run_shell(f"nohup {cmd} >/dev/null 2>&1 &")
                return f"Opening {name}." if ok else f"Couldn't open {name}."
    return None


def _screen_size() -> tuple[int, int]:
    ok, out = run_shell("xdpyinfo -display :0 | grep dimensions", timeout=5)
    if ok and (m := re.search(r"(\d+)x(\d+)", out)):
        return int(m.group(1)), int(m.group(2))
    return 1920, 1080


def weather(city: str = "") -> str:
    """Instant weather via wttr.in — keyless, no brain needed."""
    city = city or config.WEATHER_CITY
    try:
        p = subprocess.run(
            ["curl", "-s", "--max-time", "8",
             f"https://wttr.in/{requests.utils.quote(city)}?format=%l:+%c+%t,+feels+like+%f,+%w+wind,+%h+humidity"],
            capture_output=True, text=True, timeout=10,
        )
        out = p.stdout.strip()
        if out and "Unknown" not in out and "Sorry" not in out:
            return out
        return f"I couldn't get the weather for {city} right now."
    except Exception:
        return "Weather service isn't answering."


_WIKI_NOISE = re.compile(r"U-20|U-17|Women's|qualification| Qualifying|selling|list of", re.I)

# question words poison Wikipedia full-text search: "who won the last X"
# returns ZERO hits while the keywords "X" return gold. Rewrite queries.
_Q_STOP = re.compile(
    r"\b(who|what|when|where|why|how|which|whose|is|are|was|were|do|does|did|"
    r"the|a|an|of|in|on|at|for|about|tell|me|please|current|right|"
    r"won|win|wins|winning|last|latest|previous|recent|next|ever)\b", re.I)
_RESULT_CUE = re.compile(
    r"\b(won|winning|winner|defeated|beat|champions?|victory|scored?|"
    r"final score)\b|\d+\s*[–—-]\s*\d+", re.I)


def _keywords(q: str) -> str:
    """Strip question scaffolding AND result-verbs for page-finding:
    'who won the last FIFA World Cup final' -> 'FIFA World Cup final'.
    (Verbs like 'won' match group-stage prose and wreck ranking; the
    temporal intent still reaches the brain via the original question.)
    """
    words = _Q_STOP.sub(" ", q).split()
    return " ".join(w for w in words if len(w) > 1) or q


def _wiki_full_extract(titles: list[str], chars: int = 1800) -> dict[str, str]:
    """Full plain-text article extracts, batched in one API call.

    The REST summary endpoint only returns the intro — winners/scores often
    live deeper in the body, which is where the brain starved.
    """
    try:
        t = requests.utils.quote(" | ".join(titles), safe="")
        p = subprocess.run(
            ["curl", "-s", "--max-time", "8",
             "https://en.wikipedia.org/w/api.php?action=query&prop=extracts"
             "&explaintext=1&redirects=1&format=json&titles=" + t],
            capture_output=True, text=True, timeout=10,
        )
        pages = json.loads(p.stdout).get("query", {}).get("pages", {})
        return {pg.get("title", ""): pg.get("extract", "")
                for pg in pages.values() if isinstance(pg, dict)}
    except Exception:
        return {}


def _wiki_facts(query: str) -> str | None:
    """Wikipedia full-text search -> deep article extracts. Keyless, no captcha."""
    try:
        for q in (_keywords(query), query):  # keywords first, raw as fallback
            if not q:
                continue
            p = subprocess.run(
                ["curl", "-s", "--max-time", "8",
                 "https://en.wikipedia.org/w/api.php?action=query&list=search"
                 "&format=json&srlimit=5&srsearch=" + requests.utils.quote(q)],
                capture_output=True, text=True, timeout=10,
            )
            hits = json.loads(p.stdout).get("query", {}).get("search", [])
            if hits:
                break
        else:
            return None
        # drop noise pages UNLESS the user explicitly asked about them
        keep = [h for h in hits if not _WIKI_NOISE.search(h["title"])]
        top = (keep or hits)[:3]
        extracts = _wiki_full_extract([h["title"] for h in top])
        parts = []
        for h in top:
            ex = extracts.get(h["title"], "")
            if not ex:
                continue
            body = ex[:1800]
            # harvest winner/score sentences from the FULL article — this is
            # the detail intros leave out and brains hallucinate without
            extra = ""
            for s in re.split(r"(?<=[.!?])\s+", ex):
                if _RESULT_CUE.search(s) and len(s) < 300:
                    extra += " " + s.strip()
                    if len(extra) > 500:
                        break
            extra = extra.strip()
            if extra and extra.lower() not in body.lower():
                body += " … " + extra
            parts.append(f"{h['title']}: {body}")
        return "\n\n".join(parts) or None
    except Exception:
        return None


def _ddg_results(query: str, max_results: int) -> str | None:
    """DDG lite via curl (works when their bot filter isn't challenging us)."""
    try:
        p = subprocess.run(
            ["curl", "-s", "--max-time", "10", "-A",
             "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
             "https://lite.duckduckgo.com/lite/?q=" + requests.utils.quote(query)],
            capture_output=True, text=True, timeout=12,
        )
        txt = p.stdout
        if p.returncode != 0 or "result-link" not in txt:
            return None
        # tolerant parse: result links + snippets (DDG lite uses single quotes)
        links = re.findall(r"<a[^>]*class=['\"]result-link['\"][^>]*>(.*?)</a>", txt, re.S)
        snippets = re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", txt, re.S)
        if not links:
            # fallback: any anchors that look like results
            links = re.findall(r'<a[^>]*href="http[^"]*"[^>]*>(.*?)</a>', txt, re.S)

        def clean(s):
            s = re.sub(r"<[^>]+>", "", s)
            return html_mod.unescape(s).strip()

        parts = []
        for i in range(min(max_results, max(len(links), len(snippets)))):
            title = clean(links[i]) if i < len(links) else ""
            snip = clean(snippets[i]) if i < len(snippets) else ""
            if title or snip:
                parts.append(f"- {title}: {snip}".strip("- ").strip(":"))
        return "\n".join(parts) if parts else None
    except Exception:
        return None


_TEMPORAL = re.compile(
    r"\b(last|latest|previous|recent|next|upcoming|current|most recent|won)\b", re.I)
_YEAR = re.compile(r"\b(19|20)\d{2}\b")


def _anchor_years(q: str) -> str:
    """Temporal anchoring: 'last/next X' asked in 2026 must rank the 2026
    edition above 2018's. Wikipedia search has no recency sense, so we lend
    it ours. (For 'next' questions the brain reasons from its injected
    today-date: the anchored page says the current edition concluded, so
    'next' = the following one.)
    """
    if not _TEMPORAL.search(q) or _YEAR.search(q):
        return q
    return f"{q} {datetime.date.today().year}"


def web_search(query: str, max_results: int = 5) -> str | None:
    """Facts pipeline: Wikipedia API first (reliable, keyless), DDG fallback."""
    q = _anchor_years(query)
    return _wiki_facts(q) or _ddg_results(q, max_results)


def clean_for_tts(text: str) -> str:
    """Strip markdown/code artifacts the brain might emit so TTS sounds human."""
    text = re.sub(r"```.*?```", "code", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"[*_#>|]+", " ", text)
    text = re.sub(r"\bhttps?://\S+", "a link", text)
    text = re.sub(r"\s+", " ", text).strip()
    # hard cap: spoken replies shouldn't be essays
    if len(text) > 300:
        text = text[:297].rsplit(" ", 1)[0] + "..."
    return text
