"""Headless JEV — same engine as the overlay, terminal only.

The overlay (python overlay.py) is the primary UI.
Run with:  ./run.sh
"""
from .agent import Agent


def main():
    a = Agent()
    a.boot()
    a.notify("JEV ready", "Click the JEV button to start a call.")
    print("✅ JEV ready. (mic muted — open a call to talk)", flush=True)
    print("   For the call overlay UI, run:  python overlay.py", flush=True)
    try:
        while True:
            a.session()
    except KeyboardInterrupt:
        a.close_mic()
        print("\nbye.")


if __name__ == "__main__":
    main()
