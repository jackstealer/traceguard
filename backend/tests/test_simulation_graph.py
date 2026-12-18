from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.models import SimulationGroundTruth, Transaction
from app.services.graph_engine import engine
from tests.conftest import auth

SMALL = {"preset": "small", "seed": 11, "n_normal_transactions": 2500}


def gen(client, token, **kw):
    r = client.post("/api/simulator/generate", headers=auth(token), json={**SMALL, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_scenario7_same_seed_reproducible(client, admin_token):
    a, b = gen(client, admin_token), gen(client, admin_token)
    assert a["experiment"]["data_fingerprint"] == b["experiment"]["data_fingerprint"]
    assert a["transactions"] == b["transactions"]
    c = gen(client, admin_token, seed=12)
    assert c["experiment"]["data_fingerprint"] != a["experiment"]["data_fingerprint"]
    with SessionLocal() as db:
        ta = db.scalars(select(Transaction.transaction_id).where(Transaction.dataset_id == a["dataset_id"]).order_by(Transaction.transaction_id)).all()
        tb = db.scalars(select(Transaction.transaction_id).where(Transaction.dataset_id == b["dataset_id"]).order_by(Transaction.transaction_id)).all()
        assert ta == tb
        labels = db.scalar(select(func.count(SimulationGroundTruth.id)).where(
            SimulationGroundTruth.experiment_id == a["experiment"]["id"]))
        assert labels > 0


def test_ground_truth_never_in_transaction_data(client, admin_token):
    a = gen(client, admin_token)
    with SessionLocal() as db:
        metas = db.scalars(select(Transaction.meta).where(Transaction.dataset_id == a["dataset_id"])).all()
    assert all(not m for m in metas)  # generator writes no metadata, so nothing can leak through it


def test_generator_validation_errors(client, admin_token):
    r = client.post("/api/simulator/generate", headers=auth(admin_token), json={"n_accounts": 5})
    assert r.status_code == 400
    r = client.post("/api/simulator/generate", headers=auth(admin_token), json={"patterns": {"nonsense": 1}})
    assert r.status_code == 400


def test_graph_endpoints_on_synthetic_data(client, admin_token):
    ds = gen(client, admin_token)["dataset_id"]
    h = auth(admin_token)
    m = client.get(f"/api/graph/metrics?dataset_id={ds}", headers=h).json()
    assert m["nodes"] > 100 and m["edges"] > 100 and m["strongly_connected_groups"] >= 2  # cycle patterns
    net = client.get(f"/api/graph/network?dataset_id={ds}&limit=50", headers=h).json()
    assert len([n for n in net["nodes"] if n["kind"] == "account"]) == 50 and net["truncated"]
    # chain pattern accounts L<pid>-00 -> L<pid>-01 -> ... are connected by a time-respecting path
    p = client.get(f"/api/graph/paths?dataset_id={ds}&source=LCH000-00&target=LCH000-03&max_hops=4", headers=h).json()
    assert p["paths"] and p["paths"][0]["time_respecting"]
    nb = client.get(f"/api/graph/neighborhood/LCH000-01?dataset_id={ds}&hops=1", headers=h).json()
    labels = {n["label"] for n in nb["nodes"]}
    assert {"LCH000-00", "LCH000-01", "LCH000-02"} <= labels
    flow = client.get(f"/api/graph/flow/LCH000-00?dataset_id={ds}&hops=5&window_hours=48", headers=h).json()
    assert {"LCH000-03"} <= {n["label"] for n in flow["nodes"]}
    dev = client.get(f"/api/graph/neighborhood/XFI000-00?dataset_id={ds}&hops=1&include_devices=true", headers=h).json()
    assert any(n["kind"] == "device" and n["account_count"] == 2 for n in dev["nodes"])
    snaps = client.get(f"/api/graph/snapshots?dataset_id={ds}", headers=h).json()
    assert snaps[-1]["cumulative_accounts"] >= snaps[0]["cumulative_accounts"]
    assert client.get(f"/api/graph/neighborhood/NOPE?dataset_id={ds}", headers=h).status_code == 404


def test_graph_cache_invalidated_on_version_change(client, admin_token):
    ds = gen(client, admin_token)["dataset_id"]
    with SessionLocal() as db:
        b1 = engine.load(db, ds)
        assert engine.load(db, ds) is b1
        from app.models import Dataset
        d = db.get(Dataset, ds)
        d.version += 1
        db.commit()
        assert engine.load(db, ds) is not b1
