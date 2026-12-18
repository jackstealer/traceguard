import { useQuery } from '@tanstack/react-query'
import { Camera, EyeOff, Maximize2, Minimize2, Network, RotateCcw, Search } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { Badge, Empty, ErrorNote, PageHeader, RequireDataset, Select } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { NetworkGraph, downloadPng, type GEdge, type GNode, type GraphData, type GraphHandle } from '@/graph/NetworkGraph'
import { api } from '@/lib/api'
import { fmtDate, fmtMoney, fmtNum } from '@/lib/format'
import { TxDetailCard } from './TransactionsPage'

interface NetResp extends GraphData { total_nodes?: number; truncated?: boolean; paths?: { accounts: string[]; account_ids: number[]; time_respecting: boolean }[] }
interface Metrics {
  nodes: number; edges: number; connected_components: number; largest_component: number; strongly_connected_groups: number
  communities: number; top_degree: { account: string; value: number }[]; top_betweenness: { account: string; value: number }[]
  betweenness_note: string; interpretation: string
}

function merge(a: GraphData, b: GraphData): GraphData {
  const nodes = new Map(a.nodes.map((n) => [n.id, n]))
  b.nodes.forEach((n) => nodes.set(n.id, { ...n, highlight: nodes.get(n.id)?.highlight || n.highlight }))
  const edges = new Map(a.edges.map((e) => [e.id, e]))
  b.edges.forEach((e) => edges.set(e.id, e))
  return { nodes: [...nodes.values()], edges: [...edges.values()] }
}

