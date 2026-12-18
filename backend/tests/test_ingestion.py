import io

from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.models import AuditEvent, Transaction
from tests.conftest import auth

GOOD = """txn_id,sender,receiver,timestamp,amount,currency,channel,status,device_id
T1,A1,A2,2024-01-05 10:00:00,1500.50,INR,UPI,success,D1
T2,A2,A3,2024-01-05T11:00:00+05:30,1499.00,INR,imps,completed,
T3,A3,A4,1704450000,100,INR,NEFT,pending,D1
"""

BAD = """txn_id,sender,receiver,timestamp,amount,currency,status
T1,A1,A2,2024-01-05 10:00:00,100,INR,completed
,A1,A2,2024-01-05 10:00:00,100,INR,completed
T3,,A2,2024-01-05 10:00:00,100,INR,completed
T4,A1,A2,not-a-date,100,INR,completed
T5,A1,A2,2024-01-05 10:00:00,-5,INR,completed
T6,A1,A2,2024-01-05 10:00:00,abc,INR,completed
T7,A1,A2,2024-01-05 10:00:00,100,XYZ,completed
T8,A1,A2,2024-01-05 10:00:00,100,INR,exploded
T1,A1,A2,2024-01-05 10:00:00,100,INR,completed
T10,A1,A1,2024-01-05 10:00:00,100,INR,completed
"""

AMLSIM = """tran_id,orig_acct,bene_acct,tx_type,base_amt,tran_timestamp,is_sar,alert_id
1,100,200,TRANSFER,500.0,2017-01-01T00:00:00Z,True,7
2,200,300,TRANSFER,490.0,2017-01-02T00:00:00Z,False,-1
"""


def make_dataset(client, token, name="d"):
    return client.post("/api/datasets", json={"name": name}, headers=auth(token)).json()["id"]


def upload(client, token, ds, text, name="f.csv", kind="transactions"):
    return client.post(f"/api/datasets/{ds}/uploads", headers=auth(token), data={"kind": kind},
                       files={"file": (name, io.BytesIO(text.encode()), "text/csv")})


def run_import(client, token, ds, text, mapping=None, **opts):
    up = upload(client, token, ds, text).json()
    job = up["job_id"]
    v = client.post(f"/api/datasets/{ds}/imports/{job}/validate", headers=auth(token),
                    json={"mapping": mapping or up["suggested_mapping"], **opts})
    c = client.post(f"/api/datasets/{ds}/imports/{job}/confirm", headers=auth(token))
    return up, v.json(), c.json()


def test_upload_preview_and_auto_mapping(client, admin_token):
    ds = make_dataset(client, admin_token)
    r = upload(client, admin_token, ds, GOOD)
    assert r.status_code == 201
    m = r.json()["suggested_mapping"]
    assert m["transaction_id"] == "txn_id" and m["from_account_id"] == "sender"
    assert m["to_account_id"] == "receiver" and m["device_id"] == "device_id"
    assert len(r.json()["preview"]) == 3


def test_import_normalises_and_stores_utc(client, admin_token):
    ds = make_dataset(client, admin_token)
    _, v, c = run_import(client, admin_token, ds, GOOD, source_timezone="Asia/Kolkata")
    assert v["valid_rows"] == 3 and v["rejected_rows"] == 0
    assert c["inserted"] == 3
    txs = client.get(f"/api/transactions?dataset_id={ds}&sort=timestamp", headers=auth(admin_token)).json()
    by_id = {t["transaction_id"]: t for t in txs["items"]}
    assert by_id["T1"]["timestamp"].startswith("2024-01-05T04:30:00")  # 10:00 IST -> 04:30 UTC
    assert by_id["T2"]["timestamp"].startswith("2024-01-05T05:30:00")  # explicit offset honoured
    assert by_id["T1"]["status"] == "completed" and by_id["T2"]["channel"] == "IMPS"
    assert by_id["T3"]["status"] == "pending"
    assert by_id["T1"]["amount"] == "1500.5000"


