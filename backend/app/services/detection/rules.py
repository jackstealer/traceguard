"""Rule types. Each takes a DetectionContext and a parameter dict and returns Findings.

Rules see only transactions, accounts and device links. They have no access to simulation
ground truth (enforced by tests/test_detection.py::test_detection_cannot_see_ground_truth)."""
from dataclasses import dataclass, field

import networkx as nx
import numpy as np
import pandas as pd


@dataclass
class Finding:
    rule_type: str
    primary: int  # account pk the alert is about
    subjects: set[int]  # accounts exhibiting the behaviour (flagged)
    tx_ids: list[int]  # supporting transactions (DB primary keys)
    observed: dict  # values used to render the explanation
    strength: float  # 0..1 how far beyond threshold
    evidence_accounts: set[int] = field(default_factory=set)  # e.g. device-sharing accounts


@dataclass
class DetectionContext:
    tx: pd.DataFrame  # completed transactions: id, src, dst, ts, amount, currency, channel
    accounts: pd.DataFrame  # index pk: external_id, account_type, account_created_at
    device_links: pd.DataFrame  # account_id, device_id, device

    def ext(self, pk) -> str:
        return str(self.accounts.at[pk, "external_id"])

    def of_types(self, types) -> set[int]:
        return set(self.accounts.index[self.accounts.account_type.isin(types or [])])


def _money(x: float, cur: str = "INR") -> str:
    return f"{cur} {x:,.2f}"


def _strength(value: float, threshold: float) -> float:
    return float(min(1.0, max(0.0, (value - threshold) / max(threshold, 1e-9))))


def _best_window(times: np.ndarray, keys: np.ndarray, window: pd.Timedelta) -> tuple[int, int, int]:
    """Two-pointer scan for the window with the most distinct keys. Returns (lo, hi, distinct)."""
    best, counts, lo = (0, 0, 0), {}, 0
    for hi in range(len(times)):
        counts[keys[hi]] = counts.get(keys[hi], 0) + 1
        while times[hi] - times[lo] > window:
            counts[keys[lo]] -= 1
            if not counts[keys[lo]]:
                del counts[keys[lo]]
            lo += 1
        if len(counts) > best[2]:
            best = (lo, hi, len(counts))
    return best


def _concentration(ctx: DetectionContext, p: dict, direction: str) -> list[Finding]:
    tx = ctx.tx
    focus, other = ("dst", "src") if direction == "in" else ("src", "dst")
    excluded = ctx.of_types(p.get("exclude_account_types"))
    if direction == "out":
        tx = tx[~tx.dst.isin(ctx.of_types(p.get("exclude_receiver_types")))]
    window = pd.Timedelta(hours=p["window_hours"])
    findings = []
    distinct = tx.groupby(focus)[other].nunique()
    for acc in distinct.index[distinct >= p["min_counterparties"]]:
        if acc in excluded:
            continue
        g = tx[tx[focus] == acc]
        lo, hi, n = _best_window(g.ts.values, g[other].values, window.to_timedelta64())
        win = g.iloc[lo:hi + 1]
        total = float(win.amount.sum())
        if n >= p["min_counterparties"] and total >= p["min_total"]:
            # Fan-out receivers are part of the distribution pattern; fan-in senders are usually
            # the people paying in, so they are listed as related, not flagged.
            subjects = {int(acc)} | (set(win[other].astype(int)) if direction == "out" else set())
            findings.append(Finding(
                f"fan_{direction}", int(acc), subjects, win.id.astype(int).tolist(),
                {"count": n, "total": _money(total, win.currency.iloc[0]), "window_hours": p["window_hours"],
                 "min_counterparties": p["min_counterparties"], "first": win.ts.min().isoformat(),
                 "last": win.ts.max().isoformat()},
                _strength(n, p["min_counterparties"])))
    return findings


def fan_in(ctx, p):
    return _concentration(ctx, p, "in")


def fan_out(ctx, p):
    return _concentration(ctx, p, "out")


