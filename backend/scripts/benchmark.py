"""Measure generation, import, graph build, detection and evaluation time.
Usage: python scripts/benchmark.py [preset ...]   (default: small medium large)
Uses DATABASE_URL from the environment/.env, so run it against a scratch database."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.db import SessionLocal  # noqa: E402
from app.services.detection.runner import run_detection  # noqa: E402
from app.services.evaluation.metrics import evaluate  # noqa: E402
from app.services.graph_engine import cache, engine  # noqa: E402
from app.services.simulation.generator import PRESETS, SimConfig  # noqa: E402
from app.services.simulation.service import create_synthetic_dataset  # noqa: E402

for preset in sys.argv[1:] or ["small", "medium", "large"]:
    db = SessionLocal()
    t = time.perf_counter()
    ds, exp = create_synthetic_dataset(db, None, SimConfig(seed=7, **PRESETS[preset]), f"benchmark-{preset}")
    t_gen = time.perf_counter() - t
    cache.invalidate(ds.id)
    t = time.perf_counter()
    b = engine.load(db, ds.id)
    t_graph = time.perf_counter() - t
    t = time.perf_counter()
    engine.metrics(b)
    t_metrics = time.perf_counter() - t
    t = time.perf_counter()
    run = run_detection(db, ds.id, None)
    t_detect = time.perf_counter() - t
    t = time.perf_counter()
    ev = evaluate(db, exp, run)
    t_eval = time.perf_counter() - t
    m = ev["methods"]["combined_alerts"]
    print(f"{preset:7s} tx={ds.row_count:>7} accounts={len(b.accounts):>5} generate+import={t_gen:6.1f}s graph_load={t_graph:5.1f}s "
          f"graph_metrics={t_metrics:5.1f}s detection={t_detect:5.1f}s evaluation={t_eval:5.1f}s alerts={run.stats['alerts']} "
          f"precision={m['precision']:.3f} recall={m['recall']:.3f}", flush=True)
    db.close()
