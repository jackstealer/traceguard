import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Camera, FileDown, FolderSearch, Maximize2, MessageSquareText, PlayCircle, Send } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { Badge, Empty, ErrorNote, PageHeader, Select, Table, download } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { NetworkGraph, downloadPng, type GraphData, type GraphHandle } from '@/graph/NetworkGraph'
import { api, post } from '@/lib/api'
import { fmtDate, fmtMoney } from '@/lib/format'
import { useAuth } from '@/stores/auth'
import { STATUS_LABEL, priorityTone, type AlertSummary } from './AlertsPage'
import { FilingPanel } from './FilingPanel'
import { TxDetailCard } from './TransactionsPage'

interface InvTx { id: number; transaction_id: string; from_account: string; to_account: string; timestamp: string; amount: string; currency: string; channel: string | null; status: string; source_record_id: string | null }
interface Inv {
  id: number; title: string; description: string; dataset_id: number | null; dataset_deleted: boolean; status: string; priority: string
  assigned_to: number | null; assigned_to_name: string | null; created_by: string; created_at: string; updated_at: string
  conclusion: string | null; conclusion_reasoning: string | null; disagrees_with_algorithm: boolean; concluded_by: string | null; concluded_at: string | null
  flagged_account_count: number; connected_account_count: number; transaction_count: number; date_range: [string | null, string | null]
  alerts: AlertSummary[]; accounts: { account_id: number; account: string; flagged: boolean }[]; transactions: InvTx[]
  evidence: { id: number; alert_id: number; rule_key: string; rule_version: number; indicator: string; transaction_id: number | null; account: string | null; reason: string; provenance: Record<string, unknown>; created_at: string }[]
  notes: { id: number; author: string; author_id: number; note_type: string; body: string; transaction_refs: number[]; created_at: string; edited_at: string | null }[]
  audit_log: { id: number; user: string; action: string; details: Record<string, unknown>; created_at: string }[]
}
const CONCLUSIONS = { inconclusive: 'Inconclusive / unknown', no_concern_identified: 'No concern identified', warrants_escalation: 'Warrants escalation for further review', insufficient_information: 'Insufficient information', other: 'Other' }

