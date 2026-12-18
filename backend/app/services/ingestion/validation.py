"""Row validation and normalisation. Nothing is dropped silently: every rejected row gets
at least one error entry with its row number, field, code and the offending value."""
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from app.services.ingestion.mapping import (
    REQUIRED_ACCOUNT_FIELDS, REQUIRED_TRANSACTION_FIELDS, _norm,
)

ISO_CURRENCIES = set("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN
BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS
GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW
KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD
NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD
SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES
VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL
""".split())

STATUS_MAP = {
    "completed": "completed", "complete": "completed", "success": "completed", "successful": "completed",
    "settled": "completed", "posted": "completed", "ok": "completed",
    "pending": "pending", "processing": "pending", "initiated": "pending",
    "failed": "failed", "failure": "failed", "declined": "failed", "rejected": "failed",
    "reversed": "reversed", "refunded": "reversed", "chargeback": "reversed",
    "cancelled": "cancelled", "canceled": "cancelled",
}

CHANNEL_MAP = {
    "upi": "UPI", "imps": "IMPS", "neft": "NEFT", "rtgs": "RTGS", "wallet": "WALLET",
    "wallettransfer": "WALLET", "banktransfer": "BANK_TRANSFER", "transfer": "BANK_TRANSFER",
    "wire": "BANK_TRANSFER", "ach": "BANK_TRANSFER", "card": "CARD", "debitcard": "CARD",
    "creditcard": "CARD", "cash": "CASH", "atm": "CASH", "cheque": "CHEQUE", "check": "CHEQUE",
}

# Columns that look like ground-truth labels. They are excluded from stored metadata so a
# label can never leak into detection features.
LABEL_COLUMNS = {"issar", "isfraud", "isflaggedfraud", "label", "alertid", "fraud", "groundtruth",
                 "issuspicious", "target"}

AWARE_RE = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")


@dataclass
class ValidationResult:
    records: list[dict]
    errors: list[dict]
    total_rows: int
    warnings: list[str] = field(default_factory=list)
    excluded_columns: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        rejected_rows = len({e["row"] for e in self.errors})
        return {
            "total_rows": self.total_rows,
            "valid_rows": len(self.records),
            "rejected_rows": rejected_rows,
            "error_counts": dict(Counter(e["code"] for e in self.errors)),
            "warnings": self.warnings,
            "excluded_label_columns": self.excluded_columns,
        }


def parse_timestamps(values: pd.Series, source_tz: str) -> pd.Series:
    """Strings -> UTC timestamps (NaT when unparseable). Naive values are interpreted in
    source_tz; values with an offset keep their own offset."""
    s = values.fillna("").astype(str).str.strip()
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns, UTC]")
    epoch = s.str.fullmatch(r"\d{9,13}(\.\d+)?")
    if epoch.any():
        nums = pd.to_numeric(s[epoch])
        seconds = nums.where(nums <= 1e11, nums / 1000)  # 13-digit values are milliseconds
        out[epoch] = pd.to_datetime(seconds, unit="s", utc=True)
    rest = ~epoch & (s != "")
    aware = rest & s.str.contains(AWARE_RE)
    naive = rest & ~aware
    if aware.any():
        out[aware] = pd.to_datetime(s[aware], errors="coerce", utc=True, format="mixed")
    if naive.any():
        parsed = pd.to_datetime(s[naive], errors="coerce", format="mixed")
        out[naive] = parsed.dt.tz_localize(source_tz, ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
    return out


def parse_amount(raw: str) -> Decimal | None:
    cleaned = re.sub(r"[,\s₹$€£]", "", raw or "")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    return value.quantize(Decimal("0.0001"))


def _cell(row: dict, mapping: dict, key: str) -> str:
    col = mapping.get(key)
    if not col:
        return ""
    value = row.get(col)
    return "" if value is None or (isinstance(value, float) and pd.isna(value)) else str(value).strip()


def validate_transactions(df: pd.DataFrame, mapping: dict[str, str], *, default_currency: str = "INR",
                          source_timezone: str = "UTC", row_offset: int = 0,
                          seen_ids: set[str] | None = None) -> ValidationResult:
    """Validate one frame. For streaming, call once per chunk with the running row_offset and a
    shared seen_ids set so duplicate detection spans the whole file."""
    missing = [f for f in REQUIRED_TRANSACTION_FIELDS if not mapping.get(f)]
    if missing:
        raise ValueError(f"Mapping is missing required fields: {', '.join(missing)}")
    unknown_cols = [c for c in mapping.values() if c not in df.columns]
    if unknown_cols:
        raise ValueError(f"Mapped columns not in file: {', '.join(unknown_cols)}")
    try:
        ZoneInfo(source_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unknown timezone '{source_timezone}'")
    default_currency = default_currency.upper()
    if default_currency not in ISO_CURRENCIES:
        raise ValueError(f"Unknown default currency '{default_currency}'")

    mapped_cols = set(mapping.values())
    excluded = [c for c in df.columns if _norm(c) in LABEL_COLUMNS and c not in mapped_cols]
    extra_cols = [c for c in df.columns if c not in mapped_cols and c not in excluded]
    timestamps = parse_timestamps(df[mapping["timestamp"]], source_timezone)

    records, errors, warnings = [], [], []
    seen_ids = set() if seen_ids is None else seen_ids
    unknown_channels: Counter = Counter()

    for idx, row in enumerate(df.to_dict("records")):
        row_no = row_offset + idx + 1
        errs = []

        def err(field_: str, code: str, msg: str, value=""):
            errs.append({"row": row_no, "field": field_, "code": code, "message": msg, "value": str(value)[:200]})

        tx_id = _cell(row, mapping, "transaction_id")
        src = _cell(row, mapping, "from_account_id")
        dst = _cell(row, mapping, "to_account_id")
        if not tx_id:
            err("transaction_id", "missing_transaction_id", "Transaction ID is empty")
        elif len(tx_id) > 128:
            err("transaction_id", "invalid_transaction_id", "Transaction ID longer than 128 characters", tx_id)
        elif tx_id in seen_ids:
            err("transaction_id", "duplicate_transaction", "Duplicate transaction ID within file", tx_id)
        if not src:
            err("from_account_id", "missing_account_reference", "Source account is empty")
        if not dst:
            err("to_account_id", "missing_account_reference", "Destination account is empty")
        if src and dst and src == dst:
            err("to_account_id", "invalid_account_relationship", "Source and destination accounts are identical", src)
        for f, v in (("from_account_id", src), ("to_account_id", dst)):
            if len(v) > 128:
                err(f, "invalid_account_reference", "Account ID longer than 128 characters", v)

        ts = timestamps.iloc[idx]
        raw_ts = _cell(row, mapping, "timestamp")
        if pd.isna(ts):
            err("timestamp", "invalid_timestamp", "Timestamp missing or not parseable", raw_ts)

        raw_amount = _cell(row, mapping, "amount")
        amount = parse_amount(raw_amount)
        if amount is None:
            err("amount", "invalid_amount", "Amount is not a number", raw_amount)
        elif amount <= 0:
            err("amount", "invalid_amount", "Amount must be greater than zero", raw_amount)
        elif amount >= Decimal("1e16"):
            err("amount", "invalid_amount", "Amount exceeds supported range", raw_amount)

        currency = (_cell(row, mapping, "currency") or default_currency).upper()
        if currency not in ISO_CURRENCIES:
            err("currency", "unknown_currency", "Not an ISO 4217 currency code", currency)

        raw_status = _cell(row, mapping, "status")
        status = STATUS_MAP.get(_norm(raw_status), None) if raw_status else "completed"
        if status is None:
            err("status", "invalid_status", "Unrecognised transaction status", raw_status)

        raw_channel = _cell(row, mapping, "channel")
        channel = None
        if raw_channel:
            channel = CHANNEL_MAP.get(_norm(raw_channel))
            if channel is None:
                channel = raw_channel.upper()[:32]
                unknown_channels[channel] += 1

        if errs:
            errors.extend(errs)
            continue
        seen_ids.add(tx_id)
        meta = {c: str(row[c]) for c in extra_cols if row.get(c) is not None and not pd.isna(row.get(c))}
        records.append({
            "transaction_id": tx_id,
            "source_record_id": f"row:{row_no}",
            "from_account": src,
            "to_account": dst,
            "timestamp": ts.to_pydatetime(),
            "source_timezone": None if AWARE_RE.search(raw_ts) else source_timezone,
            "amount": amount,
            "currency": currency,
            "transaction_type": (_cell(row, mapping, "transaction_type") or None),
            "channel": channel,
            "status": status,
            "device": _cell(row, mapping, "device_id") or None,
            "merchant": _cell(row, mapping, "merchant_id") or None,
            "reference": (_cell(row, mapping, "reference") or None),
            "meta": meta,
        })

    if unknown_channels:
        warnings.append("Unrecognised channels kept as given: " +
                        ", ".join(f"{k} ({v})" for k, v in unknown_channels.most_common(10)))
    if excluded:
        warnings.append("Columns that look like ground-truth labels were excluded: " + ", ".join(excluded))
    return ValidationResult(records, errors, len(df), warnings, excluded)


def validate_accounts(df: pd.DataFrame, mapping: dict[str, str], *, source_timezone: str = "UTC",
                      row_offset: int = 0, seen_ids: set[str] | None = None) -> ValidationResult:
    if not mapping.get("account_id"):
        raise ValueError(f"Mapping is missing required fields: {', '.join(REQUIRED_ACCOUNT_FIELDS)}")
    created = (parse_timestamps(df[mapping["account_created_at"]], source_timezone)
               if mapping.get("account_created_at") else None)
    records, errors = [], []
    seen = set() if seen_ids is None else seen_ids
    for idx, row in enumerate(df.to_dict("records")):
        row_no = row_offset + idx + 1
        acc = _cell(row, mapping, "account_id")
        errs = []
        if not acc:
            errs.append({"row": row_no, "field": "account_id", "code": "missing_account_reference",
                         "message": "Account ID is empty", "value": ""})
        elif acc in seen:
            errs.append({"row": row_no, "field": "account_id", "code": "duplicate_account",
                         "message": "Duplicate account ID within file", "value": acc})
        currency = _cell(row, mapping, "currency").upper() or None
        if currency and currency not in ISO_CURRENCIES:
            errs.append({"row": row_no, "field": "currency", "code": "unknown_currency",
                         "message": "Not an ISO 4217 currency code", "value": currency})
        raw_created = _cell(row, mapping, "account_created_at")
        created_at = None
        if created is not None and raw_created:
            if pd.isna(created.iloc[idx]):
                errs.append({"row": row_no, "field": "account_created_at", "code": "invalid_timestamp",
                             "message": "Account creation date not parseable", "value": raw_created})
            else:
                created_at = created.iloc[idx].to_pydatetime()
        if errs:
            errors.extend(errs)
            continue
        seen.add(acc)
        country = _cell(row, mapping, "country").upper()[:2] or None
        records.append({
            "account": acc,
            "customer": _cell(row, mapping, "customer_id") or None,
            "account_type": (_cell(row, mapping, "account_type").lower() or None),
            "account_created_at": created_at,
            "institution": _cell(row, mapping, "institution") or None,
            "country": country,
            "currency": currency,
            "account_status": (_cell(row, mapping, "account_status").lower() or None),
            "device": _cell(row, mapping, "device_id") or None,
        })
    return ValidationResult(records, errors, len(df))
