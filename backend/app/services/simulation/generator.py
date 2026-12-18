"""Deterministic synthetic banking data.

Everything is drawn from one numpy Generator seeded with `seed`, and outputs are sorted
before IDs are assigned, so the same config + seed always gives byte-identical data.

The generator returns (accounts_df, transactions_df, ground_truth). Ground truth is handed
straight to the evaluation store and never written into transactions or accounts."""
import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

GENERATOR_VERSION = "1.0"
IST = timezone(timedelta(hours=5, minutes=30))

PATTERN_TYPES = ["fan_in", "fan_out", "chain", "cycle", "pass_through", "dormant_reactivation"]


@dataclass
class SimConfig:
    seed: int = 42
    n_customers: int = 250
    n_accounts: int = 300
    n_normal_transactions: int = 6000
    start_date: str = "2025-01-01"
    days: int = 180
    currency: str = "INR"
    amount_scale: float = 1.0  # multiplies all amounts
    patterns: dict[str, int] = field(default_factory=lambda: {p: 2 for p in PATTERN_TYPES})
    benign_shared_devices: int = 3  # households sharing a device, with normal behaviour only
    suspicious_shared_devices: bool = True  # fan-in collector accounts share a device

    def validate(self) -> None:
        if not 10 <= self.n_accounts <= 50_000:
            raise ValueError("n_accounts must be between 10 and 50,000")
        if not 1 <= self.n_customers <= self.n_accounts:
            raise ValueError("n_customers must be between 1 and n_accounts")
        if not 0 <= self.n_normal_transactions <= 2_000_000:
            raise ValueError("n_normal_transactions must be between 0 and 2,000,000")
        if not 30 <= self.days <= 1095:
            raise ValueError("days must be between 30 and 1095")
        if not 0.01 <= self.amount_scale <= 1000:
            raise ValueError("amount_scale must be between 0.01 and 1000")
        unknown = set(self.patterns) - set(PATTERN_TYPES)
        if unknown:
            raise ValueError(f"Unknown pattern types: {', '.join(sorted(unknown))}")
        if any(not 0 <= n <= 200 for n in self.patterns.values()):
            raise ValueError("pattern counts must be between 0 and 200")
        datetime.fromisoformat(self.start_date)

    def to_dict(self) -> dict:
        return asdict(self)


