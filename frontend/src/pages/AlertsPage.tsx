import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, HelpCircle, Play, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { Badge, Empty, ErrorNote, PageHeader, RequireDataset, Select, Table } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api, post } from '@/lib/api'
import { fmtDate, fmtMoney, fmtNum } from '@/lib/format'
import { useAuth } from '@/stores/auth'
import { TxDetailCard } from './TransactionsPage'

const VIEWS_KEY = 'tg.alerts.savedFilters'
type SavedView = { name: string; f: Record<string, string | boolean>; sort: string }

export interface AlertSummary {
  id: number; title: string; dataset_id: number; detection_run_id: number; primary_account: string; category: string
  priority: 'high' | 'medium' | 'low'; priority_score: number; severity_score: number; evidence_score: number
  completeness_score: number; status: string; account_count: number; transaction_count: number; rules: string[]
  first_activity: string | null; last_activity: string | null; created_at: string; due_at: string | null; overdue: boolean
  assigned_to: number | null; pending_status?: string | null; closure_requested_by?: number | null
}
interface Rule { rule_key: string; version: number; name: string; category: string; context_only: boolean; explanation: string; strength: number }
interface AlertDetail extends AlertSummary {
  flagged_accounts: { account_id: number; account: string }[]; connected_accounts: string[]; triggered_rules: Rule[]
  score_breakdown: { severity_components: { rule_key: string; value: number }[]; evidence_components: { rule_key: string; category: string; context_only: boolean; points: number }[]
    completeness_components: Record<string, number>; weights: Record<string, number>; formula: string; note: string }
  missing_information: string[]; alternative_explanations: string[]
  evidence: { id: number; rule_key: string; rule_version: number; indicator: string; transaction_id: number | null; account: string | null; reason: string; provenance: Record<string, unknown>; created_at: string }[]
  transactions: { id: number; transaction_id: string; from_account: string; to_account: string; timestamp: string; amount: string; currency: string; channel: string | null; source_record_id: string | null }[]
  feedback: { id: number; feedback: string; explanation: string; user: string; created_at: string }[]
  investigation_ids: number[]; related_alerts: { alert_id: number; title: string; shared_accounts: string[] }[]; disclaimer: string
}

export const STATUS_LABEL: Record<string, string> = {
  new: 'New', under_review: 'Under review', investigation_in_progress: 'Investigation in progress', escalated: 'Escalated for further review',
  closed_insufficient_evidence: 'Closed — insufficient evidence', closed_false_positive: 'Closed — false positive', closed_no_further_action: 'Closed — no further action',
}
const FEEDBACK = { potentially_relevant: 'Potentially relevant', not_enough_information: 'Not enough information', false_positive: 'False positive', requires_further_investigation: 'Requires further investigation', closed_after_review: 'Closed after review' }
export const priorityTone = (p: string) => (p === 'high' ? 'danger' : p === 'medium' ? 'warn' : 'default') as 'danger' | 'warn' | 'default'

function ScoreBar({ label, value, hint }: { label: string; value: number; hint: string }) {
  return (
    <div title={hint}>
      <div className="flex justify-between text-xs"><span className="text-muted">{label}</span><span className="tabular-nums">{value.toFixed(0)}</span></div>
      <div className="mt-1 h-1.5 rounded bg-surface-2"><div className="h-1.5 rounded bg-accent" style={{ width: `${Math.min(100, value)}%` }} /></div>
    </div>
  )
}