def pass_through(ctx, p):
    tx, excluded = ctx.tx, ctx.of_types(p.get("exclude_account_types"))
    window = pd.Timedelta(hours=p["window_hours"])
    findings = []
    w64 = window.to_timedelta64()
    incoming = {k: g for k, g in tx.groupby("dst")}
    for acc, outs in tx.groupby("src"):
        inc = incoming.get(acc)
        if acc in excluded or inc is None or outs.amount.sum() < p["min_amount"] * p["min_ratio"]:
            continue
        # Onward transfers may be split, so compare cumulative outflow with inflow over the
        # window ending at each outgoing transfer (prefix sums + binary search).
        ot, oa = outs.ts.values, outs.amount.values
        it, ia = inc.ts.values, inc.amount.values
        cum_o, cum_i = np.concatenate([[0], np.cumsum(oa)]), np.concatenate([[0], np.cumsum(ia)])
        o_lo = np.searchsorted(ot, ot - w64, side="left")
        out_sum = cum_o[np.arange(1, len(ot) + 1)] - cum_o[o_lo]
        i_hi, i_lo = np.searchsorted(it, ot, side="right"), np.searchsorted(it, ot - w64, side="left")
        in_sum = cum_i[i_hi] - cum_i[i_lo]
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(in_sum > 0, out_sum / in_sum, 0)
        valid = np.where((in_sum >= p["min_amount"]) & (ratio >= p["min_ratio"]) & (ratio <= p["max_ratio"]))[0]
        occurrences, ids, ratios, max_out, onward, last = 0, set(), [], 0.0, set(), None
        for j in valid:
            if last is not None and ot[j] - last <= w64:
                continue  # same episode as the previous qualifying transfer
            last = ot[j]
            occurrences += 1
            ratios.append(ratio[j])
            win_out = outs.iloc[o_lo[j]:j + 1]
            ids.update(inc.id.values[i_lo[j]:i_hi[j]].astype(int).tolist())
            ids.update(win_out.id.astype(int).tolist())
            onward.update(win_out.dst.astype(int).tolist())
            max_out = max(max_out, float(win_out.amount.max()))
        if occurrences >= p["min_occurrences"]:
            findings.append(Finding("pass_through", int(acc), {int(acc)} | onward, sorted(ids),
                                    {"occurrences": occurrences, "ratio_pct": round(100 * float(np.mean(ratios)), 1),
                                     "window_hours": p["window_hours"], "max_out": _money(max_out)},
                                    min(1.0, 0.5 + 0.25 * occurrences)))
    return findings


def chain(ctx, p):
    tx = ctx.tx[ctx.tx.amount >= p["min_amount"]].sort_values("ts")
    hop = pd.Timedelta(hours=p["max_hop_hours"])
    tol = p["amount_tolerance"]
    by_src = {k: g for k, g in tx.groupby("src")}
    rows = {int(r.id): r for r in tx.itertuples()}
    succ: dict[int, list[int]] = {}
    for r in tx.itertuples():
        nxt = by_src.get(r.dst)
        if nxt is None:
            continue
        cand = nxt[(nxt.ts > r.ts) & (nxt.ts <= r.ts + hop) & (nxt.amount <= r.amount * (1 + tol / 5))
                   & (nxt.amount >= r.amount * (1 - tol)) & (nxt.dst != r.src)]
        if not cand.empty:
            succ[int(r.id)] = cand.id.astype(int).tolist()
    has_pred = {s for v in succ.values() for s in v}

    def longest(t, seen):
        best = [t]
        for s in succ.get(t, []):
            if rows[s].dst in seen:
                continue
            path = [t] + longest(s, seen | {rows[s].dst})
            if len(path) > len(best):
                best = path
        return best

    findings = []
    for start in succ:
        if start in has_pred:
            continue  # only report maximal chains
        path = longest(start, {rows[start].src, rows[start].dst})
        if len(path) < p["min_hops"]:
            continue
        legs = [rows[t] for t in path]
        accounts = [legs[0].src] + [l.dst for l in legs]
        hours = (legs[-1].ts - legs[0].ts).total_seconds() / 3600
        findings.append(Finding("chain", int(legs[0].dst), {int(a) for a in accounts[1:]}, path,
                                {"hops": len(path), "path": " → ".join(ctx.ext(a) for a in accounts),
                                 "duration_hours": round(hours, 1), "tolerance_pct": int(tol * 100)},
                                _strength(len(path), p["min_hops"] - 1)))
    return findings