export function InvestigationsList() {
  const { data, error } = useQuery({ queryKey: ['investigations'], queryFn: () => api<{ id: number; title: string; status: string; priority: string; dataset_id: number | null; dataset_deleted: boolean; alert_count: number; assigned_to: string | null; conclusion: string | null; updated_at: string }[]>('/api/investigations') })
  return (
    <div>
      <PageHeader title="Investigations" icon={FolderSearch} />
      <ErrorNote error={error} />
      <Card>
        {!data?.length ? <Empty>No investigations yet. Create one from the Alert Center by selecting alerts.</Empty> : (
          <Table head={['ID', 'Title', 'Status', 'Priority', 'Alerts', 'Assigned', 'Conclusion', 'Updated']}>
            {data.map((i) => (
              <tr key={i.id} className="hover:bg-surface-2">
                <td className="px-3 py-2">#{i.id}</td><td className="px-3 py-2"><Link className="font-medium text-accent" to={`/investigations/${i.id}`}>{i.title}</Link>{i.dataset_deleted && <Badge tone="warn">dataset deleted</Badge>}</td>
                <td className="px-3 py-2">{i.status}</td><td className="px-3 py-2"><Badge tone={priorityTone(i.priority)}>{i.priority}</Badge></td><td className="px-3 py-2">{i.alert_count}</td>
                <td className="px-3 py-2">{i.assigned_to ?? '—'}</td><td className="px-3 py-2 text-xs">{i.conclusion ? CONCLUSIONS[i.conclusion as keyof typeof CONCLUSIONS] : '—'}</td><td className="px-3 py-2 text-xs">{fmtDate(i.updated_at)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </div>
  )
}

export function CopilotPanel({ ctx }: { ctx: { investigation_id?: number; alert_id?: number; dataset_id?: number | null; account?: string } }) {
  const [q, setQ] = useState('')
  const [log, setLog] = useState<{ q: string; a: string; mode: string }[]>([])
  const ask = useMutation({
    mutationFn: (question: string) => post<{ answer: string; mode: string }>('/api/copilot/query', { question, ...ctx }),
    onSuccess: (r, question) => setLog((l) => [...l, { q: question, a: r.answer, mode: r.mode }]),
  })
  const suggestions = ['Why was this flagged?', 'Which transactions triggered this alert?', 'Show all accounts connected to this investigation', 'Compare current activity with previous activity', 'Which alerts share evidence?', 'What information is missing?', 'Summarize the investigation for a reviewer', 'Show which findings are supported by original records']
  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-1.5"><MessageSquareText className="h-4 w-4 text-accent" />Investigation Copilot</CardTitle></CardHeader>
      <CardContent className="space-y-2">
        <p className="text-[11px] text-muted">Answers are assembled from stored records with citations. Facts and interpretations are separated. The copilot does not make decisions about accounts or people.</p>
        <div className="flex flex-wrap gap-1">{suggestions.map((s) => <button key={s} className="rounded-full border border-border px-2 py-0.5 text-[11px] hover:bg-surface-2" onClick={() => ask.mutate(s)}>{s}</button>)}</div>
        <div className="max-h-96 space-y-3 overflow-auto">
          {log.map((m, i) => (
            <div key={i} className="space-y-1 text-xs">
              <div className="font-medium">Q: {m.q}</div>
              <div className="whitespace-pre-wrap rounded bg-surface-2 p-2 font-mono text-[11px] leading-relaxed">{m.a}</div>
              <div className="text-[10px] text-muted">mode: {m.mode}</div>
            </div>
          ))}
        </div>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (q.trim()) { ask.mutate(q); setQ('') } }}>
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about this evidence…" />
          <Button type="submit" size="icon" disabled={ask.isPending} aria-label="Ask"><Send className="h-4 w-4" /></Button>
        </form>
        <ErrorNote error={ask.error} />
      </CardContent>
    </Card>
  )
}

export function InvestigationWorkspace() {
  const { id } = useParams()
  const qc = useQueryClient()
  const user = useAuth((s) => s.user)
  const token = useAuth((s) => s.token)
  const { data: inv, error } = useQuery({ queryKey: ['investigation', id], queryFn: () => api<Inv>(`/api/investigations/${id}`) })
  const graphQ = useQuery({ queryKey: ['inv-graph', id], queryFn: () => api<GraphData>(`/api/investigations/${id}/graph?include_devices=true`), enabled: !!inv?.dataset_id })
  const users = useQuery({ queryKey: ['users'], queryFn: () => api<{ id: number; username: string; role: string }[]>('/api/users') })
  const [tab, setTab] = useState<'timeline' | 'evidence' | 'notes' | 'audit'>('timeline')
  const [tx, setTx] = useState<number | null>(null)
  const [note, setNote] = useState({ body: '', note_type: 'note', refs: '' })
  const [editing, setEditing] = useState<{ id: number; body: string } | null>(null)
  const [concl, setConcl] = useState({ conclusion: 'inconclusive', conclusion_reasoning: '', disagrees_with_algorithm: false })
  const [range, setRange] = useState({ from: '', to: '' })
  const [search, setSearch] = useState('')
  const [filing, setFiling] = useState(false)
  const g = useRef<GraphHandle>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['investigation', id] })
  const patch = useMutation({ mutationFn: (body: object) => api(`/api/investigations/${id}`, { method: 'PATCH', body: JSON.stringify(body) }), onSuccess: refresh })
  const addNote = useMutation({
    mutationFn: () => post(`/api/investigations/${id}/notes`, { body: note.body, note_type: note.note_type, transaction_refs: note.refs.split(/[\s,]+/).filter(Boolean).map(Number) }),
    onSuccess: () => { setNote({ body: '', note_type: 'note', refs: '' }); refresh() },
  })
  const editNote = useMutation({ mutationFn: () => api(`/api/investigations/${id}/notes/${editing!.id}`, { method: 'PATCH', body: JSON.stringify({ body: editing!.body }) }), onSuccess: () => { setEditing(null); refresh() } })
  const report = useMutation({
    mutationFn: async (format: string) => {
      const r = await post<{ id: number; report_version: number }>('/api/reports/generate', { investigation_id: Number(id), format })
      const name = format === 'str' || format === 'sar' ? `investigation-${id}-${format}-draft-v${r.report_version}.json` : `investigation-${id}-v${r.report_version}.${format}`
      await download(`/api/reports/${r.id}`, name, token)
    },
  })
  const filteredGraph = useMemo<GraphData>(() => {
    const d = graphQ.data ?? { nodes: [], edges: [] }
    if (!range.from && !range.to) return d
    const lo = range.from ? new Date(range.from).getTime() : -Infinity
    const hi = range.to ? new Date(range.to).getTime() + 86400000 : Infinity
    return { nodes: d.nodes, edges: d.edges.filter((e) => e.kind !== 'TRANSFERRED_TO' || (new Date(e.last ?? 0).getTime() >= lo && new Date(e.first ?? 0).getTime() <= hi)) }
  }, [graphQ.data, range])
  if (error) return <ErrorNote error={error} />
  if (!inv) return <Empty>Loading…</Empty>
  const canManage = user?.role === 'admin' || user?.role === 'investigator'
  const assign = (users.data ?? []).filter((u) => u.role !== 'viewer')

  return (
    <div className="space-y-3">
      <PageHeader title={`Investigation #${inv.id}: ${inv.title}`} icon={FolderSearch}>
        <Link to={`/replay?investigation=${inv.id}`} className="inline-flex h-9 items-center gap-1 rounded-md border border-border px-3 text-sm"><PlayCircle className="h-4 w-4" />Replay</Link>
        {(['pdf', 'csv', 'json'] as const).map((f) => <Button key={f} variant="outline" onClick={() => report.mutate(f)} disabled={report.isPending}><FileDown className="h-4 w-4" />{f.toUpperCase()}</Button>)}
        <Button variant="outline" title="Pre-filled FIU-IND Suspicious Transaction Report draft for review before filing on FINnet" onClick={() => report.mutate('str')} disabled={report.isPending}><FileDown className="h-4 w-4" />STR draft (FIU-IND)</Button>
        <Button variant="outline" title="Pre-filled FinCEN Suspicious Activity Report draft for review before BSA E-Filing" onClick={() => report.mutate('sar')} disabled={report.isPending}><FileDown className="h-4 w-4" />SAR draft (FinCEN)</Button>
        {user?.role !== 'viewer' && <Button variant={filing ? 'default' : 'outline'} aria-expanded={filing} onClick={() => setFiling((x) => !x)}><FileDown className="h-4 w-4" />E-file</Button>}
      </PageHeader>
      {filing && <FilingPanel investigationId={inv.id} />}
      <ErrorNote error={report.error ?? patch.error} />
      {inv.dataset_deleted && <p className="rounded bg-warn/10 p-2 text-sm text-warn">The dataset behind this investigation was deleted under the retention policy. Notes and conclusions are preserved.</p>}
      <div className="grid gap-3 md:grid-cols-3 xl:grid-cols-6">
        {[['Status', canManage ? (
          <Select className="h-7 text-xs" value={inv.status} onChange={(e) => patch.mutate({ status: e.target.value })}>{['open', 'in_progress', 'pending_review', 'closed'].map((s) => <option key={s}>{s}</option>)}</Select>) : inv.status],
          ['Priority', canManage ? (<Select className="h-7 text-xs" value={inv.priority} onChange={(e) => patch.mutate({ priority: e.target.value })}>{['high', 'medium', 'low'].map((s) => <option key={s}>{s}</option>)}</Select>) : inv.priority],
          ['Assigned analyst', canManage ? (<Select className="h-7 text-xs" value={inv.assigned_to ?? ''} onChange={(e) => patch.mutate({ assigned_to: Number(e.target.value) })}>{assign.map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}</Select>) : inv.assigned_to_name],
          ['Accounts (flagged / connected)', `${inv.flagged_account_count} / ${inv.connected_account_count}`],
          ['Related transactions', inv.transaction_count],
          ['Date range', `${fmtDate(inv.date_range[0], false)} – ${fmtDate(inv.date_range[1], false)}`]].map(([k, v]) => (
          <Card key={String(k)}><CardContent className="p-3"><div className="text-[11px] text-muted">{k}</div><div className="mt-1 text-sm font-medium">{v}</div></CardContent></Card>
        ))}
      </div>
      <p className="text-xs text-muted">Created {fmtDate(inv.created_at)} by {inv.created_by}. {inv.description}</p>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="space-y-3">
          <Card>
            <CardContent className="space-y-2 p-3">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="text-muted">Graph date range</span>
                <Input type="date" className="h-8 w-36" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} />
                <Input type="date" className="h-8 w-36" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} />
                <Input className="h-8 w-40" placeholder="Find account" value={search} onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && g.current?.focus(search)} />
                <Button size="icon" variant="ghost" onClick={() => g.current?.fit()} aria-label="Fit"><Maximize2 className="h-4 w-4" /></Button>
                <Button size="icon" variant="ghost" onClick={() => g.current?.showAll()} aria-label="Reset">↺</Button>
                <Button size="icon" variant="ghost" onClick={() => downloadPng(g.current?.png(), `investigation-${inv.id}.png`)} aria-label="Export graph"><Camera className="h-4 w-4" /></Button>
                <Link className="ml-auto text-accent" to={`/network?account=${encodeURIComponent(inv.accounts[0]?.account ?? '')}`}>Explore further in Network Intelligence</Link>
              </div>
              {graphQ.data && <NetworkGraph data={filteredGraph} height={460} handleRef={g} onEdge={(e) => e.transaction_ids?.[0] && setTx(e.transaction_ids[e.transaction_ids.length - 1])} onNodeDouble={(n) => g.current?.hide(n.id)} />}
              <p className="text-[11px] text-muted">Orange = accounts flagged by rules. Click an edge to open its latest transaction; double-click a node to hide it.</p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="flex gap-1">
              {(['timeline', 'evidence', 'notes', 'audit'] as const).map((t) => <Button key={t} size="sm" variant={tab === t ? 'default' : 'ghost'} onClick={() => setTab(t)}>{t === 'timeline' ? `Transaction timeline (${inv.transactions.length})` : t === 'evidence' ? `Evidence (${inv.evidence.length})` : t === 'notes' ? `Analyst notes (${inv.notes.length})` : 'Audit log'}</Button>)}
            </CardHeader>
            <CardContent>
              {tab === 'timeline' && (
                <div className="max-h-[480px] overflow-auto">
                  <Table head={['Time', 'Transaction', 'From → To', 'Amount', 'Channel', 'Source record']}>
                    {inv.transactions.map((t) => (
                      <tr key={t.id} className="cursor-pointer hover:bg-surface-2" onClick={() => setTx(t.id)}>
                        <td className="px-3 py-1 text-xs whitespace-nowrap">{fmtDate(t.timestamp)}</td><td className="px-3 py-1 font-mono text-xs">{t.transaction_id} <span className="text-muted">#{t.id}</span></td>
                        <td className="px-3 py-1 font-mono text-xs">{t.from_account} → {t.to_account}</td><td className="px-3 py-1 text-right">{fmtMoney(t.amount, t.currency)}</td>
                        <td className="px-3 py-1">{t.channel ?? '—'}</td><td className="px-3 py-1 text-xs">{t.source_record_id}</td>
                      </tr>
                    ))}
                  </Table>
                </div>
              )}
              {tab === 'evidence' && (
                <div className="max-h-[480px] space-y-1 overflow-auto text-xs">
                  {inv.evidence.map((e) => (
                    <div key={e.id} className="rounded border border-border p-2">
                      <div><b className="font-mono">E{e.id}</b> · alert #{e.alert_id} · {e.indicator} ({e.rule_key} v{e.rule_version}) · {e.transaction_id ? <button className="text-accent" onClick={() => setTx(e.transaction_id)}>tx #{e.transaction_id}</button> : `account ${e.account}`} · detected {fmtDate(e.created_at)}</div>
                      <div className="text-muted">{e.reason}</div>
                      <div className="text-[10px] text-muted">provenance {JSON.stringify(e.provenance)}</div>
                    </div>
                  ))}
                </div>
              )}
              {tab === 'notes' && (
                <div className="space-y-2">
                  {inv.notes.map((n) => (
                    <div key={n.id} className="rounded border border-border p-2 text-sm">
                      <div className="text-[11px] text-muted">{n.author} · <Badge>{n.note_type}</Badge> · {fmtDate(n.created_at)}{n.edited_at && ` · edited ${fmtDate(n.edited_at)}`}
                        {n.transaction_refs.length > 0 && <> · refs {n.transaction_refs.map((r) => <button key={r} className="ml-1 text-accent" onClick={() => setTx(r)}>#{r}</button>)}</>}
                        {(n.author_id === user?.id || user?.role === 'admin') && <button className="ml-2 text-accent" onClick={() => setEditing({ id: n.id, body: n.body })}>edit</button>}</div>
                      {editing?.id === n.id ? (
                        <div className="mt-1 flex gap-2"><textarea className="min-h-16 flex-1 rounded border border-border bg-surface-2 p-2 text-sm" value={editing.body} onChange={(e) => setEditing({ ...editing, body: e.target.value })} /><Button size="sm" onClick={() => editNote.mutate()}>Save</Button></div>
                      ) : <p className="whitespace-pre-wrap">{n.body}</p>}
                    </div>
                  ))}
                  <div className="space-y-2 border-t border-border pt-2">
                    <textarea className="min-h-20 w-full rounded-md border border-border bg-surface-2 p-2 text-sm" placeholder="Add a note or observation" value={note.body} onChange={(e) => setNote({ ...note, body: e.target.value })} />
                    <div className="flex flex-wrap gap-2">
                      <Select value={note.note_type} onChange={(e) => setNote({ ...note, note_type: e.target.value })}><option value="note">Note</option><option value="observation">Observation</option></Select>
                      <Input className="w-64" placeholder="Transaction refs (#ids, comma separated)" value={note.refs} onChange={(e) => setNote({ ...note, refs: e.target.value.replace(/#/g, '') })} />
                      <Button onClick={() => addNote.mutate()} disabled={!note.body.trim()}>Add</Button>
                    </div>
                    <ErrorNote error={addNote.error ?? editNote.error} />
                  </div>
                </div>
              )}
              {tab === 'audit' && (
                <div className="max-h-[480px] space-y-1 overflow-auto text-xs">
                  {inv.audit_log.map((e) => <div key={e.id} className="flex gap-2"><span className="whitespace-nowrap text-muted">{fmtDate(e.created_at)}</span><span>{e.user ?? 'system'}</span><Badge>{e.action}</Badge><span className="truncate text-muted">{JSON.stringify(e.details)}</span></div>)}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
        <div className="space-y-3">
          {tx && <TxDetailCard id={tx} onClose={() => setTx(null)} />}
          <Card>
            <CardHeader><CardTitle>Related alerts ({inv.alerts.length})</CardTitle></CardHeader>
            <CardContent className="space-y-1 text-xs">
              {inv.alerts.map((a) => <div key={a.id} className="flex items-center justify-between gap-2"><span>#{a.id} {a.title}</span><span className="flex gap-1"><Badge tone={priorityTone(a.priority)}>{a.priority}</Badge><Badge>{STATUS_LABEL[a.status]}</Badge></span></div>)}
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Conclusion (human review)</CardTitle></CardHeader>
            <CardContent className="space-y-2 text-sm">
              {inv.conclusion && (
                <div className="rounded bg-surface-2 p-2 text-xs">
                  <b>{CONCLUSIONS[inv.conclusion as keyof typeof CONCLUSIONS]}</b>{inv.disagrees_with_algorithm && <Badge tone="warn">reviewer disagrees with automated result</Badge>}
                  <p className="mt-1 whitespace-pre-wrap">{inv.conclusion_reasoning}</p><p className="text-muted">— {inv.concluded_by}, {fmtDate(inv.concluded_at)}</p>
                </div>
              )}
              {user?.role !== 'viewer' && (
                <>
                  <Select className="w-full" value={concl.conclusion} onChange={(e) => setConcl({ ...concl, conclusion: e.target.value })}>{Object.entries(CONCLUSIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
                  <textarea className="min-h-24 w-full rounded-md border border-border bg-surface-2 p-2 text-sm" placeholder="Supporting reasoning (required)" value={concl.conclusion_reasoning} onChange={(e) => setConcl({ ...concl, conclusion_reasoning: e.target.value })} />
                  <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={concl.disagrees_with_algorithm} onChange={(e) => setConcl({ ...concl, disagrees_with_algorithm: e.target.checked })} />I disagree with the automated result (explain above)</label>
                  <Button onClick={() => patch.mutate(concl)} disabled={concl.conclusion_reasoning.trim().length < 10}>Record conclusion</Button>
                </>
              )}
            </CardContent>
          </Card>
          <CopilotPanel ctx={{ investigation_id: inv.id, dataset_id: inv.dataset_id }} />
        </div>
      </div>
    </div>
  )
}
