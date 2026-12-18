"""Canonical schema and column-mapping suggestions."""
import re

# Canonical transaction fields -> source-column synonyms (normalised: lowercase, alnum only).
TRANSACTION_FIELDS: dict[str, list[str]] = {
    "transaction_id": ["transactionid", "txnid", "txid", "tranid", "id", "transactionref", "utr"],
    "from_account_id": ["fromaccountid", "fromaccount", "sender", "senderaccount", "origacct",
                        "source", "sourceaccount", "payer", "debitaccount", "nameorig"],
    "to_account_id": ["toaccountid", "toaccount", "receiver", "receiveraccount", "beneacct",
                      "destination", "destaccount", "payee", "creditaccount", "namedest"],
    "timestamp": ["timestamp", "datetime", "date", "time", "trantimestamp", "transactiontime",
                  "txntime", "createdat", "valuedate"],
    "amount": ["amount", "baseamt", "amt", "value", "transactionamount", "txnamount"],
    "currency": ["currency", "ccy", "currencycode"],
    "transaction_type": ["transactiontype", "txtype", "type", "txntype"],
    "channel": ["channel", "transactionchannel", "paymentchannel", "mode", "paymentmode", "rail"],
    "status": ["status", "transactionstatus", "state"],
    "device_id": ["deviceid", "device", "devicefingerprint"],
    "merchant_id": ["merchantid", "merchant"],
    "reference": ["reference", "narration", "description", "remarks", "memo"],
}
REQUIRED_TRANSACTION_FIELDS = ["transaction_id", "from_account_id", "to_account_id", "timestamp", "amount"]

ACCOUNT_FIELDS: dict[str, list[str]] = {
    "account_id": ["accountid", "acctid", "account", "id"],
    "customer_id": ["customerid", "custid", "customer", "ownerid"],
    "account_type": ["accounttype", "accttype", "type"],
    "account_created_at": ["accountcreatedat", "createdat", "opendate", "opened", "openingdate"],
    "institution": ["institution", "bank", "bankid", "ifsc"],
    "country": ["country", "countrycode"],
    "currency": ["currency", "ccy"],
    "account_status": ["accountstatus", "status"],
    "device_id": ["deviceid", "device"],
}
REQUIRED_ACCOUNT_FIELDS = ["account_id"]

# AMLSim (IBM) transactions.csv. is_sar / alert_id are ground-truth labels: deliberately NOT
# mapped, so they can never reach detection inputs.
AMLSIM_TRANSACTIONS = {
    "transaction_id": "tran_id", "from_account_id": "orig_acct", "to_account_id": "bene_acct",
    "timestamp": "tran_timestamp", "amount": "base_amt", "transaction_type": "tx_type",
}
AMLSIM_LABEL_COLUMNS = {"is_sar", "alert_id"}

PRESETS = {"amlsim": AMLSIM_TRANSACTIONS}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def suggest_mapping(columns: list[str], kind: str = "transactions") -> dict[str, str]:
    """Best-effort canonical_field -> source_column. Exact names beat synonyms."""
    fields = TRANSACTION_FIELDS if kind == "transactions" else ACCOUNT_FIELDS
    norm = {_norm(c): c for c in columns}
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for field, synonyms in fields.items():
        for candidate in [_norm(field), *synonyms]:
            col = norm.get(candidate)
            if col and col not in used:
                mapping[field] = col
                used.add(col)
                break
    if kind == "transactions" and detect_preset(columns):
        mapping = dict(AMLSIM_TRANSACTIONS)
    return mapping


def detect_preset(columns: list[str]) -> str | None:
    return "amlsim" if set(AMLSIM_TRANSACTIONS.values()) <= set(columns) else None