def cycle(ctx, p):
    tx = ctx.tx[ctx.tx.amount >= p["min_amount"]]
    g = nx.DiGraph()
    g.add_edges_from(zip(tx.src, tx.dst))
    window = pd.Timedelta(hours=p["window_hours"])
    findings, seen = [], set()
    for cyc in nx.simple_cycles(g, length_bound=p["max_length"]):
        if len(cyc) < 2 or frozenset(cyc) in seen:
            continue
        legs = []
        for u, v in zip(cyc, cyc[1:] + cyc[:1]):
            e = tx[(tx.src == u) & (tx.dst == v)].sort_values("ts")
            legs.append(e.iloc[0])
        times = [l.ts for l in legs]
        amounts = [l.amount for l in legs]
        if max(times) - min(times) > window or max(amounts) / min(amounts) > 1 + p["amount_tolerance"]:
            continue
        seen.add(frozenset(cyc))
        order = sorted(range(len(cyc)), key=lambda i: times[i])
        start = order[0]
        ordered = cyc[start:] + cyc[:start]
        primary = min(cyc, key=lambda a: ctx.ext(a))
        findings.append(Finding("cycle", int(primary), {int(a) for a in cyc}, [int(l.id) for l in legs],
                                {"length": len(cyc), "path": " → ".join(ctx.ext(a) for a in ordered + [ordered[0]]),
                                 "span_hours": round((max(times) - min(times)).total_seconds() / 3600, 1)},
                                0.8 if len(cyc) <= 3 else 1.0))
    return findings


def repeated_pair(ctx, p):
    tx = ctx.tx[~ctx.tx.dst.isin(ctx.of_types(p.get("exclude_receiver_types")))
                & ~ctx.tx.src.isin(ctx.of_types(p.get("exclude_account_types")))]
    window = pd.Timedelta(days=p["window_days"])
    findings = []
    counts = tx.groupby(["src", "dst"]).size()
    for (s, d) in counts.index[counts >= p["min_count"]]:
        g = tx[(tx.src == s) & (tx.dst == d)]
        times = g.ts.values
        lo, best, n = 0, (0, 0), 0
        for hi in range(len(times)):
            while times[hi] - times[lo] > window.to_timedelta64():
                lo += 1
            if hi - lo + 1 > n:
                best, n = (lo, hi), hi - lo + 1
        if n >= p["min_count"]:
            win = g.iloc[best[0]:best[1] + 1]
            findings.append(Finding("repeated_pair", int(s), {int(s)}, win.id.astype(int).tolist(),
                                    {"count": n, "counterparty": ctx.ext(d), "window_days": p["window_days"],
                                     "min_count": p["min_count"]}, _strength(n, p["min_count"])))
    return findings


def _daily_counts(tx: pd.DataFrame) -> pd.DataFrame:
    both = pd.concat([tx[["src", "ts"]].rename(columns={"src": "acc"}), tx[["dst", "ts"]].rename(columns={"dst": "acc"})])
    both["day"] = both.ts.dt.floor("D")
    return both.groupby(["day", "acc"]).size().unstack(fill_value=0).asfreq("D", fill_value=0)


def velocity_spike(ctx, p):
    tx = ctx.tx
    if tx.empty:
        return []
    daily = _daily_counts(tx)
    excluded = ctx.of_types(p.get("exclude_account_types"))
    active = [c for c in daily.columns[daily.sum() >= p["min_recent"]] if c not in excluded]
    daily = daily[active]
    first_day = (daily > 0).idxmax()
    recent = daily.rolling(p["recent_days"], min_periods=p["recent_days"]).sum()
    base = daily.shift(p["recent_days"]).rolling(p["baseline_days"], min_periods=p["baseline_days"])
    med, iqr = base.median(), base.quantile(0.75) - base.quantile(0.25)
    sigma = (iqr / 1.349 * np.sqrt(p["recent_days"])).clip(lower=1.0)
    z = (recent - med * p["recent_days"]) / sigma
    findings = []
    for acc in z.columns:
        col = z[acc].dropna()
        if col.empty:
            continue
        day = col.idxmax()
        if col[day] < p["robust_z"] or recent.at[day, acc] < p["min_recent"]:
            continue
        if (day - first_day[acc]).days < p["baseline_days"]:
            continue  # not enough own history for a baseline
        start = day - pd.Timedelta(days=p["recent_days"] - 1)
        win = tx[((tx.src == acc) | (tx.dst == acc)) & (tx.ts >= start) & (tx.ts < day + pd.Timedelta(days=1))]
        findings.append(Finding("velocity_spike", int(acc), {int(acc)}, win.id.astype(int).tolist(),
                                {"recent": int(recent.at[day, acc]), "recent_days": p["recent_days"],
                                 "expected": round(float(med.at[day, acc] * p["recent_days"]), 1), "z": round(float(col[day]), 1)},
                                _strength(float(col[day]), p["robust_z"])))
    return findings