def test_scenario4_malformed_rows_reported_not_imported(client, admin_token):
    ds = make_dataset(client, admin_token)
    _, v, c = run_import(client, admin_token, ds, BAD)
    assert v["total_rows"] == 10 and v["valid_rows"] == 1 and v["rejected_rows"] == 9
    codes = v["error_counts"]
    for code in ("missing_transaction_id", "missing_account_reference", "invalid_timestamp", "invalid_amount",
                 "unknown_currency", "invalid_status", "duplicate_transaction", "invalid_account_relationship"):
        assert code in codes, code
    assert c["inserted"] == 1
    report = client.get(f"/api/datasets/{ds}/imports/{v['job_id']}/report.csv", headers=auth(admin_token))
    assert report.status_code == 200 and "invalid_timestamp" in report.text and "not-a-date" in report.text
    q = client.get(f"/api/datasets/{ds}/quality", headers=auth(admin_token)).json()
    assert q["import_rows_rejected"] == 9 and q["transaction_count"] == 1


def test_reimport_is_idempotent(client, admin_token):
    ds = make_dataset(client, admin_token)
    run_import(client, admin_token, ds, GOOD)
    up, _, c = run_import(client, admin_token, ds, GOOD)
    assert up["already_imported_job_id"] is not None
    assert c["inserted"] == 0 and c["skipped_existing"] == 3
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Transaction.id)).where(Transaction.dataset_id == ds)) == 3


def test_amlsim_preset_excludes_labels(client, admin_token):
    ds = make_dataset(client, admin_token)
    up, v, c = run_import(client, admin_token, ds, AMLSIM, default_currency="USD", source_timezone="UTC")
    assert up["detected_preset"] == "amlsim"
    assert c["inserted"] == 2
    assert set(v["excluded_label_columns"]) == {"is_sar", "alert_id"}
    with SessionLocal() as db:
        metas = db.scalars(select(Transaction.meta).where(Transaction.dataset_id == ds)).all()
    assert all("is_sar" not in m and "alert_id" not in m for m in metas)


def test_rejects_bad_files_and_unauthorised(client, admin_token):
    ds = make_dataset(client, admin_token)
    assert upload(client, admin_token, ds, "x", name="evil.exe").status_code == 400
    assert upload(client, admin_token, ds, "not parquet", name="f.parquet").status_code == 400
    assert upload(client, admin_token, ds, "", name="f.csv").status_code == 400
    client.post("/api/auth/register", headers=auth(admin_token),
                json={"username": "viewer1", "password": "long-enough-pw", "role": "viewer"})
    tok = client.post("/api/auth/login", json={"username": "viewer1", "password": "long-enough-pw"}).json()["access_token"]
    assert upload(client, tok, ds, GOOD).status_code == 403


def test_missing_required_mapping_is_400(client, admin_token):
    ds = make_dataset(client, admin_token)
    up = upload(client, admin_token, ds, GOOD).json()
    r = client.post(f"/api/datasets/{ds}/imports/{up['job_id']}/validate", headers=auth(admin_token),
                    json={"mapping": {"transaction_id": "txn_id"}})
    assert r.status_code == 400 and "missing required" in r.json()["error"]["message"]


def test_accounts_file_and_delete_dataset(client, admin_token):
    ds = make_dataset(client, admin_token)
    run_import(client, admin_token, ds, GOOD)
    accounts = "account_id,customer_id,account_type,opened,country\nA1,C1,savings,2020-01-01,IN\nA9,C1,current,2021-02-02,IN\n"
    up = upload(client, admin_token, ds, accounts, kind="accounts").json()
    assert up["suggested_mapping"]["account_created_at"] == "opened"
    client.post(f"/api/datasets/{ds}/imports/{up['job_id']}/validate", headers=auth(admin_token),
                json={"mapping": up["suggested_mapping"]})
    c = client.post(f"/api/datasets/{ds}/imports/{up['job_id']}/confirm", headers=auth(admin_token)).json()
    assert c["accounts_upserted"] == 2
    d = client.get(f"/api/datasets/{ds}", headers=auth(admin_token)).json()
    assert d["account_count"] == 5
    r = client.delete(f"/api/datasets/{ds}", headers=auth(admin_token))
    assert r.status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Transaction.id))) == 0
        assert "dataset.deleted" in set(db.scalars(select(AuditEvent.action)))