export function AlertDetailPanel({ id, onClose }: { id: number; onClose?: () => void }) {
  const qc = useQueryClient()
  const role = useAuth((s) => s.user?.role)
  const canReview = role !== 'viewer'
  const { data: a, error } = useQuery({ queryKey: ['alert', id], queryFn: () => api<AlertDetail>(`/api/alerts/${id}`) })
  const [fb, setFb] = useState('potentially_relevant')
  const [why, setWhy] = useState('')
  const [tx, setTx] = useState<number | null>(null)
  const refresh = () => { qc.invalidateQueries({ queryKey: ['alert', id] }); qc.invalidateQueries({ queryKey: ['alerts'] }) }
  const feedback = useMutation({ mutationFn: () => post(`/api/alerts/${id}/feedback`, { feedback: fb, explanation: why }), onSuccess: () => { setWhy(''); refresh() } })
  const status = useMutation({ mutationFn: (s: string) => api(`/api/alerts/${id}`, { method: 'PATCH', body: JSON.stringify({ status: s }) }), onSuccess: refresh })
  const decide = useMutation({ mutationFn: (approve: boolean) => post(`/api/alerts/${id}/closure`, { approve }), onSuccess: refresh })
  const me = useAuth((st) => st.user)
  if (error) return <ErrorNote error={error} />
  if (!a) return <Card><Empty>Loading…</Empty></Card>
  const core = a.triggered_rules.filter((r) => !r.context_only)
  const context = a.triggered_rules.filter((r) => r.context_only)
  return (
    <div className="space-y-3">
      <Card>
        <CardHeader className="flex items-start justify-between gap-2">
          <div>
            <CardTitle>Alert #{a.id}: {a.title}</CardTitle>
            <div className="mt-1 flex flex-wrap gap-1.5 text-xs"><Badge tone={priorityTone(a.priority)}>{a.priority} priority</Badge><Badge>{a.category}</Badge><Badge tone="accent">{STATUS_LABEL[a.status]}</Badge>
              <span className="text-muted">run #{a.detection_run_id} · {fmtDate(a.first_activity)} – {fmtDate(a.last_activity)}</span></div>
          </div>
          {onClose && <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></Button>}
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="rounded bg-surface-2 p-2 text-xs text-muted">{a.disclaimer}</p>
          {a.pending_status && <div className="flex flex-wrap items-center gap-2 rounded border border-border p-2 text-xs">
            <Badge tone="warn">awaiting second approval</Badge>
            <span>Closure as “{STATUS_LABEL[a.pending_status] ?? a.pending_status}” was requested. High-priority alerts need a second reviewer (four-eyes).</span>
            {me && me.id !== a.closure_requested_by && me.role !== 'viewer' && <>
              <Button size="sm" onClick={() => decide.mutate(true)}>Approve closure</Button>
              <Button size="sm" variant="outline" onClick={() => decide.mutate(false)}>Reject</Button></>}
            <ErrorNote error={decide.error} />
          </div>}
          <section>
            <h4 className="mb-2 flex items-center gap-1.5 text-sm font-semibold"><HelpCircle className="h-4 w-4 text-accent" />Why was this flagged?</h4>
            <ul className="space-y-2">
              {core.map((r) => (
                <li key={r.rule_key} className="rounded border border-border p-2 text-sm">
                  <div className="flex items-center justify-between"><b>{r.name}</b><span className="text-[11px] text-muted">{r.rule_key} v{r.version} · {r.category}</span></div>
                  <p className="text-muted">{r.explanation}</p>
                </li>
              ))}
              {context.map((r) => (
                <li key={r.rule_key} className="rounded border border-dashed border-border p-2 text-sm">
                  <div className="flex items-center justify-between"><span>{r.name} <Badge>context only</Badge></span><span className="text-[11px] text-muted">{r.rule_key} v{r.version}</span></div>
                  <p className="text-muted">{r.explanation}</p>
                  <p className="text-[11px] text-muted">Context signals never create an alert on their own.</p>
                </li>
              ))}
            </ul>
          </section>
          <section className="grid gap-3 md:grid-cols-2">
            <div className="space-y-2">
              <h4 className="text-sm font-semibold">Ranking — four separate measures</h4>
              <ScoreBar label="Detection severity" value={a.severity_score} hint="How far the strongest pattern exceeds its threshold" />
              <ScoreBar label="Evidence strength" value={a.evidence_score} hint="How many independent indicators agree" />
              <ScoreBar label="Data completeness" value={a.completeness_score} hint="How much of the needed data is present" />
              <ScoreBar label="Investigation priority" value={a.priority_score} hint="Weighted combination used for queue ordering" />
              <p className="text-[11px] text-muted">{a.score_breakdown.formula} with weights {Object.entries(a.score_breakdown.weights).map(([k, v]) => `${k} ${v}`).join(', ')}. {a.score_breakdown.note}</p>
            </div>
            <div className="space-y-1 text-xs">
              <h4 className="text-sm font-semibold">Contributions</h4>
              {a.score_breakdown.severity_components.map((c) => <div key={c.rule_key} className="flex justify-between"><span>severity · {c.rule_key}</span><span>{c.value}</span></div>)}
              {a.score_breakdown.evidence_components.map((c) => <div key={c.rule_key} className="flex justify-between"><span>evidence · {c.rule_key}{c.context_only ? ' (context)' : ''}</span><span>+{c.points}</span></div>)}
              {Object.entries(a.score_breakdown.completeness_components).map(([k, v]) => <div key={k} className="flex justify-between"><span>completeness · {k}</span><span>{v}%</span></div>)}
            </div>
          </section>
          <section className="grid gap-3 md:grid-cols-2">
            <div><h4 className="mb-1 text-sm font-semibold">What information is missing</h4><ul className="list-disc space-y-1 pl-4 text-xs text-muted">{a.missing_information.map((m) => <li key={m}>{m}</li>)}</ul></div>
            <div><h4 className="mb-1 text-sm font-semibold">Possible alternative explanations</h4><ul className="list-disc space-y-1 pl-4 text-xs text-muted">{a.alternative_explanations.map((m) => <li key={m}>{m}</li>)}</ul></div>
          </section>
          <section>
            <h4 className="mb-1 text-sm font-semibold">Flagged accounts ({a.flagged_accounts.length}) · connected ({a.connected_accounts.length})</h4>
            <div className="flex flex-wrap gap-1 text-xs">
              {a.flagged_accounts.map((f) => <Link key={f.account_id} to={`/accounts?account=${encodeURIComponent(f.account)}`} className="rounded bg-warn/15 px-1.5 py-0.5 font-mono text-warn">{f.account}</Link>)}
            </div>
            <div className="mt-2 flex gap-2 text-xs">
              <Link className="text-accent" to={`/network?account=${encodeURIComponent(a.primary_account)}`}>Open in network</Link>
              <Link className="text-accent" to={`/replay?account=${encodeURIComponent(a.primary_account)}`}>Replay money flow</Link>
              {a.investigation_ids.map((i) => <Link key={i} className="text-accent" to={`/investigations/${i}`}>Investigation #{i}</Link>)}
            </div>
          </section>
          <section>
            <h4 className="mb-1 text-sm font-semibold">Supporting transactions ({a.transactions.length})</h4>
            <div className="max-h-64 overflow-auto">
              <Table head={['Time', 'Transaction', 'From → To', 'Amount', 'Channel']}>
                {a.transactions.map((t) => (
                  <tr key={t.id} className="cursor-pointer hover:bg-surface-2" onClick={() => setTx(t.id)}>
                    <td className="px-3 py-1 text-xs whitespace-nowrap">{fmtDate(t.timestamp)}</td><td className="px-3 py-1 font-mono text-xs">{t.transaction_id}</td>
                    <td className="px-3 py-1 font-mono text-xs">{t.from_account} → {t.to_account}</td><td className="px-3 py-1 text-right">{fmtMoney(t.amount, t.currency)}</td><td className="px-3 py-1">{t.channel ?? '—'}</td>
                  </tr>
                ))}
              </Table>
            </div>
          </section>
          <details>
            <summary className="cursor-pointer text-sm font-semibold">Evidence records ({a.evidence.length}, immutable)</summary>
            <div className="mt-2 max-h-64 space-y-1 overflow-auto text-xs">
              {a.evidence.map((e) => (
                <div key={e.id} className="rounded border border-border p-1.5">
                  <span className="font-mono">E{e.id}</span> · {e.rule_key} v{e.rule_version} · {e.transaction_id ? `tx #${e.transaction_id}` : `account ${e.account}`} — {e.reason}
                  <div className="text-[11px] text-muted">provenance: {JSON.stringify(e.provenance)}</div>
                </div>
              ))}
            </div>
          </details>
          {a.related_alerts.length > 0 && (
            <section><h4 className="mb-1 text-sm font-semibold">Alerts sharing accounts</h4>
              {a.related_alerts.map((r) => <div key={r.alert_id} className="text-xs">#{r.alert_id} {r.title} — shared: {r.shared_accounts.join(', ')}</div>)}</section>
          )}
          <section className="space-y-2 border-t border-border pt-3">
            <h4 className="text-sm font-semibold">Review</h4>
            {canReview ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Select value={a.status} onChange={(e) => status.mutate(e.target.value)} aria-label="Alert status">
                    {Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </Select>
                </div>
                <div className="flex flex-wrap items-start gap-2">
                  <Select value={fb} onChange={(e) => setFb(e.target.value)} aria-label="Feedback">{Object.entries(FEEDBACK).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
                  <textarea className="min-h-16 flex-1 rounded-md border border-border bg-surface-2 p-2 text-sm" placeholder="Explanation (required for false positive)" value={why} onChange={(e) => setWhy(e.target.value)} />
                  <Button onClick={() => feedback.mutate()} disabled={feedback.isPending}>Submit feedback</Button>
                </div>
                <ErrorNote error={feedback.error ?? status.error} />
              </>
            ) : <p className="text-xs text-muted">Viewer role: read-only.</p>}
            {a.feedback.map((f) => <div key={f.id} className="text-xs"><Badge>{FEEDBACK[f.feedback as keyof typeof FEEDBACK]}</Badge> {f.user} · {fmtDate(f.created_at)} — {f.explanation || <i>no explanation</i>}</div>)}
          </section>
        </CardContent>
      </Card>
      {tx && <TxDetailCard id={tx} onClose={() => setTx(null)} />}
    </div>
  )
}

function RunDetection({ datasetId }: { datasetId: number }) {
  const qc = useQueryClient()
  const [scope, setScope] = useState('full')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [accounts, setAccounts] = useState('')
  const [runId, setRunId] = useState<number | null>(null)
  // Runs execute in the background: poll until the run finishes.
  const status = useQuery({
    queryKey: ['run', runId], enabled: runId !== null,
    queryFn: () => api<{ id: number; status: string; error: string | null; stats: { alerts?: number; watchlist_hits?: number } }>(`/api/detection/runs/${runId}`),
    refetchInterval: (q) => (q.state.data && !['queued', 'running'].includes(q.state.data.status) ? false : 2000),
  })
  const done = status.data && !['queued', 'running'].includes(status.data.status)
  useEffect(() => {
    if (done) { qc.invalidateQueries({ queryKey: ['alerts'] }); qc.invalidateQueries({ queryKey: ['alert-groups'] }) }
  }, [done, runId, qc])
  const busy = runId !== null && !done
  const run = useMutation({
    mutationFn: () => post<{ id: number; status: string }>('/api/detection/run', {
      dataset_id: datasetId, scope, date_from: from ? new Date(from).toISOString() : null, date_to: to ? new Date(to).toISOString() : null,
      accounts: accounts.split(/[\s,]+/).filter(Boolean),
    }),
    onSuccess: (r) => setRunId(r.id),
  })
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Scope"><option value="full">Whole dataset</option><option value="date_range">Date range</option><option value="accounts">Re-evaluate accounts</option></Select>
      {scope === 'date_range' && <><Input type="date" className="w-36" value={from} onChange={(e) => setFrom(e.target.value)} /><Input type="date" className="w-36" value={to} onChange={(e) => setTo(e.target.value)} /></>}
      {scope === 'accounts' && <Input className="w-56" placeholder="Account IDs, comma separated" value={accounts} onChange={(e) => setAccounts(e.target.value)} />}
      <Button onClick={() => run.mutate()} disabled={run.isPending || busy}><Play className="h-4 w-4" />{run.isPending || busy ? 'Running…' : 'Run detection'}</Button>
      {busy && <span className="text-xs text-muted" role="status">Run #{runId} {status.data?.status ?? 'queued'}… you can keep working; results appear when it finishes.</span>}
      {done && status.data?.status === 'completed' && <span className="text-xs text-ok" role="status">Run #{runId}: {status.data.stats.alerts ?? 0} alerts{status.data.stats.watchlist_hits ? `, ${status.data.stats.watchlist_hits} watchlist match(es)` : ''}</span>}
      {done && status.data?.status === 'failed' && <span className="text-xs text-danger" role="alert">Run #{runId} failed: {status.data.error}</span>}
      <ErrorNote error={run.error} />
    </div>
  )
}

function Groups({ datasetId }: { datasetId: number }) {
  const nav = useNavigate()
  const { data } = useQuery({ queryKey: ['alert-groups', datasetId], queryFn: () => api<{ alert_ids: number[]; titles: string[]; accounts: string[]; max_priority_score: number }[]>(`/api/alerts/groups?dataset_id=${datasetId}`) })
  const create = useMutation({
    mutationFn: (ids: number[]) => post<{ id: number }>('/api/investigations', { title: `Grouped alerts ${ids.join(', ')}`, alert_ids: ids }),
    onSuccess: (inv) => nav(`/investigations/${inv.id}`),
  })
  if (!data?.length) return null
  return (
    <Card>
      <CardHeader><CardTitle>Overlapping alerts — consider one investigation</CardTitle></CardHeader>
      <CardContent className="space-y-2 text-xs">
        {data.map((g) => (
          <div key={g.alert_ids.join()} className="flex items-center justify-between gap-2 rounded border border-border p-2">
            <span>Alerts {g.alert_ids.map((i) => `#${i}`).join(', ')} share accounts ({g.accounts.slice(0, 6).join(', ')}{g.accounts.length > 6 ? '…' : ''})</span>
            <Button size="sm" variant="outline" onClick={() => create.mutate(g.alert_ids)}>Group into investigation</Button>
          </div>
        ))}
        <p className="text-muted">Original alerts and their evidence stay unchanged and traceable.</p>
      </CardContent>
    </Card>
  )
}

function BulkBar({ ids, onDone }: { ids: number[]; onDone: () => void }) {
  const qc = useQueryClient()
  const [status, setStatus] = useState('')
  const [assignee, setAssignee] = useState('')
  const users = useQuery({ queryKey: ['users'], queryFn: () => api<{ id: number; username: string; is_active: boolean }[]>('/api/users') })
  const apply = useMutation({
    mutationFn: () => post<{ updated: number }>('/api/alerts/bulk', { alert_ids: ids, status: status || null, assigned_to: assignee === '' ? null : Number(assignee), note: 'bulk update' }),
    onSuccess: () => { setStatus(''); setAssignee(''); qc.invalidateQueries({ queryKey: ['alerts'] }); qc.invalidateQueries({ queryKey: ['alert'] }); onDone() },
  })
  return (
    <div className="flex flex-wrap items-center gap-2 rounded border border-accent/40 bg-accent/5 p-2 text-xs">
      <b>{ids.length} selected</b>
      <Select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Bulk status"><option value="">Keep status</option>{Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
      <Select value={assignee} onChange={(e) => setAssignee(e.target.value)} aria-label="Bulk assignee"><option value="">Keep assignee</option><option value="0">Unassign</option>{users.data?.filter((u) => u.is_active).map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}</Select>
      <Button size="sm" onClick={() => apply.mutate()} disabled={apply.isPending || (!status && assignee === '')}>Apply</Button>
      <Button size="sm" variant="ghost" onClick={onDone}>Clear selection</Button>
      <ErrorNote error={apply.error} />
    </div>
  )
}

function AlertCenter({ datasetId }: { datasetId: number }) {
  const [f, setF] = useState({ status: '', priority: '', category: '', account: '', q: '', min_completeness: '', open_only: true, mine: false, overdue: false, pending_approval: false })
  const [sort, setSort] = useState('-priority_score')
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(() => Number(localStorage.getItem('tg.alerts.pageSize')) || 50)
  const [views, setViews] = useState<SavedView[]>(() => JSON.parse(localStorage.getItem(VIEWS_KEY) || '[]'))
  const saveViews = (v: SavedView[]) => { setViews(v); localStorage.setItem(VIEWS_KEY, JSON.stringify(v)) }
  const [sel, setSel] = useState<number | null>(null)
  const [checked, setChecked] = useState<number[]>([])
  const nav = useNavigate()
  const role = useAuth((s) => s.user?.role)
  const p = new URLSearchParams({ dataset_id: String(datasetId), sort, page: String(page), page_size: String(size) })
  Object.entries(f).forEach(([k, v]) => v && p.set(k, String(v)))
  const { data, error } = useQuery({ queryKey: ['alerts', p.toString()], queryFn: () => api<{ total: number; items: AlertSummary[] }>(`/api/alerts?${p}`) })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => { setF({ ...f, [k]: e.target.type === 'checkbox' ? (e.target as HTMLInputElement).checked : e.target.value }); setPage(1) }
  const create = useMutation({ mutationFn: () => post<{ id: number }>('/api/investigations', { title: `Investigation of alerts ${checked.join(', ')}`, alert_ids: checked }), onSuccess: (i) => nav(`/investigations/${i.id}`) })
  const pages = data ? Math.max(1, Math.ceil(data.total / size)) : 1
  const canRun = role === 'admin' || role === 'investigator'
  return (
    <div className="space-y-3">
      {canRun && <Card><CardContent><RunDetection datasetId={datasetId} /></CardContent></Card>}
      <Groups datasetId={datasetId} />
      <div className="grid gap-3 2xl:grid-cols-[minmax(0,1fr)_640px]">
        <Card>
          <CardContent className="space-y-2">
            <div className="flex flex-wrap gap-2">
              <Input className="w-48" placeholder="Search title" value={f.q} onChange={set('q')} />
              <Input className="w-36" placeholder="Account ID" value={f.account} onChange={set('account')} />
              <Select value={f.status} onChange={set('status')}><option value="">Any status</option>{Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
              <Select value={f.priority} onChange={set('priority')}><option value="">Any priority</option><option>high</option><option>medium</option><option>low</option></Select>
              <Select value={f.category} onChange={set('category')}><option value="">Any category</option>{['network', 'temporal', 'account', 'relationship', 'anomaly', 'watchlist'].map((c) => <option key={c}>{c}</option>)}</Select>
              <Select value={f.min_completeness} onChange={set('min_completeness')}><option value="">Any completeness</option><option value="60">Completeness ≥ 60</option><option value="80">Completeness ≥ 80</option></Select>
              <Select value={sort} onChange={(e) => setSort(e.target.value)}><option value="-priority_score">Priority ↓</option><option value="-created_at">Newest</option><option value="-evidence_score">Evidence ↓</option><option value="-completeness_score">Completeness ↓</option></Select>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={f.open_only} onChange={set('open_only')} /> open only</label>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={f.mine} onChange={set('mine')} /> assigned to me</label>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={f.overdue} onChange={set('overdue')} /> overdue</label>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={f.pending_approval} onChange={set('pending_approval')} /> awaiting approval</label>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Select aria-label="Saved filters" value="" onChange={(e) => { const v = views.find((x) => x.name === e.target.value); if (v) { setF({ ...f, ...(v.f as Partial<typeof f>) }); setSort(v.sort); setPage(1) } }}>
                <option value="">Saved filters{views.length ? ` (${views.length})` : ''}</option>
                {views.map((v) => <option key={v.name} value={v.name}>{v.name}</option>)}
              </Select>
              <Button size="sm" variant="outline" onClick={() => { const name = window.prompt('Name for this filter'); if (name?.trim()) saveViews([...views.filter((v) => v.name !== name.trim()), { name: name.trim(), f, sort }]) }}>Save current</Button>
              {views.length > 0 && <Button size="sm" variant="ghost" onClick={() => { const name = window.prompt('Delete which saved filter?', views[views.length - 1].name); if (name) saveViews(views.filter((v) => v.name !== name)) }}>Delete…</Button>}
            </div>
            <ErrorNote error={error ?? create.error} />
            {checked.length > 0 && role !== 'viewer' && <BulkBar ids={checked} onDone={() => setChecked([])} />}
            <div className="flex items-center justify-between text-xs text-muted">
              <span>{fmtNum(data?.total)} alerts {checked.length > 0 && canRun && <Button size="sm" className="ml-2" onClick={() => create.mutate()}>Create investigation from {checked.length}</Button>}</span>
              <span className="flex items-center gap-2"><Select aria-label="Alerts per page" value={String(size)} onChange={(e) => { const n = Number(e.target.value); setSize(n); localStorage.setItem('tg.alerts.pageSize', String(n)); setPage(1) }}>{[25, 50, 100, 200].map((n) => <option key={n} value={n}>{n} / page</option>)}</Select><Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</Button>{page}/{pages}<Button size="sm" variant="outline" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button></span>
            </div>
            {data?.items.length === 0 ? <Empty>No alerts. Run detection, or relax filters.</Empty> : (
              <Table head={[<input key="all" type="checkbox" aria-label="Select all on this page" checked={!!data?.items.length && data.items.every((a) => checked.includes(a.id))} onChange={(e) => setChecked(e.target.checked ? [...new Set([...checked, ...(data?.items.map((a) => a.id) ?? [])])] : checked.filter((x) => !data?.items.some((a) => a.id === x)))} />, 'Priority', 'Alert', 'Status', 'Due', 'Sev', 'Evid', 'Compl', 'Tx', 'Activity']}>
                {data?.items.map((a) => (
                  <tr key={a.id} className={`cursor-pointer hover:bg-surface-2 ${sel === a.id ? 'bg-surface-2' : ''}`} onClick={() => setSel(a.id)}>
                    <td className="px-2" onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select alert ${a.id}`} checked={checked.includes(a.id)} onChange={(e) => setChecked(e.target.checked ? [...checked, a.id] : checked.filter((x) => x !== a.id))} /></td>
                    <td className="px-3 py-1.5"><Badge tone={priorityTone(a.priority)}>{a.priority} {a.priority_score.toFixed(0)}</Badge></td>
                    <td className="px-3 py-1.5"><div className="font-medium">#{a.id} {a.title}</div><div className="text-[11px] text-muted">{a.rules.join(', ')}</div></td>
                    <td className="px-3 py-1.5 text-xs">{STATUS_LABEL[a.status]}</td>
                    <td className="px-3 py-1.5 text-xs whitespace-nowrap">{a.overdue ? <Badge tone="danger">overdue</Badge> : a.due_at && !a.status.startsWith('closed') ? fmtDate(a.due_at, false) : '—'}</td>
                    <td className="px-3 py-1.5 tabular-nums">{a.severity_score.toFixed(0)}</td><td className="px-3 py-1.5 tabular-nums">{a.evidence_score.toFixed(0)}</td>
                    <td className="px-3 py-1.5 tabular-nums">{a.completeness_score.toFixed(0)}</td><td className="px-3 py-1.5 tabular-nums">{a.transaction_count}</td>
                    <td className="px-3 py-1.5 text-xs whitespace-nowrap">{fmtDate(a.first_activity, false)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </CardContent>
        </Card>
        <div>{sel ? <AlertDetailPanel id={sel} onClose={() => setSel(null)} /> : <Card><Empty>Select an alert to see why it was flagged.</Empty></Card>}</div>
      </div>
    </div>
  )
}

export function AlertsPage() {
  return <div><PageHeader title="Alert Center" icon={Bell} /><RequireDataset>{(id) => <AlertCenter key={id} datasetId={id} />}</RequireDataset></div>
}