def dormant_reactivation(ctx, p):
    tx = ctx.tx
    both = pd.concat([tx[["id", "src", "ts"]].rename(columns={"src": "acc"}),
                      tx[["id", "dst", "ts"]].rename(columns={"dst": "acc"})]).sort_values("ts")
    gap_min, burst_w = pd.Timedelta(days=p["dormant_days"]), pd.Timedelta(days=p["burst_window_days"])
    excluded = ctx.of_types(p.get("exclude_account_types"))
    created = pd.to_datetime(ctx.accounts.account_created_at, utc=True, errors="coerce")
    findings = []
    for acc, g in both.groupby("acc"):
        if len(g) < p["burst_count"] or acc in excluded:
            continue
        ts = g.ts.reset_index(drop=True)
        opened = created.get(acc)
        # An account opened long before its first transaction counts as dormant from opening.
        prev = pd.concat([pd.Series([opened]), ts.iloc[:-1]], ignore_index=True) if pd.notna(opened) and opened < ts[0] \
            else pd.concat([pd.Series([pd.NaT]), ts.iloc[:-1]], ignore_index=True)
        gaps = ts - prev
        for i in gaps.index[gaps >= gap_min]:
            burst = g[(g.ts >= ts[i]) & (g.ts <= ts[i] + burst_w)]
            if len(burst) >= p["burst_count"]:
                outs = set(ctx.tx[ctx.tx.id.isin(burst.id) & (ctx.tx.src == acc)].dst.astype(int))
                findings.append(Finding("dormant_reactivation", int(acc), {int(acc)} | outs, burst.id.astype(int).tolist(),
                                        {"gap_days": gaps[i].days, "burst": len(burst), "burst_window_days": p["burst_window_days"]},
                                        _strength(len(burst), p["burst_count"])))
                break
    return findings