class _Builder:
    def __init__(self, cfg: SimConfig):
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.seed)
        self.start = datetime.fromisoformat(cfg.start_date).replace(tzinfo=IST)
        self.tx: list[tuple] = []  # (ts, from, to, amount, channel, type, device)
        self.accounts: dict[str, dict] = {}
        self.truth: list[dict] = []
        self.blocked: dict[str, list[tuple[datetime, datetime]]] = {}  # windows with no normal activity

    # ---- helpers -----------------------------------------------------------------------
    def amount(self, median: float, sigma: float = 0.6) -> float:
        return round(float(self.rng.lognormal(np.log(median * self.cfg.amount_scale), sigma)), 2)

    def daytime(self, day: datetime) -> datetime:
        hour = int(self.rng.choice(np.arange(24), p=_HOUR_P))
        return day.replace(hour=hour, minute=int(self.rng.integers(60)), second=int(self.rng.integers(60)))

    def add(self, ts, src, dst, amount, channel, ttype="transfer", device=None):
        if src == dst:  # random counterparty picks can coincide; a self-transfer is not a payment
            return
        self.tx.append((ts, src, dst, round(amount, 2), channel, ttype, device))

    def new_account(self, acc_id, customer, atype, created, device=None):
        self.accounts[acc_id] = {"account_id": acc_id, "customer_id": customer, "account_type": atype,
                                 "account_created_at": created, "institution": f"BANK{1 + len(self.accounts) % 7:02d}",
                                 "country": "IN", "currency": self.cfg.currency, "account_status": "active",
                                 "device_id": device}

    def label(self, pattern_id, ptype, acc, role, suspicious=True, **details):
        self.truth.append({"pattern_id": pattern_id, "pattern_type": ptype, "account_external_id": acc,
                           "is_suspicious_pattern": suspicious, "details": {"role": role, **details}})

    # ---- population ----------------------------------------------------------------------
    def population(self):
        cfg, rng = self.cfg, self.rng
        n = cfg.n_accounts
        n_merchant = max(3, int(n * 0.08))
        n_employer = max(2, int(n * 0.03))
        n_personal = n - n_merchant - n_employer
        before = lambda: self.start - timedelta(days=int(rng.integers(120, 3000)))  # noqa: E731
        self.merchants = [f"M{i:05d}" for i in range(n_merchant)]
        self.employers = [f"E{i:05d}" for i in range(n_employer)]
        self.personal = [f"P{i:05d}" for i in range(n_personal)]
        n_cust = min(cfg.n_customers, n_personal) or 1
        for i, a in enumerate(self.personal):
            self.new_account(a, f"C{i % n_cust:05d}", "savings" if rng.random() < 0.85 else "current", before(), f"DV-{a}")
        for a in self.merchants:
            self.new_account(a, f"CM{a[1:]}", "merchant", before())
        for a in self.employers:
            self.new_account(a, f"CE{a[1:]}", "business", before())
        # Benign shared devices: households where 2-4 family accounts use one phone.
        for h in range(self.cfg.benign_shared_devices):
            members = rng.choice(self.personal, size=int(rng.integers(2, 5)), replace=False)
            dev = f"DV-HOUSEHOLD-{h:03d}"
            for m in members:
                self.accounts[m]["device_id"] = dev
                self.label(f"benign-household-{h}", "benign_shared_device", str(m), "household_member",
                           suspicious=False, device=dev)
        self.activity = rng.gamma(2.0, 1.0, size=len(self.personal))
        self.activity /= self.activity.sum()
        self.employer_of = {a: self.employers[i % len(self.employers)] for i, a in enumerate(self.personal)}
        self.friends = {}
        for i, a in enumerate(self.personal):
            picks = rng.choice(len(self.personal) - 1, size=4, replace=False)
            self.friends[a] = [self.personal[j + (j >= i)] for j in picks]  # skip self

    # ---- normal behaviour ---------------------------------------------------------------
    def normal(self):
        cfg, rng = self.cfg, self.rng
        months = sorted({(self.start + timedelta(days=d)).replace(day=1) for d in range(cfg.days)})
        salaried = self.personal[: int(len(self.personal) * 0.7)]
        salary = {a: self.amount(45000, 0.45) for a in salaried}
        for m in months:
            if m < self.start.replace(day=1) or m > self.start + timedelta(days=cfg.days):
                continue
            pay = max(m, self.start).replace(hour=9, minute=0)
            for a in salaried:
                ts = pay + timedelta(minutes=int(rng.integers(0, 600)))
                self.add(ts, self.employer_of[a], a, salary[a] * float(rng.uniform(0.98, 1.02)), "NEFT", "salary")
        remaining = max(0, cfg.n_normal_transactions - len(self.tx))
        kinds = rng.choice(3, size=remaining, p=[0.72, 0.23, 0.05])
        senders = rng.choice(len(self.personal), size=remaining, p=self.activity)
        days = rng.integers(0, cfg.days, size=remaining)
        for k, s, d in zip(kinds, senders, days):
            src = self.personal[s]
            ts = self.daytime(self.start + timedelta(days=int(d)))
            dev = self.accounts[src]["device_id"]
            if k == 0:
                self.add(ts, src, self.merchants[int(rng.integers(len(self.merchants)))],
                         self.amount(900, 0.9), "UPI" if rng.random() < 0.8 else "CARD", "purchase", dev)
            elif k == 1:
                self.add(ts, src, self.friends[src][int(rng.integers(4))], self.amount(2000, 0.8),
                         "UPI" if rng.random() < 0.7 else "IMPS", "p2p", dev)
            else:
                self.add(ts, src, self.merchants[0], self.amount(1800, 0.4), "NEFT", "bill_payment", dev)

    # ---- suspicious patterns ------------------------------------------------------------
    def recent_day(self, min_frac=0.4, max_frac=0.95) -> datetime:
        d = int(self.rng.integers(int(self.cfg.days * min_frac), int(self.cfg.days * max_frac)))
        return self.start + timedelta(days=d)

    def fresh(self, pid, n, when, prefix="X", device=None):
        accs = []
        for i in range(n):
            a = f"{prefix}{pid}-{i:02d}"
            self.new_account(a, f"C{a}", "savings", when - timedelta(days=int(self.rng.integers(5, 40))),
                             device or f"DV-{a}")
            accs.append(a)
        return accs

    def fan_in(self, k):
        rng, pid = self.rng, f"FI{k:03d}"
        day = self.recent_day()
        dev = f"DV-SHARED-{pid}" if self.cfg.suspicious_shared_devices else None
        mule, collector = self.fresh(pid, 2, day, device=dev)
        senders = rng.choice(self.personal, size=int(rng.integers(10, 18)), replace=False)
        total = 0.0
        for s in senders:
            amt = self.amount(15000, 0.5)
            total += amt
            self.add(day + timedelta(hours=float(rng.uniform(0, 40))), str(s), mule, amt, "UPI", "p2p")
            self.label(pid, "fan_in", str(s), "source", suspicious=False)
        out_ts = day + timedelta(hours=float(rng.uniform(42, 60)))
        for part in _split(total * 0.93, int(rng.integers(1, 4)), rng):
            self.add(out_ts, mule, collector, part, "IMPS")
            out_ts += timedelta(minutes=int(rng.integers(5, 90)))
        self.label(pid, "fan_in", mule, "collection_account")
        self.label(pid, "fan_in", collector, "beneficiary")

    def fan_out(self, k):
        rng, pid = self.rng, f"FO{k:03d}"
        day = self.recent_day()
        (dist,) = self.fresh(pid, 1, day, prefix="Y")
        receivers = self.fresh(pid, int(rng.integers(10, 15)), day, prefix="Z")
        source = str(rng.choice(self.employers))
        total = self.amount(400000, 0.3)
        self.add(day, source, dist, total, "RTGS")
        shares = _split(total * 0.97, len(receivers), rng)
        for r, amt in zip(receivers, shares):
            t = day + timedelta(hours=float(rng.uniform(1, 30)))
            self.add(t, dist, r, amt, "IMPS")
            self.add(t + timedelta(hours=float(rng.uniform(1, 12))), r, self.merchants[-1], amt * 0.98, "CASH", "cash_withdrawal")
            self.label(pid, "fan_out", r, "receiving_account")
        self.label(pid, "fan_out", dist, "distribution_account")

    def chain(self, k):
        rng, pid = self.rng, f"CH{k:03d}"
        day = self.recent_day()
        accs = self.fresh(pid, int(rng.integers(4, 7)), day, prefix="L")
        origin = str(rng.choice(self.personal))
        amt, t = self.amount(250000, 0.3), day
        self.add(t, origin, accs[0], amt, "NEFT")
        for a, b in zip(accs, accs[1:]):
            amt *= float(rng.uniform(0.97, 0.995))
            t += timedelta(hours=float(rng.uniform(2, 12)))
            self.add(t, a, b, amt, str(rng.choice(["IMPS", "NEFT", "UPI"])))
        for a in accs:
            self.label(pid, "chain", a, "chain_hop")

    def cycle(self, k):
        rng, pid = self.rng, f"CY{k:03d}"
        day = self.recent_day()
        accs = self.fresh(pid, int(rng.integers(3, 6)), day, prefix="R")
        amt, t = self.amount(180000, 0.3), day
        for a, b in zip(accs, accs[1:] + accs[:1]):
            self.add(t, a, b, amt, "IMPS")
            amt *= float(rng.uniform(0.98, 0.999))
            t += timedelta(hours=float(rng.uniform(3, 18)))
        for a in accs:
            self.label(pid, "cycle", a, "cycle_member")

    def pass_through(self, k):
        rng, pid = self.rng, f"PT{k:03d}"
        start = self.recent_day(0.3, 0.6)
        (acc,) = self.fresh(pid, 1, start, prefix="T")
        exit_acc = self.fresh(pid, 1, start, prefix="U")[0]
        for w in range(int(rng.integers(3, 6))):
            t = start + timedelta(days=7 * w + float(rng.uniform(0, 2)))
            total = 0.0
            for s in rng.choice(self.personal, size=int(rng.integers(2, 5)), replace=False):
                amt = self.amount(30000, 0.4)
                total += amt
                self.add(t, str(s), acc, amt, "IMPS")
                t += timedelta(minutes=int(rng.integers(10, 120)))
            self.add(t + timedelta(hours=float(rng.uniform(1, 8))), acc, exit_acc, total * float(rng.uniform(0.94, 0.99)), "RTGS")
        self.label(pid, "pass_through", acc, "intermediary")
        self.label(pid, "pass_through", exit_acc, "beneficiary")

    def dormant(self, k):
        rng, pid = self.rng, f"DR{k:03d}"
        acc = str(rng.choice(self.personal))
        wake = self.start + timedelta(days=int(self.cfg.days * float(rng.uniform(0.8, 0.9))))
        sleep_from = self.start + timedelta(days=int(self.cfg.days * 0.15))
        self.blocked.setdefault(acc, []).append((sleep_from, wake + timedelta(days=10)))
        targets = self.fresh(pid, 6, wake, prefix="W")
        for i in range(int(rng.integers(14, 22))):
            t = wake + timedelta(hours=float(rng.uniform(0, 72)))
            if i % 2 == 0:
                self.add(t, str(rng.choice(self.personal)), acc, self.amount(20000, 0.4), "UPI")
            else:
                self.add(t, acc, targets[(i // 2) % len(targets)], self.amount(18000, 0.4), "UPI")
        self.label(pid, "dormant_reactivation", acc, "reactivated_account")
        for t_acc in targets:
            self.label(pid, "dormant_reactivation", t_acc, "counterparty")

    # ---- assemble -----------------------------------------------------------------------
    def build(self):
        self.population()
        self.normal()
        normal_count = len(self.tx)
        for ptype, fn in [("fan_in", self.fan_in), ("fan_out", self.fan_out), ("chain", self.chain),
                          ("cycle", self.cycle), ("pass_through", self.pass_through),
                          ("dormant_reactivation", self.dormant)]:
            for k in range(self.cfg.patterns.get(ptype, 0)):
                fn(k)
        end = self.start + timedelta(days=self.cfg.days + 14)
        keep = []
        for i, row in enumerate(self.tx):
            ts, src, dst = row[0], row[1], row[2]
            if ts > end:
                continue
            if i < normal_count and any(a <= ts <= b for acc in (src, dst) for a, b in self.blocked.get(acc, ())):
                continue  # dormancy window: no normal activity
            keep.append(row)
        keep.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        seed = self.cfg.seed
        tx = pd.DataFrame([{
            "transaction_id": f"SIM{seed}-{i:07d}", "from_account_id": r[1], "to_account_id": r[2],
            "timestamp": r[0].isoformat(timespec="seconds"), "amount": f"{r[3]:.2f}", "currency": self.cfg.currency,
            "transaction_type": r[5], "channel": r[4], "status": "completed", "device_id": r[6] or "",
        } for i, r in enumerate(keep)])
        acc = pd.DataFrame([{**a, "account_created_at": a["account_created_at"].date().isoformat(),
                             "device_id": a["device_id"] or ""} for a in sorted(self.accounts.values(), key=lambda a: a["account_id"])])
        return acc, tx, self.truth


_HOUR_P = np.array([1, 1, 1, 1, 1, 2, 4, 6, 8, 9, 9, 9, 9, 9, 8, 8, 8, 9, 10, 10, 9, 7, 4, 2], dtype=float)
_HOUR_P /= _HOUR_P.sum()


def _split(total: float, parts: int, rng) -> list[float]:
    w = rng.dirichlet(np.ones(parts) * 3)
    return [round(total * x, 2) for x in w]


def generate(cfg: SimConfig) -> tuple[pd.DataFrame, pd.DataFrame, list[dict]]:
    cfg.validate()
    return _Builder(cfg).build()


def fingerprint(tx: pd.DataFrame, truth: list[dict]) -> str:
    h = hashlib.sha256(tx.to_csv(index=False).encode())
    h.update(repr(sorted((t["pattern_id"], t["account_external_id"]) for t in truth)).encode())
    return h.hexdigest()


PRESETS = {
    "small": dict(n_accounts=300, n_customers=250, n_normal_transactions=6000, patterns={p: 2 for p in PATTERN_TYPES}),
    "medium": dict(n_accounts=1500, n_customers=1200, n_normal_transactions=30000, patterns={p: 4 for p in PATTERN_TYPES}),
    "large": dict(n_accounts=5000, n_customers=4000, n_normal_transactions=120000, patterns={p: 8 for p in PATTERN_TYPES}),
    "normal_only": dict(n_accounts=300, n_customers=250, n_normal_transactions=6000, patterns={p: 0 for p in PATTERN_TYPES}),
}
