"""Analytics, account intelligence, replay, copilot and reports."""
from datetime import datetime
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.core.ratelimit import limiter
from app.models import Account, Alert, Dataset, GeneratedReport, Investigation, User
from app.repositories.common import get_or_404, iso, page_params
from app.services import access, analytics, audit, copilot, efiling, entities, reports
from app.services import investigation as inv_svc
from app.services.graph_engine import engine
from app.services.graph_engine.engine import Filters

router = APIRouter(prefix="/api", tags=["insights"])


@router.get("/analytics/overview")
def overview(dataset_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    get_or_404(db, Dataset, dataset_id)
    return analytics.overview(db, dataset_id)


@router.get("/analytics/quality-monitor")
def quality_monitor(dataset_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return analytics.quality_monitor(db, dataset_id, access.visible_ids(db, user))


@router.get("/accounts")
def accounts(dataset_id: int, q: str | None = Query(default=None, max_length=128), page: int = 1, page_size: int = 50,
             db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    stmt = select(Account).where(Account.dataset_id == dataset_id)
    if q:
        stmt = stmt.where(Account.external_id.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    offset, limit = page_params(page, page_size)
    rows = db.scalars(stmt.order_by(Account.external_id).offset(offset).limit(limit)).all()
    b = engine.load(db, dataset_id)
    counts = pd.concat([b.tx.src, b.tx.dst]).value_counts()
    flagged = {x for al in db.scalars(select(Alert).where(Alert.dataset_id == dataset_id)) for x in al.account_ids}
    return {"total": total, "items": [{"id": a.id, "external_id": a.external_id, "account_type": a.account_type,
                                       "institution": a.institution, "country": a.country,
                                       "transactions": int(counts.get(a.id, 0)), "in_alerts": a.id in flagged} for a in rows]}


@router.get("/accounts/{account_id}/profile")
def profile(account_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    acc = get_or_404(db, Account, account_id, "Account")
    access.check(db, user, acc.dataset_id, "Account")
    return analytics.account_profile(db, acc.dataset_id, acc.id)


@router.get("/accounts/{account_id}/matches")
def entity_matches(account_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """The same party in other datasets (or other accounts of the same customer): entity resolution."""
    acc = get_or_404(db, Account, account_id, "Account")
    access.check(db, user, acc.dataset_id, "Account")
    return entities.matches(db, acc, access.visible_ids(db, user))


@router.get("/accounts/lookup")
def lookup(dataset_id: int, external_id: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    pk = db.scalar(select(Account.id).where(Account.dataset_id == dataset_id, Account.external_id == external_id))
    if pk is None:
        raise HTTPException(404, f"Account '{external_id}' not found in dataset {dataset_id}")
    return {"id": pk}


@router.get("/replay")
def replay(dataset_id: int | None = None, account: str | None = None, investigation_id: int | None = None,
           hops: int = Query(2, ge=0, le=5), window_hours: float = Query(72, gt=0, le=720),
           date_from: datetime | None = None, date_to: datetime | None = None, channel: str | None = None,
           limit: int = Query(1000, ge=1, le=3000), db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """Chronological transaction events for an account (its own transactions plus money traced
    onward) or for an investigation (all evidence transactions)."""
    if investigation_id:
        if user.role.name == "viewer":
            raise HTTPException(403, "Viewers cannot open investigations")
        inv = get_or_404(db, Investigation, investigation_id, "Investigation")
        access.check(db, user, inv.dataset_id, "Investigation")
        if inv.dataset_id is None:
            raise HTTPException(409, "The dataset behind this investigation was deleted")
        dataset_id = inv.dataset_id
        _, accounts_, tx_ids = inv_svc.involved(db, inv)
        b = engine.load(db, dataset_id)
        tx = b.tx[b.tx.id.isin(tx_ids)]
        focus = set(accounts_)
    elif account and dataset_id:
        b = engine.load(db, dataset_id)
        pk = b.pk(account)
        if pk is None:
            raise HTTPException(404, f"Account '{account}' not found")
        f = Filters(date_from, date_to, channel=channel)
        direct = engine.apply_filters(b, f)
        direct = direct[(direct.src == pk) | (direct.dst == pk)]
        flow_ids = engine.trace_flow(b, pk, hops, window_hours, f)["transaction_ids"] if hops else []
        tx = b.tx[b.tx.id.isin(set(direct.id) | set(flow_ids))]
        focus = {pk}
    else:
        raise HTTPException(400, "Provide investigation_id, or dataset_id and account")
    f = Filters(date_from, date_to, channel=channel, status=None)
    tx = engine.filter_frame(tx, b.accounts, f)
    tx = tx.sort_values(["ts", "id"]).head(limit)
    dataset = db.get(Dataset, dataset_id)
    events = [{"seq": i, "id": int(r.id), "transaction_id": r.transaction_id, "from_id": f"a{r.src}", "from_account": b.ext(r.src),
               "to_id": f"a{r.dst}", "to_account": b.ext(r.dst), "timestamp": r.ts.isoformat(), "amount": round(float(r.amount), 2),
               "currency": r.currency, "channel": r.channel, "status": r.status, "dataset": dataset.name}
              for i, r in enumerate(tx.itertuples())]
    nodes = set(tx.src.astype(int)) | set(tx.dst.astype(int)) | focus
    return {"dataset_id": dataset_id, "events": events, "truncated": len(events) >= limit,
            **engine.serialize(b, tx, nodes, focus), "focus": [f"a{x}" for x in focus],
            "channels": sorted(c for c in tx.channel.dropna().unique())}


class CopilotIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    dataset_id: int | None = None
    alert_id: int | None = None
    investigation_id: int | None = None
    account: str | None = Field(default=None, max_length=128)


@router.post("/copilot/query", dependencies=[Depends(limiter("copilot", 30, 60))])
def copilot_query(body: CopilotIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    if body.investigation_id and user.role.name == "viewer":
        raise HTTPException(403, "Viewers cannot open investigations")
    if body.alert_id and (al := db.get(Alert, body.alert_id)) is not None:
        access.check(db, user, al.dataset_id, "Alert")
    if body.investigation_id and (iv := db.get(Investigation, body.investigation_id)) is not None:
        access.check(db, user, iv.dataset_id, "Investigation")
    access.check(db, user, body.dataset_id)
    return copilot.answer(db, body.question, body.alert_id, body.investigation_id, body.account, body.dataset_id)


class ReportIn(BaseModel):
    investigation_id: int
    # str / sar = FIU-IND STR / FinCEN SAR drafts; str_pack / sar_xml = submission files (FINGate pack / SAR XML)
    format: Literal["pdf", "csv", "json", "str", "sar", "str_pack", "sar_xml"] = "pdf"


def report_out(r: GeneratedReport, users: dict) -> dict:
    return {"id": r.id, "investigation_id": r.investigation_id, "format": r.format, "report_version": r.report_version,
            "sha256": r.content_hash, "generated_by": users.get(r.generated_by), "created_at": iso(r.created_at),
            "acknowledgement": r.acknowledgement}


@router.post("/reports/generate", status_code=201)
def generate_report(body: ReportIn, db: Session = Depends(get_db), user: User = Depends(require_role("reviewer"))) -> dict:
    inv = get_or_404(db, Investigation, body.investigation_id, "Investigation")
    access.check(db, user, inv.dataset_id, "Investigation")
    try:
        rep = reports.generate(db, inv, body.format, user)
    except efiling.Incomplete as e:
        db.rollback()
        raise HTTPException(422, {"message": "The filing is incomplete", "problems": e.problems}) from e
    return report_out(rep, {user.id: user.username})


class FilingIn(BaseModel):
    regime: Literal["fincen_sar", "fiu_ind_str"]
    values: dict[str, str | bool | None] = Field(default_factory=dict, max_length=2000)


def _filing(db: Session, inv: Investigation, user: User, regime: str) -> dict:
    payload = reports.build_payload(db, inv, 0, user)
    fields, values = efiling.merged(payload, regime, (inv.filing_data or {}).get(regime))
    return {"investigation_id": inv.id, "regime": regime, "fields": fields,
            "problems": efiling.missing(payload, regime, values),
            "concluded": inv.conclusion == "warrants_escalation"}


@router.get("/investigations/{investigation_id}/filing")
def get_filing(investigation_id: int, regime: Literal["fincen_sar", "fiu_ind_str"], db: Session = Depends(get_db),
               user: User = Depends(require_role("reviewer"))) -> dict:
    inv = get_or_404(db, Investigation, investigation_id, "Investigation")
    access.check(db, user, inv.dataset_id, "Investigation")
    return _filing(db, inv, user, regime)


@router.put("/investigations/{investigation_id}/filing")
def save_filing(investigation_id: int, body: FilingIn, db: Session = Depends(get_db),
                user: User = Depends(require_role("reviewer"))) -> dict:
    inv = get_or_404(db, Investigation, investigation_id, "Investigation")
    access.check(db, user, inv.dataset_id, "Investigation")
    keys = {f["key"] for f in efiling.form(reports.build_payload(db, inv, 0, user), body.regime)}
    clean = {k: (v if isinstance(v, bool) or v is None else str(v)[:20000]) for k, v in body.values.items() if k in keys}
    inv.filing_data = {**(inv.filing_data or {}), body.regime: clean}  # new dict: the encrypted column is not mutation-tracked
    audit.record(db, user, "filing.saved", "investigation", inv.id, regime=body.regime, fields=len(clean))
    db.commit()
    return _filing(db, inv, user, body.regime)


@router.get("/reports")
def list_reports(investigation_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(require_role("reviewer"))) -> list[dict]:
    stmt = select(GeneratedReport).order_by(GeneratedReport.id.desc())
    if (vis := access.visible_ids(db, user)) is not None:
        stmt = stmt.where(GeneratedReport.investigation_id.in_(
            select(Investigation.id).where(Investigation.dataset_id.in_(vis))))
    if investigation_id:
        stmt = stmt.where(GeneratedReport.investigation_id == investigation_id)
    users = dict(db.execute(select(User.id, User.username)).all())
    return [report_out(r, users) for r in db.scalars(stmt.limit(500))]


@router.get("/reports/{report_id}")
def download_report(report_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("reviewer"))) -> FileResponse:
    r = get_or_404(db, GeneratedReport, report_id, "Report")
    if (inv := db.get(Investigation, r.investigation_id)) is not None:
        access.check(db, user, inv.dataset_id, "Report")
    path = Path(r.file_path)
    if not path.exists():
        raise HTTPException(410, "Report file is no longer available (removed by retention); generate it again")
    media = {"pdf": "application/pdf", "csv": "text/csv", "sar_xml": "application/xml",
             "str_pack": "application/zip"}.get(r.format, "application/json")
    return FileResponse(path, media_type=media, filename=path.name)


@router.post("/reports/{report_id}/acknowledgement")
async def import_acknowledgement(report_id: int, file: UploadFile = File(...), db: Session = Depends(get_db),
                                 user: User = Depends(require_role("reviewer"))) -> dict:
    """Attach the acknowledgement FinCEN returns for an uploaded SAR batch: BSA ID, status and any errors."""
    r = get_or_404(db, GeneratedReport, report_id, "Report")
    if (inv := db.get(Investigation, r.investigation_id)) is not None:
        access.check(db, user, inv.dataset_id, "Report")
    if r.format != "sar_xml":
        raise HTTPException(400, "Acknowledgements apply to FinCEN SAR XML filings")
    raw = await file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(413, "Acknowledgement file is larger than 5 MB")
    try:
        ack = efiling.parse_acknowledgement(raw)
    except efiling.Incomplete as e:
        raise HTTPException(422, {"message": "The acknowledgement could not be read", "problems": e.problems}) from e
    r.acknowledgement = ack
    audit.record(db, user, "filing.acknowledged", "investigation", r.investigation_id, report_id=r.id,
                 bsa_id=ack["bsa_id"], accepted=ack["accepted"], errors=ack["error_count"])
    db.commit()
    return report_out(r, {r.generated_by: user.username} if r.generated_by == user.id else {})