def counterparty_surge(ctx, p):
    tx = ctx.tx
    merchants = ctx.of_types(["merchant"])
    pairs = pd.concat([tx[["src", "dst", "ts", "id"]].rename(columns={"src": "acc", "dst": "cp"}),
                       tx[["dst", "src", "ts", "id"]].rename(columns={"dst": "acc", "src": "cp"})])
    pairs = pairs[~pairs.cp.isin(merchants) & ~pairs.acc.isin(ctx.of_types(p.get("exclude_account_types")))]
    if pairs.empty:
        return []
    pairs["period"] = (pairs.ts - pairs.ts.min()).dt.days // p["recent_days"]
    weekly = pairs.groupby(["acc", "period"]).cp.nunique().unstack(fill_value=0)
    n_base = max(1, p["baseline_days"] // p["recent_days"])
    findings = []
    first = pairs.groupby("acc").period.min()
    for acc, row in weekly.iterrows():
        vals = row.values
        for k in range(n_base, len(vals)):
            if k - first[acc] < n_base:
                continue
            baseline = float(vals[k - n_base:k].mean())
            if vals[k] >= p["min_new"] and vals[k] >= p["ratio"] * (baseline + 1):
                ids = pairs[(pairs.acc == acc) & (pairs.period == row.index[k])].id.astype(int).unique().tolist()
                findings.append(Finding("counterparty_surge", int(acc), {int(acc)}, ids,
                                        {"recent": int(vals[k]), "recent_days": p["recent_days"], "baseline": round(baseline, 1)},
                                        _strength(vals[k], p["ratio"] * (baseline + 1))))
                break
    return findings


def shared_device(ctx, p):
    links = ctx.device_links
    findings = []
    if links.empty:
        return findings
    for dev, g in links.groupby("device_id"):
        accs = sorted(set(g.account_id.astype(int)))
        if len(accs) < p["min_accounts"]:
            continue
        for a in accs:
            findings.append(Finding("shared_device", a, {a}, [],
                                    {"device": g.device.iloc[0], "count": len(accs),
                                     "accounts": ", ".join(ctx.ext(x) for x in accs)},
                                    _strength(len(accs), p["min_accounts"]), set(accs)))
    return findings


def new_connection_bridge(ctx, p):
    excluded = ctx.of_types(p.get("exclude_account_types"))
    tx = ctx.tx[~ctx.tx.src.isin(excluded) & ~ctx.tx.dst.isin(excluded)]
    if tx.empty:
        return []
    since = tx.ts.max() - pd.Timedelta(days=p["lookback_days"])
    parent, size = {}, {}

    def find(x):
        parent.setdefault(x, x)
        size.setdefault(x, 1)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    findings = []
    for r in tx.itertuples():
        a, b = find(r.src), find(r.dst)
        if a == b:
            continue
        if r.ts >= since and min(size[a], size[b]) >= p["min_component_size"]:
            findings.append(Finding("new_connection_bridge", int(r.dst), {int(r.dst)}, [int(r.id)],
                                    {"transaction": r.transaction_id,
                                     "size_a": size[a], "size_b": size[b]}, 0.5))
        if size[a] < size[b]:
            a, b = b, a
        parent[b] = a
        size[a] += size[b]
    return findings


FEATURES = ["in_count", "out_count", "log_in_amount", "log_out_amount", "in_counterparties", "out_counterparties",
            "out_in_ratio", "active_days", "max_daily_tx", "median_hours_in_to_out"]


def account_features(ctx: DetectionContext) -> pd.DataFrame:
    tx = ctx.tx
    inc, out = tx.groupby("dst"), tx.groupby("src")
    f = pd.DataFrame(index=sorted(set(tx.src) | set(tx.dst)))
    f["in_count"] = inc.size()
    f["out_count"] = out.size()
    f["log_in_amount"] = np.log1p(inc.amount.sum())
    f["log_out_amount"] = np.log1p(out.amount.sum())
    f["in_counterparties"] = inc.src.nunique()
    f["out_counterparties"] = out.dst.nunique()
    f = f.fillna(0)
    f["out_in_ratio"] = np.expm1(f.log_out_amount) / (np.expm1(f.log_in_amount) + 1)
    daily = _daily_counts(tx)
    f["active_days"] = (daily > 0).sum().reindex(f.index).fillna(0)
    f["max_daily_tx"] = daily.max().reindex(f.index).fillna(0)
    first_in = inc.ts.min()
    first_out = out.ts.min()
    lag = ((first_out - first_in).dt.total_seconds() / 3600).reindex(f.index)
    f["median_hours_in_to_out"] = lag.clip(lower=0).fillna(lag.max() if lag.notna().any() else 0)
    return f[FEATURES].astype(float)


def isolation_forest(ctx, p):
    from sklearn.ensemble import IsolationForest
    feats = account_features(ctx)
    if len(feats) < 20:
        return []
    model = IsolationForest(n_estimators=p["n_estimators"], contamination=p["contamination"],
                            random_state=p["random_state"])
    labels = model.fit_predict(feats.values)
    scores = -model.score_samples(feats.values)
    med = feats.median()
    mad = (feats - med).abs().median().replace(0, 1e-9) * 1.4826
    robust = ((feats - med) / mad).abs()
    findings = []
    for i in np.where(labels == -1)[0]:
        acc = feats.index[i]
        top = robust.loc[acc].sort_values(ascending=False).head(3)
        findings.append(Finding("isolation_forest", int(acc), {int(acc)}, [],
                                {"contamination_pct": round(p["contamination"] * 100, 1),
                                 "top_features": ", ".join(f"{k} ({feats.at[acc, k]:.1f}, robust z {v:.1f})" for k, v in top.items()),
                                 "anomaly_score": round(float(scores[i]), 4)},
                                float(min(1.0, (scores[i] - np.percentile(scores, 90)) / (scores.max() - np.percentile(scores, 90) + 1e-9)))))
    return findings


RULE_TYPES = {
    "fan_in": fan_in, "fan_out": fan_out, "pass_through": pass_through, "chain": chain, "cycle": cycle,
    "repeated_pair": repeated_pair, "velocity_spike": velocity_spike, "dormant_reactivation": dormant_reactivation,
    "counterparty_surge": counterparty_surge, "shared_device": shared_device,
    "new_connection_bridge": new_connection_bridge, "isolation_forest": isolation_forest,
}
