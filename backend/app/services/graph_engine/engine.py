"""Directed, time-aware transaction graph built from PostgreSQL, cached per dataset version.

Persisted money stays Decimal in the database. Here amounts are converted to float only for
analytics (sums, ratios); every API response that reports money reports it per currency."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

import networkx as nx
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, Dataset, Device, EntityRelationship, Transaction
from app.services.graph_engine import cache

MAX_NODES = 400  # rendering safeguard for any single response


@dataclass
class GraphBundle:
    dataset_id: int
    version: int
    tx: pd.DataFrame  # one row per transaction
    accounts: pd.DataFrame  # index: account pk
    device_links: pd.DataFrame  # account_id, device_id, device external id
    graph: nx.DiGraph  # aggregated account -> account, completed transactions only
    extras: dict = field(default_factory=dict)  # memoised metrics

    def ext(self, pk: int) -> str:
        return self.accounts.at[pk, "external_id"]

    def pk(self, external_id: str) -> int | None:
        hit = self.accounts.index[self.accounts["external_id"] == external_id]
        return int(hit[0]) if len(hit) else None


def load(db: Session, dataset_id: int) -> GraphBundle:
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise LookupError(f"Dataset {dataset_id} not found")
    hit = cache.get(dataset_id, dataset.version)
    if hit is not None:
        return hit
    T = Transaction
    rows = db.execute(select(T.id, T.transaction_id, T.from_account_id, T.to_account_id, T.timestamp, T.amount,
                             T.currency, T.channel, T.status, T.transaction_type, T.device_id)
                      .where(T.dataset_id == dataset_id)).all()
    tx = pd.DataFrame(rows, columns=["id", "transaction_id", "src", "dst", "ts", "amount", "currency", "channel",
                                     "status", "transaction_type", "device_id"])
    tx["ts"] = pd.to_datetime(tx["ts"], utc=True)
    tx["amount"] = tx["amount"].astype(float)
    tx = tx.sort_values(["ts", "id"]).reset_index(drop=True)
    accounts = pd.DataFrame(db.execute(select(Account.id, Account.external_id, Account.account_type,
                                              Account.account_created_at, Account.customer_id, Account.country,
                                              Account.currency, Account.institution)
                                       .where(Account.dataset_id == dataset_id)).all(),
                            columns=["id", "external_id", "account_type", "account_created_at", "customer_id",
                                     "country", "currency", "institution"]).set_index("id")
    links = pd.DataFrame(db.execute(
        select(EntityRelationship.source_id, EntityRelationship.target_id, Device.external_id,
               EntityRelationship.first_seen, EntityRelationship.last_seen)
        .join(Device, Device.id == EntityRelationship.target_id)
        .where(EntityRelationship.dataset_id == dataset_id, EntityRelationship.relationship_type == "USES_DEVICE")).all(),
        columns=["account_id", "device_id", "device", "first_seen", "last_seen"])
    bundle = GraphBundle(dataset_id, dataset.version, tx, accounts, links, aggregate(tx[tx.status == "completed"]))
    cache.put(dataset_id, dataset.version, bundle)
    return bundle


def aggregate(tx: pd.DataFrame) -> nx.DiGraph:
    g = nx.DiGraph()
    if tx.empty:
        return g
    grouped = tx.groupby(["src", "dst"]).agg(count=("id", "size"), first=("ts", "min"), last=("ts", "max"),
                                             total=("amount", "sum"))
    for (s, d), r in grouped.iterrows():
        g.add_edge(int(s), int(d), count=int(r["count"]), first=r["first"], last=r["last"], total=float(r["total"]))
    return g


# ---------------------------------------------------------------- filtering -------------
@dataclass
class Filters:
    date_from: datetime | None = None
    date_to: datetime | None = None
    min_amount: float | None = None
    max_amount: float | None = None
    currency: str | None = None
    channel: str | None = None
    account_type: str | None = None
    status: str | None = "completed"


def utc(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def apply_filters(b: GraphBundle, f: Filters) -> pd.DataFrame:
    return filter_frame(b.tx, b.accounts, f)


def filter_frame(tx: pd.DataFrame, accounts: pd.DataFrame, f: Filters) -> pd.DataFrame:
    m = pd.Series(True, index=tx.index)
    if f.date_from:
        m &= tx.ts >= utc(f.date_from)
    if f.date_to:
        m &= tx.ts <= utc(f.date_to)
    if f.min_amount is not None:
        m &= tx.amount >= f.min_amount
    if f.max_amount is not None:
        m &= tx.amount <= f.max_amount
    if f.currency:
        m &= tx.currency == f.currency.upper()
    if f.channel:
        m &= tx.channel == f.channel
    if f.status:
        m &= tx.status == f.status
    if f.account_type:
        typed = set(accounts.index[accounts.account_type == f.account_type])
        m &= tx.src.isin(typed) | tx.dst.isin(typed)
    return tx[m]


# ---------------------------------------------------------------- serialisation ---------
def _iso(ts) -> str | None:
    return None if ts is None or pd.isna(ts) else pd.Timestamp(ts).isoformat()


def serialize(b: GraphBundle, tx: pd.DataFrame, node_ids: set[int], highlight: set[int] = frozenset(),
              include_devices: bool = False, tx_sample: int = 25) -> dict:
    sub = tx[tx.src.isin(node_ids) & tx.dst.isin(node_ids)]
    edges = []
    for (s, d), grp in sub.groupby(["src", "dst"]):
        by_cur = grp.groupby("currency")["amount"].sum().round(2).to_dict()
        edges.append({"id": f"e{s}-{d}", "source": f"a{s}", "target": f"a{d}", "kind": "TRANSFERRED_TO",
                      "count": int(len(grp)), "amount_by_currency": by_cur,
                      "first": _iso(grp.ts.min()), "last": _iso(grp.ts.max()),
                      "channels": sorted(c for c in grp.channel.dropna().unique()),
                      "transaction_ids": grp.id.tail(tx_sample).astype(int).tolist(),
                      "truncated": len(grp) > tx_sample})
    inc = tx[tx.dst.isin(node_ids)].groupby("dst").size()
    out = tx[tx.src.isin(node_ids)].groupby("src").size()
    nodes = []
    for pk in node_ids:
        a = b.accounts.loc[pk]
        nodes.append({"id": f"a{pk}", "kind": "account", "account_id": int(pk), "label": a.external_id,
                      "account_type": a.account_type, "in_count": int(inc.get(pk, 0)), "out_count": int(out.get(pk, 0)),
                      "highlight": pk in highlight})
    if include_devices and not b.device_links.empty:
        links = b.device_links[b.device_links.account_id.isin(node_ids)]
        for dev, grp in links.groupby("device_id"):
            nodes.append({"id": f"d{dev}", "kind": "device", "label": grp.device.iloc[0], "account_count": int(len(grp))})
            for _, r in grp.iterrows():
                edges.append({"id": f"u{r.account_id}-{dev}", "source": f"a{r.account_id}", "target": f"d{dev}",
                              "kind": "USES_DEVICE", "first": _iso(r.first_seen), "last": _iso(r.last_seen)})
    return {"nodes": nodes, "edges": edges}


# ---------------------------------------------------------------- queries ---------------
def network(b: GraphBundle, f: Filters, limit: int, focus: set[int] | None = None, include_devices=False) -> dict:
    tx = apply_filters(b, f)
    limit = min(limit, MAX_NODES)
    if focus:
        ids = set(focus)
        neighbours = tx[tx.src.isin(ids) | tx.dst.isin(ids)]
        ranked = pd.concat([neighbours.src, neighbours.dst]).value_counts()
        for pk in ranked.index:
            if len(ids) >= limit:
                break
            ids.add(int(pk))
    else:
        ranked = pd.concat([tx.src, tx.dst]).value_counts()
        ids = {int(x) for x in ranked.index[:limit]}
    total_nodes = int(pd.concat([tx.src, tx.dst]).nunique()) if not tx.empty else 0
    return {**serialize(b, tx, ids, focus or set(), include_devices),
            "total_nodes": total_nodes, "truncated": total_nodes > len(ids), "node_limit": limit}


def neighborhood(b: GraphBundle, pk: int, hops: int, f: Filters, limit: int, include_devices=False) -> dict:
    tx = apply_filters(b, f)
    g = aggregate(tx)
    if pk not in g:
        return {**serialize(b, tx, {pk}, {pk}, include_devices), "truncated": False, "total_nodes": 1}
    lengths = nx.single_source_shortest_path_length(g.to_undirected(as_view=True), pk, cutoff=min(hops, 4))
    ordered = sorted(lengths, key=lambda n: (lengths[n], -g.degree(n)))
    ids = set(ordered[: min(limit, MAX_NODES)])
    return {**serialize(b, tx, ids, {pk}, include_devices), "truncated": len(lengths) > len(ids),
            "total_nodes": len(lengths), "hops": {f"a{n}": d for n, d in lengths.items() if n in ids}}


def paths(b: GraphBundle, src: int, dst: int, max_hops: int, f: Filters, limit: int = 20) -> dict:
    tx = apply_filters(b, f)
    g = aggregate(tx)
    found = []
    if src in g and dst in g:
        for p in nx.all_simple_paths(g, src, dst, cutoff=min(max_hops, 6)):
            found.append(p)
            if len(found) >= limit:
                break
    results = []
    for p in found:
        legs = [{"source": b.ext(u), "target": b.ext(v), **{k: (_iso(x) if k in ("first", "last") else x)
                for k, x in g.edges[u, v].items()}} for u, v in zip(p, p[1:])]
        results.append({"accounts": [b.ext(n) for n in p], "account_ids": p, "legs": legs,
                        "time_respecting": time_respecting(tx, p) is not None})
    nodes = {n for p in found for n in p} or {src, dst}
    return {"paths": results, **serialize(b, tx, nodes, {src, dst})}


def time_respecting(tx: pd.DataFrame, path: list[int]) -> list[int] | None:
    """Earliest sequence of transaction ids following the path with non-decreasing times."""
    t, chosen = None, []
    for u, v in zip(path, path[1:]):
        leg = tx[(tx.src == u) & (tx.dst == v)]
        if t is not None:
            leg = leg[leg.ts >= t]
        if leg.empty:
            return None
        first = leg.iloc[0]
        t = first.ts
        chosen.append(int(first.id))
    return chosen


def trace_flow(b: GraphBundle, pk: int, hops: int, window_hours: float, f: Filters) -> dict:
    """Follow money forward from an account: each onward transfer must happen after funds
    arrived at that account and within window_hours of the arrival."""
    tx = apply_filters(b, f)
    by_src = {k: grp for k, grp in tx.groupby("src")}
    frontier = [(pk, None)]
    used_tx, nodes = [], {pk}
    for _ in range(min(hops, 6)):
        nxt = []
        for acc, arrival in frontier:
            out = by_src.get(acc)
            if out is None:
                continue
            if arrival is not None:
                out = out[(out.ts >= arrival) & (out.ts <= arrival + pd.Timedelta(hours=window_hours))]
            for r in out.head(50).itertuples():
                if int(r.id) in used_tx:
                    continue
                used_tx.append(int(r.id))
                nodes.add(int(r.dst))
                nxt.append((int(r.dst), r.ts))
        frontier = nxt
        if len(nodes) >= MAX_NODES:
            break
    flow_tx = tx[tx.id.isin(used_tx)]
    return {**serialize(b, flow_tx, nodes, {pk}), "transaction_ids": used_tx}


def metrics(b: GraphBundle) -> dict:
    if "metrics" in b.extras:
        return b.extras["metrics"]
    g = b.graph
    und = g.to_undirected(as_view=True)
    comps = sorted((len(c) for c in nx.connected_components(und)), reverse=True) if len(g) else []
    sccs = [c for c in nx.strongly_connected_components(g) if len(c) > 1]
    communities = nx.community.louvain_communities(und, seed=0) if len(g) else []
    degree = nx.degree_centrality(g) if len(g) > 1 else {}
    k = min(len(g), 300)
    betweenness = nx.betweenness_centrality(g, k=k, seed=0, normalized=True) if len(g) > 2 else {}
    community_of = {n: i for i, c in enumerate(communities) for n in c}
    top = lambda d: [{"account_id": int(n), "account": b.ext(n), "value": round(v, 5)}  # noqa: E731
                     for n, v in sorted(d.items(), key=lambda kv: -kv[1])[:15]]
    result = {
        "nodes": g.number_of_nodes(), "edges": g.number_of_edges(), "transactions": int(len(b.tx)),
        "connected_components": len(comps), "largest_component": comps[0] if comps else 0,
        "component_sizes": comps[:20],
        "strongly_connected_groups": len(sccs), "scc_sizes": sorted((len(c) for c in sccs), reverse=True)[:20],
        "communities": len(communities), "community_sizes": sorted((len(c) for c in communities), reverse=True)[:20],
        "top_degree": top(degree), "top_betweenness": top(betweenness),
        "betweenness_note": f"Approximated from {k} sampled source nodes (seed 0)." if k < len(g) else "Exact.",
        "interpretation": "Components, communities and central accounts describe structure only. "
                          "They are not, by themselves, indications of suspicious activity.",
    }
    b.extras["metrics"] = result
    b.extras["node_metrics"] = {"degree": degree, "betweenness": betweenness, "community": community_of}
    return result


def node_metrics(b: GraphBundle) -> dict:
    metrics(b)
    return b.extras["node_metrics"]


def snapshots(b: GraphBundle, freq: str = "W") -> list[dict]:
    """Cumulative graph growth per period: nodes, edges, components, new relationships."""
    tx = b.tx[b.tx.status == "completed"]
    if tx.empty:
        return []
    out, seen_edges, parent = [], set(), {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for period, grp in tx.groupby(tx.ts.dt.tz_convert(None).dt.to_period(freq)):
        new_edges = 0
        for s, d in zip(grp.src, grp.dst):
            if (s, d) not in seen_edges:
                seen_edges.add((s, d))
                new_edges += 1
            parent[find(s)] = find(d)
        roots = {find(x) for x in parent}
        out.append({"period": str(period.start_time.date()), "transactions": int(len(grp)),
                    "active_accounts": int(pd.concat([grp.src, grp.dst]).nunique()),
                    "cumulative_accounts": len(parent), "cumulative_relationships": len(seen_edges),
                    "new_relationships": new_edges, "components": len(roots)})
    return out


def account_relationship_timeline(b: GraphBundle, pk: int) -> list[dict]:
    tx = b.tx[(b.tx.src == pk) | (b.tx.dst == pk)]
    first = defaultdict(lambda: None)
    rows = []
    for r in tx.itertuples():
        other = r.dst if r.src == pk else r.src
        if first[other] is None:
            first[other] = r.ts
            rows.append({"counterparty": b.ext(other), "counterparty_id": int(other), "first_seen": _iso(r.ts),
                         "direction": "out" if r.src == pk else "in", "first_transaction_id": int(r.id)})
    return rows
