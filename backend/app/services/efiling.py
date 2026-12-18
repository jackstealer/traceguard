"""Submission files for regulators, built from an investigation plus fields a compliance officer completes.

* FinCEN SAR (US): one-filing batch XML (FormTypeCode SARX) following the FinCEN SAR XML Schema User
  Guide v1.6 (Aug 2021). Every file is validated against FinCEN's published batch schema
  (``efiling_xsd/fincen``) before it is released, so a file that leaves TraceGuard is schema-valid.
  FinCEN still applies its own business rules on upload; check the acknowledgement file.
* FIU-IND STR (India): a FINGate 2.0 report pack for banks: KYC profiles (KC1 individuals, KC2
  non-individuals), the General Transaction format (GT1) and Grounds of Suspicion (GS1), with column
  names from FIU-IND "Reporting Format - Introduction" v1.12 (tables 2, 3, 14 and 18-23). FIU-IND
  publishes the exact bulk-upload headers and code lists to registered reporting entities in the
  FINGate user manuals; check the first pack against that template before relying on it.

Nothing is submitted automatically: the officer downloads the file and uploads it through BSA E-Filing
or FINGate."""
import csv
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path

from lxml import etree

from app.core.config import get_settings
from app.services import regulatory

REGIMES = ("fincen_sar", "fiu_ind_str")
FC2 = "www.fincen.gov/base"
XSD = Path(__file__).parent / "efiling_xsd" / "fincen" / "EFL_SARXBatchSchema.xsd"


