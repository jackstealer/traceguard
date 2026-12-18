import { useQuery } from '@tanstack/react-query'
import { UserSearch } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge, Empty, ErrorNote, PageHeader, RequireDataset, Stat, Table } from '@/components/common'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { useChartTheme } from '@/charts/theme'
import { api } from '@/lib/api'
import { fmtDate, fmtMoney, fmtNum } from '@/lib/format'
import { CopilotPanel } from './InvestigationsPage'

interface Period { incoming_count: number; outgoing_count: number; incoming_amount: Record<string, number>; outgoing_amount: Record<string, number>; counterparties: number; active_days: number }
interface Profile {
  identity: { account_id: number; external_id: string; customer_id: number | null; account_type: string | null; account_created_at: string | null; institution: string | null; country: string | null; currency: string | null; dataset_id: number }
  financial: { incoming_by_currency: Record<string, number>; outgoing_by_currency: Record<string, number>; average_by_currency: Record<string, number>; transaction_count: number; non_completed_count: number; status_counts: Record<string, number>; active_days: number; per_active_day: number; first_activity: string | null; last_activity: string | null; currency_note: string }
  top_counterparties: { account_id: number; account: string; account_type: string | null; transactions: number; sent_by_currency: Record<string, number>; received_by_currency: Record<string, number> }[]
  network: { unique_counterparties: number; in_degree: number; out_degree: number; degree_centrality: number; betweenness: number; community_id: number | null; community_size: number; component_size: number; devices: { device: string; shared_with: number }[]; position_note: string }
  relationship_timeline: { counterparty: string; first_seen: string; direction: string; first_transaction_id: number }[]
  history: { previous_window: string; current_window: string; previous: Period; current: Period; notable_changes: string[]; new_counterparties: string[]; monthly: { month: string; incoming: number; outgoing: number }[]; note: string }
  alerts: { id: number; title: string; status: string; priority: string; run_id: number }[]
  investigation_ids: number[]; missing_fields: string[]
}

const money = (m: Record<string, number>) => Object.entries(m).map(([c, v]) => fmtMoney(v, c)).join(' · ') || '—'

interface Match { account_id: number; account: string; dataset_id: number; dataset: string | null; same_dataset: boolean; confidence: number; reasons: string[] }

/** Entity resolution: the same party in other datasets, by shared account, customer or device identifiers. */
function EntityMatches({ id }: { id: number }) {
  const { data, error } = useQuery({ queryKey: ['matches', id], queryFn: () => api<{ matches: Match[]; note?: string }>(`/api/accounts/${id}/matches`) })
  return (
    <Card>
      <CardHeader><CardTitle>Same party elsewhere (entity resolution)</CardTitle></CardHeader>
      <CardContent className="text-xs space-y-1">
        <ErrorNote error={error} />
        {data && (data.matches.length ? <Table head={['Account', 'Dataset', 'Confidence', 'Why']}>
          {data.matches.map((m) => <tr key={m.account_id}><td className="px-3 py-1 font-mono">{m.account}</td>
            <td className="px-3 py-1">{m.same_dataset ? 'this dataset' : m.dataset}</td>
            <td className="px-3 py-1"><Badge tone={m.confidence >= 0.85 ? 'danger' : 'warn'}>{Math.round(m.confidence * 100)}%</Badge></td>
            <td className="px-3 py-1">{m.reasons.join('; ')}</td></tr>)}
        </Table> : <Empty>No matching account, customer or device identifiers in other datasets you can see.</Empty>)}
        {data?.note && <p className="text-muted">{data.note}</p>}
      </CardContent>
    </Card>
  )
}

