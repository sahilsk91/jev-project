"""Race STT variants over the corpus. Metric: WER (lower = better)."""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from eval_lib import run_variant, PHRASES  # noqa: E402

VARIANTS = [
    ("small.en", 1, False),
    ("small.en", 1, True),
    ("small.en", 5, True),
    ("base.en", 1, True),
    ("base.en", 5, True),
    ("tiny.en", 1, True),
]

results = []
for model, beam, prompt in VARIANTS:
    t0 = time.time()
    r = run_variant(model, beam, prompt, models=None)
    r["total_s"] = round(time.time() - t0, 1)
    results.append(r)
    print(f"{model:9s} beam={beam} prompt={prompt}: "
          f"WER={r['wer']:.3f}  lat={r['avg_latency_s']}s  "
          f"(race took {r['total_s']}s)", flush=True)

results.sort(key=lambda r: r["wer"])
(HERE / "results.tsv").write_text(
    "\n".join(json.dumps(r) for r in results))
print("\nRANKING (best first):")
for i, r in enumerate(results, 1):
    print(f"{i}. {r['model']} beam={r['beam']} prompt={r['prompt']} "
          f"-> WER {r['wer']:.3f} @ {r['avg_latency_s']}s/clip")