class Incomplete(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


# ---------------------------------------------------------------- code lists (FinCEN SAR guide)
REGULATORS = {"1": "Federal Reserve", "2": "FDIC", "3": "NCUA", "4": "OCC", "6": "SEC", "7": "IRS", "9": "CFTC",
              "13": "FHFA", "99": "Not applicable"}
ORG_TYPES = {"2": "Depository institution", "1": "Casino/Card club", "3": "Insurance company", "4": "MSB",
             "5": "Securities/Futures", "11": "Loan or finance company", "12": "Housing GSE", "999": "Other"}
SAR_SUBTYPES = {  # code: label (type = code // 100 for 3-digit codes, code // 1000 for X999 / 4-5 digit)
    "114": "Structuring: transaction(s) below CTR threshold", "1999": "Structuring: other",
    "701": "Terrorist financing: known or suspected terrorist", "312": "Fraud: wire transfer", "3999": "Fraud: other",
    "805": "Money laundering: suspicious EFT/wire transfers", "807": "Money laundering: suspicious use of multiple accounts",
    "809": "Money laundering: third-party transactions (straw-man)", "812": "Money laundering: transaction out of pattern for customer(s)",
    "821": "Money laundering: suspicious concerning the source of funds", "824": "Money laundering: funnel account",
    "8999": "Money laundering: other", "905": "Other: identity theft", "910": "Other: suspicious use of multiple locations",
    "911": "Other: two or more individuals working together", "920": "Other: account takeover",
    "925": "Other: transaction with no apparent economic, business, or lawful purpose",
    "928": "Other: transaction(s) involving foreign high risk jurisdiction", "9999": "Other suspicious activities: other",
}
INDICATOR_TO_SAR = {"fan_in": "824", "fan_out": "805", "chain": "805", "pass_through": "925", "cycle": "925",
                    "repeated_pair": "925", "velocity_spike": "812", "dormant_reactivation": "812",
                    "counterparty_surge": "812", "isolation_forest": "812", "shared_device": "807",
                    "new_connection_bridge": "807", "watchlist": "9999"}
TIN_TYPES = {"1": "SSN/ITIN", "2": "EIN", "9": "Foreign TIN"}
ID_TYPES = {"": "None / unknown", "5": "Driver's license/State ID", "6": "Passport", "7": "Alien registration",
            "999": "Other"}

# ---------------------------------------------------------------- FIU-IND choices (Reporting Format v1.12)
SUSPICION_DUE_TO = ["Proceeds of crime", "Unusual or complex transactions", "No economic rationale or bonafide purpose",
                    "Suspicion of financing of terrorism"]
INSTRUMENTS = ["Internet Banking", "Internal Transfer", "Cash", "Cheque", "DD", "POS", "Card", "Clearing House",
               "E-Commerce"]
ACCOUNT_STATUS = ["Active", "Dormant", "Closed", "Inactive", "Blocked", "Frozen"]
GENDERS = ["Male", "Female", "Transgender", "Other"]


def _subtype_type(code: str) -> str:
    n = int(code)
    if n % 1000 == 999:
        return str(n // 1000)
    return str(n // 100)


def _f(key, label, *, required=True, kind="text", value="", options=None, group="", help=""):
    d = {"key": key, "label": label, "required": required, "type": kind, "value": value, "group": group}
    if options is not None:
        d["options"] = options
    if help:
        d["help"] = help
    return d


def _subjects(p: dict) -> list[str]:
    return sorted({a["account"] for a in p["accounts"] if a.get("flagged")}) or sorted({a["account"] for a in p["accounts"]})[:1]


def _date(v) -> str:
    return str(v)[:10] if v else ""


def form(p: dict, regime: str) -> list[dict]:
    """Field specification for the officer form, pre-filled from settings and the investigation."""
    s = get_settings()
    ind = regulatory._indicators(p)
    txs = p["automated_findings"]["transactions"]
    narr = regulatory.narrative(p, ind)
    out: list[dict] = []
    if regime == "fincen_sar":
        usd = all((t.get("currency") or "USD") == "USD" for t in txs)
        total = sum(Decimal(str(t.get("amount") or 0)) for t in txs) if usd else None
        codes = sorted({INDICATOR_TO_SAR[i] for i in ind}) or ["812"]
        out += [
            _f("filing.type", "Type of filing", kind="select", value="initial", group="Filing",
               options=[{"value": "initial", "label": "Initial report"}, {"value": "correct", "label": "Correct/amend prior report"},
                        {"value": "continuing", "label": "Continuing activity report"}]),
            _f("filing.prior_bsa_id", "Prior report BSA ID (14 digits)", required=False, group="Filing",
               help="Required for corrections and continuing reports; 14 zeros if unknown."),
            _f("transmitter.name", "Transmitter legal name", value=s.reporting_entity_name, group="Transmitter"),
            _f("transmitter.tin", "Transmitter TIN (9 digits)", group="Transmitter"),
            _f("transmitter.tcc", "Transmitter Control Code (TCC)", group="Transmitter", help="Issued by FinCEN for batch filing, e.g. PBSA1234."),
            _f("transmitter.street", "Transmitter street address", group="Transmitter"),
            _f("transmitter.city", "Transmitter city", group="Transmitter"),
            _f("transmitter.state", "Transmitter state (2 letters)", group="Transmitter"),
            _f("transmitter.zip", "Transmitter ZIP code", group="Transmitter"),
            _f("transmitter.country", "Transmitter country (2 letters)", value="US", group="Transmitter"),
            _f("transmitter.phone", "Transmitter phone (digits)", group="Transmitter"),
            _f("transmitter.contact_name", "Transmitter contact name", value=s.principal_officer_name, group="Transmitter"),
            _f("filer.name", "Filing institution legal name", value=s.reporting_entity_name, group="Filing institution"),
            _f("filer.ein", "Filing institution EIN (9 digits)", value=re.sub(r"\D", "", s.reporting_entity_id)[:9], group="Filing institution"),
            _f("filer.regulator", "Primary federal regulator", kind="select", value="4", group="Filing institution",
               options=[{"value": k, "label": v} for k, v in REGULATORS.items()]),
            _f("filer.org_type", "Type of financial institution", kind="select", value="2", group="Filing institution",
               options=[{"value": k, "label": v} for k, v in ORG_TYPES.items()]),
            _f("filer.street", "Filer street address", group="Filing institution"),
            _f("filer.city", "Filer city", group="Filing institution"),
            _f("filer.state", "Filer state (2 letters)", group="Filing institution"),
            _f("filer.zip", "Filer ZIP code", group="Filing institution"),
            _f("filer.country", "Filer country (2 letters)", value="US", group="Filing institution"),
            _f("filer.contact_office", "Designated contact office", value=s.principal_officer_name, group="Filing institution"),
            _f("filer.contact_phone", "Contact office phone (digits)", value=re.sub(r"\D", "", s.principal_officer_phone), group="Filing institution"),
            _f("activity.from", "Activity from (date)", kind="date", value=_date(p["period"]["from"]), group="Suspicious activity"),
            _f("activity.to", "Activity to (date)", kind="date", required=False, value=_date(p["period"]["to"]), group="Suspicious activity"),
            _f("activity.total_usd", "Amount involved (whole US dollars)",
               value=str(total.quantize(Decimal(1), ROUND_HALF_UP)) if total is not None else "", group="Suspicious activity",
               help="" if usd else "Transactions are not all in USD: convert and enter the total."),
            _f("activity.codes", "Activity type codes (comma separated)", value=",".join(codes), group="Suspicious activity",
               help="Codes: " + "; ".join(f"{k} {v}" for k, v in SAR_SUBTYPES.items())),
            _f("activity.other_text", "Description when an 'other' code (x999) is used", required=False, group="Suspicious activity",
               value="Watchlist match" if "9999" in codes else ""),
            _f("narrative", "Narrative (Part V)", kind="textarea", value=narr, group="Narrative"),
        ]
        for i, acc in enumerate(_subjects(p)):
            g = f"Subject {i + 1} (account {acc})"
            k = f"subject.{i}."
            out += [_f(k + "is_entity", "Subject is an entity (not an individual)", kind="bool", required=False, value=False, group=g),
                    _f(k + "name", "Last name or entity legal name", group=g),
                    _f(k + "first_name", "First name (individuals)", required=False, group=g),
                    _f(k + "dob", "Date of birth", kind="date", required=False, group=g),
                    _f(k + "tin", "TIN", required=False, group=g),
                    _f(k + "tin_type", "TIN type", kind="select", value="1", group=g,
                       options=[{"value": a, "label": b} for a, b in TIN_TYPES.items()]),
                    _f(k + "id_type", "Form of identification", kind="select", required=False, value="", group=g,
                       options=[{"value": a, "label": b} for a, b in ID_TYPES.items()]),
                    _f(k + "id_number", "Identification number", required=False, group=g),
                    _f(k + "street", "Street address", required=False, group=g),
                    _f(k + "city", "City", required=False, group=g),
                    _f(k + "state", "State (2 letters)", required=False, group=g),
                    _f(k + "zip", "ZIP code", required=False, group=g),
                    _f(k + "country", "Country (2 letters)", required=False, value="US", group=g)]
    elif regime == "fiu_ind_str":
        out += [
            _f("report.suspicion_due_to", "Suspicion due to", kind="select", value=SUSPICION_DUE_TO[1], group="Grounds of suspicion",
               options=[{"value": v, "label": v} for v in SUSPICION_DUE_TO]),
            _f("report.source_of_alert", "Source of alert", value="Transaction monitoring system (TraceGuard)", group="Grounds of suspicion"),
            _f("report.red_flag", "Red flag indicator", value="; ".join(regulatory.FIU_GROUNDS[i] for i in ind)[:500], group="Grounds of suspicion"),
            _f("report.type_of_suspicion", "Type of suspicion", value="Money laundering" if ind else "", group="Grounds of suspicion"),
            _f("report.source_of_funds", "Source of funds (from whom the reported funds came)", kind="textarea", group="Grounds of suspicion"),
            _f("report.destination_of_funds", "Destination of funds (to whom they went)", kind="textarea", group="Grounds of suspicion"),
            _f("report.default_instrument", "Instrument type for transactions without a known channel", kind="select",
               value="Internet Banking", group="Transactions", options=[{"value": v, "label": v} for v in INSTRUMENTS]),
            _f("narrative", "Narration (max 20,000 characters)", kind="textarea", value=narr[:20000], group="Narration"),
        ]
        for cur in sorted({t.get("currency") or "INR" for t in txs} - {"INR"}):
            out.append(_f(f"fx.{cur}", f"INR per 1 {cur} (rate used for the report)", group="Transactions"))
        for i, acc in enumerate(_subjects(p)):
            g = f"Person {i + 1} (account {acc})"
            k = f"subject.{i}."
            out += [_f(k + "is_entity", "Non-individual (company, trust, firm)", kind="bool", required=False, value=False, group=g),
                    _f(k + "role", "Role in the STR", kind="select", value="Main" if i == 0 else "Associate", group=g,
                       options=[{"value": "Main", "label": "Main person"}, {"value": "Associate", "label": "Associated person"}]),
                    _f(k + "name", "First name (individual) or entity name", group=g),
                    _f(k + "middle_name", "Middle name", required=False, group=g),
                    _f(k + "last_name", "Last name", required=False, group=g),
                    _f(k + "gender", "Gender (individuals)", kind="select", required=False, group=g,
                       options=[{"value": v, "label": v} for v in [""] + GENDERS]),
                    _f(k + "nationality", "Nationality (individuals)", required=False, value="Indian", group=g),
                    _f(k + "dob", "Date of birth / incorporation", kind="date", required=False, group=g),
                    _f(k + "mobile", "Mobile number", required=False, group=g),
                    _f(k + "email", "Email ID", required=False, group=g),
                    _f(k + "pan", "PAN", required=False, group=g, help="Leave empty to declare 'PAN not available'."),
                    _f(k + "ucic", "UCIC (unique customer identification code)", group=g),
                    _f(k + "customer_id", "Customer ID", group=g),
                    _f(k + "address1", "Address line 1", group=g),
                    _f(k + "locality", "Locality", group=g),
                    _f(k + "city", "City / village / town", group=g),
                    _f(k + "district", "District", group=g),
                    _f(k + "state", "State", group=g),
                    _f(k + "pin", "PIN code", group=g),
                    _f(k + "country", "Country", value="India", group=g),
                    _f(k + "onboarding_date", "Date of customer on-boarding", kind="date", required=False, group=g),
                    _f(k + "last_kyc_date", "Date of last KYC / re-KYC", kind="date", required=False, group=g),
                    _f(k + "account_type", "Account type", value="Savings", group=g),
                    _f(k + "account_status", "Account status", kind="select", value="Active", group=g,
                       options=[{"value": v, "label": v} for v in ACCOUNT_STATUS]),
                    _f(k + "opening_date", "Date of account opening", kind="date", group=g),
                    _f(k + "branch_code", "Branch code of account", group=g),
                    _f(k + "fcra_status", "FCRA status (non-individuals)", kind="select", required=False, value="Not Available",
                       group=g, options=[{"value": v, "label": v} for v in ["Yes", "No", "Not Available"]])]
    else:
        raise ValueError(f"Unknown regime '{regime}'")
    return out


def merged(p: dict, regime: str, saved: dict | None) -> tuple[list[dict], dict]:
    fields = form(p, regime)
    values = {f["key"]: f["value"] for f in fields}
    values.update({k: v for k, v in (saved or {}).items() if k in values})
    for f in fields:
        f["value"] = values[f["key"]]
    return fields, values


def missing(p: dict, regime: str, values: dict) -> list[str]:
    fields = form(p, regime)
    v = lambda k: str(values.get(k) or "").strip()  # noqa: E731
    probs = [f"{f['label']} is required" for f in fields if f["required"] and f["type"] != "bool" and not v(f["key"])]
    if regime == "fincen_sar":
        for key, n in (("transmitter.tin", 9), ("filer.ein", 9)):
            if v(key) and not re.fullmatch(rf"\d{{{n}}}", v(key)):
                probs.append(f"{key} must be {n} digits")
        if v("activity.total_usd") and not re.fullmatch(r"[1-9]\d{0,14}|0", v("activity.total_usd")):
            probs.append("Amount involved must be whole US dollars without separators")
        if values.get("filing.type", "initial") != "initial" and not re.fullmatch(r"\d{14}", v("filing.prior_bsa_id")):
            probs.append("Prior report BSA ID (14 digits) is required for corrections and continuing reports")
        for c in [c.strip() for c in v("activity.codes").split(",") if c.strip()]:
            if not c.isdigit():
                probs.append(f"Activity code '{c}' is not numeric")
            elif int(c) % 1000 == 999 and not v("activity.other_text"):
                probs.append("Describe the activity when an 'other' code is used")
        for i, _ in enumerate(_subjects(p)):
            k = f"subject.{i}."
            if not values.get(k + "is_entity") and not v(k + "first_name"):
                probs.append(f"Subject {i + 1}: first name is required for an individual")
        if len(v("narrative")) > 20000:
            probs.append("Narrative is longer than 20,000 characters")
        probs += _fincen_rules(p, values)
    else:
        for cur_key in [f["key"] for f in fields if f["key"].startswith("fx.")]:
            try:
                assert Decimal(v(cur_key)) > 0
            except Exception:
                probs.append(f"{cur_key}: enter a positive exchange rate")
        for i, _ in enumerate(_subjects(p)):
            k = f"subject.{i}."
            if not values.get(k + "is_entity"):
                for fld, label in (("gender", "gender"), ("dob", "date of birth"), ("nationality", "nationality")):
                    if not v(k + fld):
                        probs.append(f"Person {i + 1}: {label} is required for an individual")
            elif not v(k + "onboarding_date") or not v(k + "last_kyc_date"):
                probs.append(f"Person {i + 1}: on-boarding and last KYC dates are required for a non-individual")
            if v(k + "pin") and v(k + "country").lower() == "india" and not re.fullmatch(r"\d{6}", v(k + "pin")):
                probs.append(f"Person {i + 1}: an Indian PIN code has 6 digits")
            if v(k + "pan") and not re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", v(k + "pan").upper()):
                probs.append(f"Person {i + 1}: PAN must look like ABCDE1234F")
        if len(v("narrative")) > 20000:
            probs.append("Narration is longer than 20,000 characters")
    return probs


# ---------------------------------------------------------------- FinCEN business rules
# FinCEN applies these after schema validation (SAR XML User Guide v1.6, Attachment A); codes are FinCEN's.
US_AREAS = {"US", "AS", "GU", "MP", "PR", "VI", "UM", "FM", "MH", "PW"}


def _bad_number(d: str) -> bool:
    """C21: a TIN may not repeat one digit or be an incremental string such as 123456789."""
    if len(set(d)) == 1:
        return True
    steps = {(int(b) - int(a)) % 10 for a, b in zip(d, d[1:])}
    return steps in ({1}, {9})


def _date_ok(v: str) -> datetime | None:
    try:
        return datetime.strptime(re.sub(r"\D", "", v)[:8], "%Y%m%d")
    except ValueError:
        return None


def _fincen_rules(p: dict, values: dict) -> list[str]:
    v = lambda k: str(values.get(k) or "").strip()  # noqa: E731
    out: list[str] = []
    tcc = v("transmitter.tcc").upper()
    if tcc and not (tcc == "TBSATEST" or re.fullmatch(r"P[A-Z0-9]{7}", tcc)):
        out.append("FinCEN G16: the TCC must start with P (8 characters) for production, or be TBSATEST for User Test")
    for key, label in (("transmitter.tin", "Transmitter TIN"), ("filer.ein", "Filing institution EIN")):
        if re.fullmatch(r"\d{9}", v(key)) and _bad_number(v(key)):
            out.append(f"FinCEN C21: {label} is an invalid number string (repeated or incremental digits)")
    prefixes = ["transmitter.", "filer."] + [f"subject.{i}." for i, _ in enumerate(_subjects(p))]
    for pre in prefixes:
        country = v(pre + "country").upper()
        if country and not re.fullmatch(r"[A-Z]{2}", country):
            out.append(f"FinCEN C17: {pre}country must be a 2-letter ISO code")
        zip_ = v(pre + "zip")
        if country in US_AREAS and zip_:
            digits = re.sub(r"\D", "", zip_)
            if len(digits) not in (5, 9) or (len(digits) == 9 and digits[5:] in ("0000", "9999")):
                out.append(f"FinCEN C16: {pre}zip must be 5 or 9 digits (not ending 0000 or 9999) for a US address")
        state = v(pre + "state").upper()
        if country in ("US", "CA", "MX") and state and not re.fullmatch(r"[A-Z]{2}", state):
            out.append(f"FinCEN C12: {pre}state must be a 2-letter code")
    for i, _ in enumerate(_subjects(p)):
        tin = re.sub(r"\D", "", v(f"subject.{i}.tin"))
        if tin and _bad_number(tin):
            out.append(f"FinCEN C21: subject {i + 1} TIN is an invalid number string")
        if v(f"subject.{i}.dob") and ((d := _date_ok(v(f"subject.{i}.dob"))) is None or d > datetime.now()):
            out.append(f"FinCEN: subject {i + 1} date of birth is invalid or in the future")
    start, end = _date_ok(v("activity.from")), _date_ok(v("activity.to")) if v("activity.to") else None
    if v("activity.from") and start is None:
        out.append("FinCEN B24: activity from-date is not a valid date")
    if start and start > datetime.now():
        out.append("FinCEN: activity from-date is in the future")
    if v("activity.to") and end is None:
        out.append("FinCEN B26: activity to-date is not a valid date")
    if start and end and start > end:
        out.append("FinCEN B25: activity from-date is after the to-date")
    if values.get("filing.type", "initial") == "initial" and v("filing.prior_bsa_id"):
        out.append("FinCEN B18: a prior BSA ID is given but the filing is an initial report")
    return out


def parse_acknowledgement(raw: bytes) -> dict:
    """Read a FinCEN batch acknowledgement (guide section 6): BSA ID and errors per activity."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        root = etree.fromstring(raw, parser)
    except etree.XMLSyntaxError as e:
        raise Incomplete([f"Not a readable XML file: {e}"]) from e
    if etree.QName(root).localname != "EFilingBatchXML":
        raise Incomplete(["This is not a FinCEN batch acknowledgement (root element EFilingBatchXML)"])
    ln = lambda el: etree.QName(el).localname  # noqa: E731
    activities = []
    for act in root.iter():
        if not isinstance(act.tag, str) or ln(act) != "EFilingActivityXML":
            continue
        errors = []
        for err in act:
            if isinstance(err.tag, str) and ln(err) == "EFilingActivityErrorXML" and len(err):
                fields = {ln(c): (c.text or "").strip() for c in err if isinstance(c.tag, str)}
                errors.append({"code": fields.get("ErrorTypeCode"), "level": fields.get("ErrorLevelText"),
                               "element": fields.get("ErrorElementNameText"), "context": fields.get("ErrorContextText"),
                               "text": fields.get("ErrorText")})
        bsa = next(((c.text or "").strip() for c in act if isinstance(c.tag, str) and ln(c) == "BSAID"), None)
        activities.append({"seq": act.get("SeqNum"), "bsa_id": bsa, "errors": errors})
    if not activities:
        raise Incomplete(["The acknowledgement lists no activities"])
    fatal = any((e["level"] or "").upper().startswith("FATAL") for a in activities for e in a["errors"])
    return {"regulator": "FinCEN", "batch_status": root.get("StatusCode"), "activities": activities,
            "bsa_id": activities[0]["bsa_id"], "accepted": root.get("StatusCode") == "A" and not fatal,
            "error_count": sum(len(a["errors"]) for a in activities),
            "received_at": datetime.now(UTC).isoformat()}


# ---------------------------------------------------------------- FinCEN SAR XML
@lru_cache
def _schema() -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(XSD)))


class _Seq:
    def __init__(self):
        self.n = 0

    def __call__(self) -> str:
        self.n += 1
        return str(self.n)


def _yyyymmdd(v: str) -> str:
    return re.sub(r"\D", "", str(v))[:8]


def fincen_sar_xml(p: dict, values: dict) -> bytes:
    probs = missing(p, "fincen_sar", values)
    if probs:
        raise Incomplete(probs)
    v = lambda k: str(values.get(k) or "").strip()  # noqa: E731
    seq = _Seq()
    E = lambda parent, tag, text=None, **attrs: _el(parent, tag, text, **attrs)  # noqa: E731
    xsi = "http://www.w3.org/2001/XMLSchema-instance"
    subjects = _subjects(p)
    root = etree.Element(f"{{{FC2}}}EFilingBatchXML", nsmap={"fc2": FC2, "xsi": xsi})
    root.set(f"{{{xsi}}}schemaLocation", "www.fincen.gov/base https://www.fincen.gov/base/EFL_FinCENSARXBatchSchema.xsd")
    root.set("ActivityCount", "1")
    root.set("TotalAmount", v("activity.total_usd") or "0")
    root.set("PartyCount", str(len(subjects)))
    root.set("ActivityAttachmentCount", "0")
    root.set("AttachmentCount", "0")
    E(root, "FormTypeCode", "SARX")
    act = E(root, "Activity", SeqNum=seq())
    ftype = values.get("filing.type", "initial")
    if ftype != "initial":
        E(act, "EFilingPriorDocumentNumber", v("filing.prior_bsa_id"))
    E(act, "FilingDateText", datetime.now(UTC).strftime("%Y%m%d"))
    assoc = E(act, "ActivityAssociation", SeqNum=seq())
    if ftype == "continuing":
        E(assoc, "ContinuingActivityReportIndicator", "Y")
    if ftype == "correct":
        E(assoc, "CorrectsAmendsPriorReportIndicator", "Y")
    if ftype == "initial":
        E(assoc, "InitialReportIndicator", "Y")

    def party(code: str, simple: dict | None = None) -> etree._Element:
        el = E(act, "Party", SeqNum=seq())
        E(el, "ActivityPartyTypeCode", code)
        for tag in sorted(simple or {}):
            E(el, tag, simple[tag])
        return el

    def name(el, full=None, last=None, first=None, kind="L"):
        n = E(el, "PartyName", SeqNum=seq())
        E(n, "PartyNameTypeCode", kind)
        if full is not None:
            E(n, "RawPartyFullName", full[:150])
        if last is not None:
            E(n, "RawEntityIndividualLastName", last[:150])
        if first is not None:
            E(n, "RawIndividualFirstName", first[:35])

    def address(el, prefix):
        a = E(el, "Address", SeqNum=seq())
        parts = {"RawCityText": v(prefix + "city")[:50], "RawCountryCodeText": v(prefix + "country").upper()[:2],
                 "RawStateCodeText": v(prefix + "state").upper()[:3], "RawStreetAddress1Text": v(prefix + "street")[:100],
                 "RawZIPCode": re.sub(r"[^0-9A-Za-z]", "", v(prefix + "zip"))[:9]}
        unknown = {"RawCityText": "CityUnknownIndicator", "RawCountryCodeText": "CountryCodeUnknownIndicator",
                   "RawStateCodeText": "StateCodeUnknownIndicator", "RawStreetAddress1Text": "StreetAddressUnknownIndicator",
                   "RawZIPCode": "ZIPCodeUnknownIndicator"}
        children = {tag: val for tag, val in parts.items() if val}
        children.update({unknown[tag]: "Y" for tag, val in parts.items() if not val})
        for tag in sorted(children, key=str.lower):
            E(a, tag, children[tag])

    def phone(el, number, ext=None):
        ph = E(el, "PhoneNumber", SeqNum=seq())
        if ext:
            E(ph, "PhoneNumberExtensionText", ext)
        E(ph, "PhoneNumberText", re.sub(r"\D", "", number)[:16])

    def ident(el, number, code):
        pi = E(el, "PartyIdentification", SeqNum=seq())
        E(pi, "PartyIdentificationNumberText", number[:25])
        E(pi, "PartyIdentificationTypeCode", code)

    def org(el, type_id):
        o = E(el, "OrganizationClassificationTypeSubtype", SeqNum=seq())
        E(o, "OrganizationTypeID", type_id)

    t = party("35")
    name(t, full=v("transmitter.name"))
    address(t, "transmitter.")
    phone(t, v("transmitter.phone"))
    ident(t, v("transmitter.tin"), "4")
    ident(t, v("transmitter.tcc"), "28")
    name(party("37"), full=v("transmitter.contact_name"))
    f = party("30", {"PrimaryRegulatorTypeCode": v("filer.regulator")})
    name(f, full=v("filer.name"))
    address(f, "filer.")
    ident(f, v("filer.ein"), "2")
    org(f, v("filer.org_type"))
    c = party("8")
    name(c, full=v("filer.contact_office"))
    phone(c, v("filer.contact_phone"))
    fi = party("34", {"PrimaryRegulatorTypeCode": v("filer.regulator")})
    name(fi, full=v("filer.name"))
    address(fi, "filer.")
    ident(fi, v("filer.ein"), "2")
    org(fi, v("filer.org_type"))
    for i, acc in enumerate(subjects):
        k = f"subject.{i}."
        entity = bool(values.get(k + "is_entity"))
        simple = {"PartyAsEntityOrganizationIndicator": "Y"} if entity else {}
        if v(k + "dob") and not entity:
            simple["IndividualBirthDateText"] = _yyyymmdd(v(k + "dob"))
        elif not entity:
            simple["BirthDateUnknownIndicator"] = "Y"
        s = party("33", simple)
        name(s, last=v(k + "name"), first=None if entity else v(k + "first_name"))
        address(s, k)
        tin = re.sub(r"\D", "", v(k + "tin"))
        pi = E(s, "PartyIdentification", SeqNum=seq())
        if tin:
            E(pi, "PartyIdentificationNumberText", tin)
            E(pi, "PartyIdentificationTypeCode", v(k + "tin_type") or "1")
        else:
            E(pi, "TINUnknownIndicator", "Y")
        pi2 = E(s, "PartyIdentification", SeqNum=seq())
        if v(k + "id_type") and v(k + "id_number"):
            E(pi2, "PartyIdentificationNumberText", v(k + "id_number")[:25])
            E(pi2, "PartyIdentificationTypeCode", v(k + "id_type"))
        else:
            E(pi2, "IdentificationPresentUnknownIndicator", "Y")
        paa = E(s, "PartyAccountAssociation", SeqNum=seq())
        E(paa, "PartyAccountAssociationTypeCode", "7")
        held = E(paa, "Party", SeqNum=seq())
        E(held, "ActivityPartyTypeCode", "41")
        ident(held, v("filer.ein"), "4")
        a = E(held, "Account", SeqNum=seq())
        E(a, "AccountNumberText", acc[:40])
        aa = E(a, "PartyAccountAssociation", SeqNum=seq())
        E(aa, "PartyAccountAssociationTypeCode", "5")
    sa = E(act, "SuspiciousActivity", SeqNum=seq())
    E(sa, "SuspiciousActivityFromDateText", _yyyymmdd(v("activity.from")))
    if v("activity.to") and _yyyymmdd(v("activity.to")) != _yyyymmdd(v("activity.from")):
        E(sa, "SuspiciousActivityToDateText", _yyyymmdd(v("activity.to")))
    E(sa, "TotalSuspiciousAmountText", v("activity.total_usd"))
    for code in dict.fromkeys(c.strip() for c in v("activity.codes").split(",") if c.strip()):
        cl = E(sa, "SuspiciousActivityClassification", SeqNum=seq())
        if int(code) % 1000 == 999:
            E(cl, "OtherSuspiciousActivityTypeText", v("activity.other_text")[:50])
        E(cl, "SuspiciousActivitySubtypeID", code)
        E(cl, "SuspiciousActivityTypeID", _subtype_type(code))
    text = v("narrative")
    for n, start in enumerate(range(0, len(text), 4000), 1):
        ni = E(act, "ActivityNarrativeInformation", SeqNum=seq())
        E(ni, "ActivityNarrativeSequenceNumber", str(n))
        E(ni, "ActivityNarrativeText", text[start:start + 4000])
    doc = etree.ElementTree(root)
    schema = _schema()
    if not schema.validate(doc):
        raise Incomplete([f"FinCEN schema: line {e.line}: {e.message}" for e in list(schema.error_log)[:10]])
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def _el(parent, tag, text=None, **attrs):
    el = etree.SubElement(parent, f"{{{FC2}}}{tag}", **attrs)
    if text is not None:
        el.text = text
    return el


# ---------------------------------------------------------------- FIU-IND FINGate 2.0 pack
KC1_COLUMNS = ["UCIC", "Customer ID", "First Name", "Middle Name", "Last Name", "Declaration (If Last name is not available)",
               "Gender", "Nationality", "Mobile Number", "Email ID", "Date of Birth", "Primary Address 1",
               "Primary Address Locality", "Primary Address Country", "Primary Address Pin Code", "Primary Address State",
               "Primary Address District", "Primary Address City / Village / Town", "PAN", "Declaration (If PAN is not available)",
               "Date of Customer On-boarding", "Date of last KYC / re-KYC", "Account Type", "Account Number", "Account Status",
               "Date of Account Opening", "Branch Code of Account"]
KC2_COLUMNS = ["UCIC", "Entity Name", "Mobile Number", "Email ID", "Address Line1", "Locality", "Country", "Pin Code", "State",
               "District", "City / Village / Town", "On-boarding Date", "Last KYC Date", "Date of Incorporation", "FCRA Status",
               "PAN", "Declaration (If PAN is not available)", "Account Type", "Account Number", "Account Status",
               "Date of Account Opening", "Branch Code of Account"]
GT1_COLUMNS = ["Relationship Flag", "Transaction Date", "Transaction Time", "Transaction ID", "Sender Name",
               "Sender Account Number", "Sender Mobile Number", "Sender IFSC", "Beneficiary Name", "Beneficiary Mobile Number",
               "Beneficiary Account Number", "Beneficiary IFSC", "Instrument Type", "Instrument ID Number",
               "Instrument Issuer Institute Name", "Purpose of Transaction", "Amount (INR)", "Amount (FC)", "FC Code"]
CHANNEL_TO_INSTRUMENT = {"cash": "Cash", "atm": "Cash", "cheque": "Cheque", "check": "Cheque", "card": "Card", "pos": "POS",
                         "online": "Internet Banking", "internet": "Internet Banking", "mobile": "Internet Banking",
                         "upi": "Internet Banking", "neft": "Internet Banking", "rtgs": "Internet Banking",
                         "imps": "Internet Banking", "wire": "Internet Banking", "transfer": "Internal Transfer",
                         "internal": "Internal Transfer", "ecommerce": "E-Commerce"}
NA = "Not Available"


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _template(name: str) -> list[str] | None:
    """Header row of the official FINGate bulk template, if the operator placed it in FINGATE_TEMPLATE_DIR."""
    folder = get_settings().fingate_template_dir
    path = Path(folder) / f"{name}.csv" if folder else None
    if not path or not path.is_file():
        return None
    with path.open(encoding="utf-8-sig", newline="") as fh:
        header = next(csv.reader(fh), [])
    return [h.strip() for h in header if h.strip()] or None


def _fit(name: str, columns: list[str], rows: list[dict], report: dict) -> bytes:
    """Write rows under the official template's headers when present (matched by name, ignoring case and
    punctuation); template columns TraceGuard has no data for stay empty and are listed in the manifest."""
    tpl = _template(name)
    if tpl is None:
        report[name] = {"template": "built-in (FIU-IND Reporting Format v1.12)"}
        return _csv(columns, rows)
    ours = {_norm(c): c for c in columns}
    mapping = {t: ours.get(_norm(t)) for t in tpl}
    report[name] = {"template": "official FINGate template",
                    "template_columns_left_blank": [t for t, c in mapping.items() if c is None],
                    "traceguard_columns_not_in_template": [c for c in columns if _norm(c) not in {_norm(t) for t in tpl}]}
    return _csv(tpl, [{t: r.get(c, "") if c else "" for t, c in mapping.items()} for r in rows])


def _csv(columns: list[str], rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, lineterminator="\r\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: _safe(r.get(c, "")) for c in columns})
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _safe(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s  # no spreadsheet formula injection


def fiu_ind_pack(p: dict, values: dict) -> bytes:
    probs = missing(p, "fiu_ind_str", values)
    if probs:
        raise Incomplete(probs)
    v = lambda k: str(values.get(k) or "").strip()  # noqa: E731
    s = get_settings()
    subjects = _subjects(p)
    kc1, kc2, people = [], [], []
    names: dict[str, str] = {}
    for i, acc in enumerate(subjects):
        k = f"subject.{i}."
        pan = v(k + "pan").upper()
        common = {"UCIC": v(k + "ucic"), "Mobile Number": v(k + "mobile"), "Email ID": v(k + "email"), "PAN": pan,
                  "Declaration (If PAN is not available)": "" if pan else "PAN not available",
                  "Account Type": v(k + "account_type"), "Account Number": acc, "Account Status": v(k + "account_status"),
                  "Date of Account Opening": v(k + "opening_date"), "Branch Code of Account": v(k + "branch_code")}
        if values.get(k + "is_entity"):
            full = v(k + "name")
            kc2.append({**common, "Entity Name": full, "Address Line1": v(k + "address1"), "Locality": v(k + "locality"),
                        "Country": v(k + "country"), "Pin Code": v(k + "pin"), "State": v(k + "state"),
                        "District": v(k + "district"), "City / Village / Town": v(k + "city"),
                        "On-boarding Date": v(k + "onboarding_date"), "Last KYC Date": v(k + "last_kyc_date"),
                        "Date of Incorporation": v(k + "dob"), "FCRA Status": v(k + "fcra_status") or "Not Available"})
        else:
            full = " ".join(x for x in (v(k + "name"), v(k + "middle_name"), v(k + "last_name")) if x)
            kc1.append({**common, "Customer ID": v(k + "customer_id"), "First Name": v(k + "name"),
                        "Middle Name": v(k + "middle_name"), "Last Name": v(k + "last_name"),
                        "Declaration (If Last name is not available)": "" if v(k + "last_name") else "Last name does not exist",
                        "Gender": v(k + "gender"), "Nationality": v(k + "nationality"), "Date of Birth": v(k + "dob"),
                        "Primary Address 1": v(k + "address1"), "Primary Address Locality": v(k + "locality"),
                        "Primary Address Country": v(k + "country"), "Primary Address Pin Code": v(k + "pin"),
                        "Primary Address State": v(k + "state"), "Primary Address District": v(k + "district"),
                        "Primary Address City / Village / Town": v(k + "city"),
                        "Date of Customer On-boarding": v(k + "onboarding_date"), "Date of last KYC / re-KYC": v(k + "last_kyc_date")})
        names[acc] = full
        people.append({"name": full, "account_number": acc, "pan": pan or "Not available", "unique_id": v(k + "ucic"),
                       "role": v(k + "role") or ("Main" if i == 0 else "Associate")})
    gt1 = []
    for t in p["automated_findings"]["transactions"]:
        cur = t.get("currency") or "INR"
        amount = Decimal(str(t.get("amount") or 0))
        inr = amount if cur == "INR" else amount * Decimal(v(f"fx.{cur}"))
        ts = str(t.get("timestamp") or "")
        channel = (t.get("channel") or "").lower()
        instrument = next((val for key, val in CHANNEL_TO_INSTRUMENT.items() if key in channel), v("report.default_instrument"))
        gt1.append({"Relationship Flag": "Customer" if (t["from_account"] in names or t["to_account"] in names) else "Non-Customer",
                    "Transaction Date": ts[:10], "Transaction Time": ts[11:19], "Transaction ID": t["transaction_id"],
                    "Sender Name": names.get(t["from_account"], NA), "Sender Account Number": t["from_account"],
                    "Sender Mobile Number": NA, "Sender IFSC": NA,
                    "Beneficiary Name": names.get(t["to_account"], NA), "Beneficiary Mobile Number": NA,
                    "Beneficiary Account Number": t["to_account"], "Beneficiary IFSC": NA, "Instrument Type": instrument,
                    "Purpose of Transaction": "", "Amount (INR)": f"{inr.quantize(Decimal('0.01'), ROUND_HALF_UP)}",
                    "Amount (FC)": "" if cur == "INR" else f"{amount:.2f}", "FC Code": "" if cur == "INR" else cur})
    gs1 = {"persons": people,
           "fund_flow": {"source_of_funds": v("report.source_of_funds"), "destination_of_funds": v("report.destination_of_funds")},
           "tagging": {"suspicion_due_to": v("report.suspicion_due_to"), "source_of_alert": v("report.source_of_alert"),
                       "red_flag_indicator": v("report.red_flag"), "type_of_suspicion": v("report.type_of_suspicion")},
           "narration": v("narrative")}
    ref = f"TG-STR-{p['report']['investigation_id']}-v{p['report']['report_version']}"
    manifest = {"report_type": "STR", "report_reference": ref, "generated_at": datetime.now(UTC).isoformat(),
                "reporting_entity": {"name": s.reporting_entity_name, "fiu_re_id": s.reporting_entity_id},
                "principal_officer": {"name": s.principal_officer_name, "email": s.principal_officer_email,
                                      "phone": s.principal_officer_phone},
                "format_reference": "FIU-IND Reporting Format - Introduction v1.12: KC1 (table 2), KC2 (table 3), "
                                    "GT1 (table 14), GS1 (tables 18-23)",
                "files": {"KC1.csv": len(kc1), "KC2.csv": len(kc2), "GT1.csv": len(gt1), "GS1.json": len(people)},
                "notice": "Upload through FINGate 2.0. Put the official bulk templates (KC1.csv, KC2.csv, GT1.csv header rows) "
                          "in FINGATE_TEMPLATE_DIR so the files use their exact headers; column_mapping shows what was matched."}
    fit: dict = {}
    files = {"KC1.csv": _fit("KC1", KC1_COLUMNS, kc1, fit), "KC2.csv": _fit("KC2", KC2_COLUMNS, kc2, fit),
             "GT1.csv": _fit("GT1", GT1_COLUMNS, gt1, fit)}
    manifest["column_mapping"] = fit
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        for fname, content in files.items():
            z.writestr(fname, content)
        z.writestr("GS1.json", json.dumps(gs1, indent=2, ensure_ascii=False))
    return buf.getvalue()


def build(p: dict, regime: str, values: dict) -> tuple[bytes, str]:
    """Return (content, file extension). Saved officer values override the pre-filled defaults."""
    values = merged(p, regime, values)[1]
    if regime == "fincen_sar":
        return fincen_sar_xml(p, values), "xml"
    if regime == "fiu_ind_str":
        return fiu_ind_pack(p, values), "zip"
    raise ValueError(f"Unknown regime '{regime}'")