function ProfileView({ id }: { id: number }) {
  const { data: p, error } = useQuery({ queryKey: ['profile', id], queryFn: () => api<Profile>(`/api/accounts/${id}/profile`) })
  const ct = useChartTheme()
  if (error) return <ErrorNote error={error} />
  if (!p) return <Empty>Loading profile…</Empty>
  const h = p.history
  const row = (k: string, a: React.ReactNode, b: React.ReactNode) => <tr><td className="px-3 py-1 text-muted">{k}</td><td className="px-3 py-1">{a}</td><td className="px-3 py-1">{b}</td></tr>
  return (
    <div className="space-y-3">
      <Card>
        <CardHeader className="flex items-center justify-between">
          <CardTitle>Account {p.identity.external_id}</CardTitle>
          <div className="flex gap-3 text-xs"><Link className="text-accent" to={`/network?account=${encodeURIComponent(p.identity.external_id)}`}>Network</Link><Link className="text-accent" to={`/replay?account=${encodeURIComponent(p.identity.external_id)}`}>Replay</Link><Link className="text-accent" to={`/transactions`}>Transactions</Link></div>
        </CardHeader>
        <CardContent className="grid gap-2 text-xs md:grid-cols-4">
          {[['Pseudonymous customer', p.identity.customer_id ?? '—'], ['Type', p.identity.account_type ?? 'unknown'], ['Opened', fmtDate(p.identity.account_created_at, false)], ['Institution', p.identity.institution ?? '—'],
            ['Country', p.identity.country ?? '—'], ['Currency', p.identity.currency ?? '—'], ['Dataset', `#${p.identity.dataset_id}`], ['Missing fields', p.missing_fields.join(', ') || 'none']]
            .map(([k, v]) => <div key={String(k)}><div className="text-muted">{k}</div><div className="font-medium">{v}</div></div>)}
        </CardContent>
      </Card>
      <div className="grid gap-3 md:grid-cols-4">
        <Stat label="Total incoming" value={<span className="text-base">{money(p.financial.incoming_by_currency)}</span>} hint="Completed transactions only" />
        <Stat label="Total outgoing" value={<span className="text-base">{money(p.financial.outgoing_by_currency)}</span>} hint={p.financial.currency_note} />
        <Stat label="Transactions" value={fmtNum(p.financial.transaction_count)} hint={`${p.financial.non_completed_count} not completed; avg ${money(p.financial.average_by_currency)}`} />
        <Stat label="Frequency" value={`${p.financial.per_active_day}/day`} hint={`${p.financial.active_days} active days · ${fmtDate(p.financial.first_activity, false)} – ${fmtDate(p.financial.last_activity, false)}`} />
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Historical comparison</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-xs">
            <Table head={['Measure (per 30 days)', 'Previous', 'Current']}>
              {row('Incoming transactions', h.previous.incoming_count, h.current.incoming_count)}
              {row('Outgoing transactions', h.previous.outgoing_count, h.current.outgoing_count)}
              {row('Incoming value', money(h.previous.incoming_amount), money(h.current.incoming_amount))}
              {row('Outgoing value', money(h.previous.outgoing_amount), money(h.current.outgoing_amount))}
              {row('Counterparties', h.previous.counterparties, h.current.counterparties)}
              {row('Active days', h.previous.active_days, h.current.active_days)}
            </Table>
            <p className="text-muted">Previous: {h.previous_window}. Current: {h.current_window}.</p>
            {h.notable_changes.map((c) => <p key={c} className="text-warn">• {c}</p>)}
            {h.new_counterparties.length > 0 && <p>New counterparties recently: <span className="font-mono">{h.new_counterparties.join(', ')}</span></p>}
            <p className="text-muted">{h.note}</p>
            <div className="h-56">
              <ResponsiveContainer>
                <BarChart data={h.monthly}><CartesianGrid stroke={ct.grid} vertical={false} /><XAxis dataKey="month" tick={ct.tick} /><YAxis tick={ct.tick} /><Tooltip contentStyle={ct.tooltip} /><Legend />
                  <Bar dataKey="incoming" fill={ct.series[0]} name="Incoming tx" /><Bar dataKey="outgoing" fill={ct.series[1]} name="Outgoing tx" /></BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Network intelligence</CardTitle></CardHeader>
          <CardContent className="space-y-1 text-xs">
            {[['Unique counterparties', p.network.unique_counterparties], ['In / out degree', `${p.network.in_degree} / ${p.network.out_degree}`], ['Degree centrality', p.network.degree_centrality],
              ['Betweenness', p.network.betweenness], ['Community', p.network.community_id === null ? '—' : `#${p.network.community_id} (${p.network.community_size} accounts)`], ['Connected network size', p.network.component_size]]
              .map(([k, v]) => <div key={String(k)} className="flex justify-between"><span className="text-muted">{k}</span><span>{v}</span></div>)}
            {p.network.devices.map((d) => <div key={d.device} className="flex justify-between"><span className="text-muted">Device {d.device}</span><span>shared with {d.shared_with}</span></div>)}
            <p className="pt-1 text-muted">{p.network.position_note}</p>
            <div className="pt-2 font-medium">Related alerts</div>
            {p.alerts.length ? p.alerts.map((a) => <div key={a.id}><Badge tone={a.priority === 'high' ? 'danger' : 'warn'}>{a.priority}</Badge> <Link className="text-accent" to="/alerts">#{a.id}</Link> {a.title} · run {a.run_id} · {a.status}</div>) : <p className="text-muted">None</p>}
            {p.investigation_ids.length > 0 && <div className="pt-1">Investigations: {p.investigation_ids.map((i) => <Link key={i} className="mr-2 text-accent" to={`/investigations/${i}`}>#{i}</Link>)}</div>}
          </CardContent>
        </Card>
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Top counterparties</CardTitle></CardHeader>
          <CardContent>
            <Table head={['Account', 'Type', 'Tx', 'Sent', 'Received']}>
              {p.top_counterparties.map((c) => <tr key={c.account_id}><td className="px-3 py-1 font-mono text-xs">{c.account}</td><td className="px-3 py-1 text-xs">{c.account_type ?? '—'}</td><td className="px-3 py-1">{c.transactions}</td><td className="px-3 py-1 text-xs">{money(c.sent_by_currency)}</td><td className="px-3 py-1 text-xs">{money(c.received_by_currency)}</td></tr>)}
            </Table>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Relationship timeline (first contact with each counterparty)</CardTitle></CardHeader>
          <CardContent className="max-h-80 overflow-auto text-xs">
            {p.relationship_timeline.map((r) => <div key={r.counterparty} className="flex justify-between border-b border-border py-1"><span className="font-mono">{r.direction === 'in' ? '←' : '→'} {r.counterparty}</span><span className="text-muted">{fmtDate(r.first_seen)} · tx #{r.first_transaction_id}</span></div>)}
          </CardContent>
        </Card>
      </div>
      <EntityMatches id={id} />
      <CopilotPanel ctx={{ account: p.identity.external_id, dataset_id: p.identity.dataset_id }} />
    </div>
  )
}

function AccountIntel({ datasetId }: { datasetId: number }) {
  const initial = new URLSearchParams(window.location.search).get('account') ?? ''
  const [q, setQ] = useState(initial)
  const [sel, setSel] = useState<number | null>(null)
  const list = useQuery({ queryKey: ['accounts', datasetId, q], queryFn: () => api<{ total: number; items: { id: number; external_id: string; account_type: string | null; transactions: number; in_alerts: boolean }[] }>(`/api/accounts?dataset_id=${datasetId}&q=${encodeURIComponent(q)}&page_size=100`) })
  useEffect(() => {
    if (initial) api<{ id: number }>(`/api/accounts/lookup?dataset_id=${datasetId}&external_id=${encodeURIComponent(initial)}`).then((r) => setSel(r.id)).catch(() => undefined)
  }, [datasetId, initial])
  return (
    <div className="grid gap-3 xl:grid-cols-[300px_1fr]">
      <Card>
        <CardContent className="space-y-2 p-3">
          <Input placeholder="Search account ID" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="text-[11px] text-muted">{fmtNum(list.data?.total)} accounts</div>
          <div className="max-h-[70vh] overflow-auto text-xs">
            {list.data?.items.map((a) => (
              <button key={a.id} onClick={() => setSel(a.id)} className={`flex w-full justify-between border-b border-border px-2 py-1.5 text-left hover:bg-surface-2 ${sel === a.id ? 'bg-surface-2' : ''}`}>
                <span className="font-mono">{a.external_id} {a.in_alerts && <Badge tone="warn">alert</Badge>}</span><span className="text-muted">{a.account_type ?? '?'} · {a.transactions}</span>
              </button>
            ))}
          </div>
        </CardContent>
      </Card>
      <div>{sel ? <ProfileView id={sel} /> : <Card><Empty>Select an account to view its intelligence profile.</Empty></Card>}</div>
    </div>
  )
}

export function AccountsPage() {
  return <div><PageHeader title="Account Intelligence" icon={UserSearch} /><RequireDataset>{(id) => <AccountIntel key={id} datasetId={id} />}</RequireDataset></div>
}