export function NetworkExplorer({ datasetId, initialAccount }: { datasetId: number; initialAccount?: string }) {
  const [mode, setMode] = useState<'overview' | 'neighborhood' | 'path' | 'flow'>(initialAccount ? 'neighborhood' : 'overview')
  const [account, setAccount] = useState(initialAccount ?? '')
  const [target, setTarget] = useState('')
  const [hops, setHops] = useState(2)
  const [f, setF] = useState({ date_from: '', date_to: '', min_amount: '', max_amount: '', currency: '', channel: '', account_type: '', alert_status: '', limit: '150', include_devices: false })
  const [submitted, setSubmitted] = useState(0)
  const [extra, setExtra] = useState<GraphData>({ nodes: [], edges: [] })
  const [node, setNode] = useState<GNode | null>(null)
  const [edge, setEdge] = useState<GEdge | null>(null)
  const [txId, setTxId] = useState<number | null>(null)
  const [search, setSearch] = useState('')
  const [layout, setLayout] = useState<'cose' | 'concentric' | 'breadthfirst'>('cose')
  const graph = useRef<GraphHandle>(null)

  const qs = useMemo(() => {
    const p = new URLSearchParams({ dataset_id: String(datasetId) })
    Object.entries(f).forEach(([k, v]) => {
      if (v === '' || v === false) return
      if (k === 'alert_status' && mode !== 'overview') return
      if (k === 'limit' && mode === 'path') return
      p.set(k, k.startsWith('date') ? new Date(String(v)).toISOString() : String(v))
    })
    if (mode === 'neighborhood') p.set('hops', String(hops))
    if (mode === 'flow') { p.set('hops', String(hops + 1)); p.set('window_hours', '72') }
    if (mode === 'path') { p.set('source', account); p.set('target', target); p.set('max_hops', String(hops + 2)) }
    return p.toString()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datasetId, submitted, mode])

  const url = mode === 'overview' ? `/api/graph/network?${qs}` : mode === 'neighborhood' ? `/api/graph/neighborhood/${encodeURIComponent(account)}?${qs}`
    : mode === 'flow' ? `/api/graph/flow/${encodeURIComponent(account)}?${qs}` : `/api/graph/paths?${qs}`
  const ready = mode === 'overview' || (account && (mode !== 'path' || target))
  const { data, error, isFetching } = useQuery({ queryKey: ['graph', url], queryFn: () => api<NetResp>(url), enabled: !!ready })
  const metrics = useQuery({ queryKey: ['metrics', datasetId], queryFn: () => api<Metrics>(`/api/graph/metrics?dataset_id=${datasetId}`) })
  const shown = useMemo(() => merge(data ?? { nodes: [], edges: [] }, extra), [data, extra])
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.type === 'checkbox' ? (e.target as HTMLInputElement).checked : e.target.value })
  const apply = () => { setExtra({ nodes: [], edges: [] }); setNode(null); setEdge(null); setSubmitted((n) => n + 1) }

  const expand = async (n: GNode) => {
    const more = await api<GraphData>(`/api/graph/neighborhood/${n.account_id}?dataset_id=${datasetId}&hops=1&limit=60${f.include_devices ? '&include_devices=true' : ''}`)
    setExtra((x) => merge(x, more))
  }
  const collapse = (n: GNode) => {
    const cy = graph.current?.core()
    if (!cy) return
    cy.getElementById(n.id).neighborhood().nodes().filter((m) => m.degree(false) === 1).style('display', 'none')
  }

  return (
    <div className="space-y-3">
      <Card>
        <CardContent className="space-y-2">
          <div className="flex flex-wrap items-end gap-2">
            <Select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)} aria-label="Mode">
              <option value="overview">Overview (most active accounts)</option>
              <option value="neighborhood">Account neighborhood</option>
              <option value="flow">Trace money forward</option>
              <option value="path">Paths between two accounts</option>
            </Select>
            {mode !== 'overview' && <Input className="w-40" placeholder="Account ID" value={account} onChange={(e) => setAccount(e.target.value)} />}
            {mode === 'path' && <Input className="w-40" placeholder="Target account ID" value={target} onChange={(e) => setTarget(e.target.value)} />}
            {mode !== 'overview' && (
              <Select value={hops} onChange={(e) => setHops(Number(e.target.value))} aria-label="Hops">
                {[1, 2, 3, 4].map((h) => <option key={h} value={h}>{mode === 'path' ? `max ${h + 2} hops` : mode === 'flow' ? `${h + 1} hops` : `${h} hop${h > 1 ? 's' : ''}`}</option>)}
              </Select>
            )}
            <Input type="date" className="w-36" value={f.date_from} onChange={set('date_from')} title="From date" />
            <Input type="date" className="w-36" value={f.date_to} onChange={set('date_to')} title="To date" />
            <Input className="w-24" placeholder="Min amt" value={f.min_amount} onChange={set('min_amount')} />
            <Input className="w-24" placeholder="Max amt" value={f.max_amount} onChange={set('max_amount')} />
            <Input className="w-20" placeholder="CCY" value={f.currency} onChange={set('currency')} />
            <Select value={f.channel} onChange={set('channel')}><option value="">Any channel</option>{['UPI', 'IMPS', 'NEFT', 'RTGS', 'BANK_TRANSFER', 'WALLET', 'CARD', 'CASH'].map((c) => <option key={c}>{c}</option>)}</Select>
            <Select value={f.account_type} onChange={set('account_type')}><option value="">Any account type</option>{['savings', 'current', 'merchant', 'business', 'wallet'].map((c) => <option key={c}>{c}</option>)}</Select>
            {mode === 'overview' && (
              <Select value={f.alert_status} onChange={set('alert_status')}><option value="">All accounts</option><option value="any">Accounts in any alert</option><option value="new">In new alerts</option><option value="under_review">Under review</option><option value="investigation_in_progress">In investigation</option></Select>
            )}
            <Select value={f.limit} onChange={set('limit')} aria-label="Node limit">{['50', '150', '300', '400'].map((l) => <option key={l} value={l}>{l} nodes max</option>)}</Select>
            <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={f.include_devices} onChange={set('include_devices')} /> devices</label>
            <Button onClick={apply} disabled={!ready}>Apply</Button>
          </div>
          <ErrorNote error={error} />
        </CardContent>
      </Card>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_340px]">
        <Card>
          <CardContent className="space-y-2 p-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
              <span>{fmtNum(shown.nodes.length)} nodes · {fmtNum(shown.edges.length)} edges{data?.truncated && ` · showing ${shown.nodes.length} of ${fmtNum(data.total_nodes)} (limit applied)`}{isFetching && ' · loading…'}</span>
              <span className="ml-auto flex items-center gap-1">
                <Input className="h-8 w-40" placeholder="Find account" value={search} onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && graph.current?.focus(search)} />
                <Button size="icon" variant="ghost" onClick={() => graph.current?.focus(search)} aria-label="Find"><Search className="h-4 w-4" /></Button>
                <Select className="h-8 text-xs" value={layout} onChange={(e) => setLayout(e.target.value as typeof layout)}><option value="cose">Force layout</option><option value="concentric">Concentric</option><option value="breadthfirst">Hierarchy</option></Select>
                <Button size="icon" variant="ghost" onClick={() => graph.current?.fit()} aria-label="Fit"><Maximize2 className="h-4 w-4" /></Button>
                <Button size="icon" variant="ghost" onClick={() => graph.current?.showAll()} aria-label="Show hidden"><RotateCcw className="h-4 w-4" /></Button>
                <Button size="icon" variant="ghost" onClick={() => downloadPng(graph.current?.png(), `traceguard-network-${datasetId}.png`)} aria-label="Export PNG"><Camera className="h-4 w-4" /></Button>
              </span>
            </div>
            {!ready ? <Empty>Enter an account ID and press Apply.</Empty> : shown.nodes.length === 0 && !isFetching ? <Empty>No transactions match these filters.</Empty> : (
              <NetworkGraph data={shown} layout={layout} handleRef={graph}
                onNode={(n) => { setNode(n); setEdge(null) }} onEdge={(e) => { setEdge(e); setNode(null) }} onNodeDouble={(n) => n.kind === 'account' && expand(n)} />
            )}
            {data?.paths && (
              <div className="space-y-1 text-xs">
                {data.paths.length === 0 && <p className="text-muted">No path found within the hop limit.</p>}
                {data.paths.map((p, i) => (
                  <button key={i} className="block w-full rounded px-2 py-1 text-left hover:bg-surface-2" onClick={() => graph.current?.highlightPath(p.account_ids.map((x) => `a${x}`))}>
                    {p.accounts.join(' → ')} {p.time_respecting ? <Badge tone="warn">time-ordered transfers exist</Badge> : <Badge>not time-ordered</Badge>}
                  </button>
                ))}
              </div>
            )}
            <p className="text-[11px] text-muted">Orange = highlighted/flagged accounts, grey squares = merchant or business accounts, diamonds = devices. Double-click a node to expand its neighbours.</p>
          </CardContent>
        </Card>
        <div className="space-y-3">
          {node && (
            <Card>
              <CardHeader><CardTitle>{node.kind === 'device' ? 'Device' : 'Account'} {node.label}</CardTitle></CardHeader>
              <CardContent className="space-y-2 text-xs">
                {node.kind === 'account' ? (
                  <>
                    <div className="flex justify-between"><span className="text-muted">Type</span><span>{node.account_type ?? 'unknown'}</span></div>
                    <div className="flex justify-between"><span className="text-muted">Incoming (in view filters)</span><span>{node.in_count}</span></div>
                    <div className="flex justify-between"><span className="text-muted">Outgoing (in view filters)</span><span>{node.out_count}</span></div>
                    <div className="flex flex-wrap gap-1 pt-1">
                      <Button size="sm" variant="outline" onClick={() => expand(node)}><Maximize2 className="h-3.5 w-3.5" />Expand</Button>
                      <Button size="sm" variant="outline" onClick={() => collapse(node)}><Minimize2 className="h-3.5 w-3.5" />Collapse leaves</Button>
                      <Button size="sm" variant="outline" onClick={() => graph.current?.hide(node.id)}><EyeOff className="h-3.5 w-3.5" />Hide</Button>
                      <Link className="inline-flex h-8 items-center rounded-md border border-border px-3 text-accent" to={`/accounts?account=${encodeURIComponent(node.label)}`}>Profile</Link>
                      <Link className="inline-flex h-8 items-center rounded-md border border-border px-3 text-accent" to={`/replay?account=${encodeURIComponent(node.label)}`}>Replay</Link>
                    </div>
                  </>
                ) : <p>Linked to {node.account_count} account(s) in view. Shared devices have common legitimate explanations (households, shared business devices) and are context only.</p>}
              </CardContent>
            </Card>
          )}
          {edge && (
            <Card>
              <CardHeader><CardTitle>{edge.kind === 'USES_DEVICE' ? 'Device link' : 'Transfers'}</CardTitle></CardHeader>
              <CardContent className="space-y-2 text-xs">
                {edge.kind !== 'USES_DEVICE' && (
                  <>
                    <div className="flex justify-between"><span className="text-muted">Transactions</span><span>{edge.count}</span></div>
                    {Object.entries(edge.amount_by_currency ?? {}).map(([c, v]) => <div key={c} className="flex justify-between"><span className="text-muted">Total {c}</span><span>{fmtMoney(v, c)}</span></div>)}
                    <div className="flex justify-between"><span className="text-muted">Period</span><span>{fmtDate(edge.first, false)} – {fmtDate(edge.last, false)}</span></div>
                    <div className="flex justify-between"><span className="text-muted">Channels</span><span>{edge.channels?.join(', ') || '—'}</span></div>
                    <div className="text-muted">Transactions{edge.truncated && ' (most recent shown)'}:</div>
                    <div className="flex flex-wrap gap-1">{edge.transaction_ids?.map((t) => <button key={t} className="rounded bg-surface-2 px-1.5 py-0.5 font-mono" onClick={() => setTxId(t)}>#{t}</button>)}</div>
                  </>
                )}
                {edge.kind === 'USES_DEVICE' && <p>First seen {fmtDate(edge.first)}; last seen {fmtDate(edge.last)}.</p>}
              </CardContent>
            </Card>
          )}
          {txId && <TxDetailCard id={txId} onClose={() => setTxId(null)} />}
          {metrics.data && (
            <Card>
              <CardHeader><CardTitle>Network structure (whole dataset)</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-xs">
                {([['Accounts with transfers', metrics.data.nodes], ['Relationships', metrics.data.edges], ['Connected networks', metrics.data.connected_components],
                  ['Largest network', metrics.data.largest_component], ['Circular groups (SCC > 1)', metrics.data.strongly_connected_groups], ['Communities', metrics.data.communities]] as const)
                  .map(([k, v]) => <div key={k} className="flex justify-between"><span className="text-muted">{k}</span><span>{fmtNum(v)}</span></div>)}
                <div className="pt-2 text-muted">Highest betweenness</div>
                {metrics.data.top_betweenness.slice(0, 6).map((t) => <div key={t.account} className="flex justify-between font-mono"><span>{t.account}</span><span>{t.value.toFixed(4)}</span></div>)}
                <p className="pt-2 text-[11px] text-muted">{metrics.data.betweenness_note} {metrics.data.interpretation}</p>
              </CardContent>
            </Card>
          )}
        </div>
      </div>
    </div>
  )
}

export function NetworkPage() {
  const initial = new URLSearchParams(window.location.search).get('account') ?? undefined
  return (
    <div>
      <PageHeader title="Network Intelligence" icon={Network} />
      <RequireDataset>{(id) => <NetworkExplorer key={id} datasetId={id} initialAccount={initial} />}</RequireDataset>
    </div>
  )
}
