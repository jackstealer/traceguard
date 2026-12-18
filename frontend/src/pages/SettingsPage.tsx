import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Settings } from 'lucide-react'
import { useState } from 'react'
import { Badge, Empty, ErrorNote, PageHeader, Select, Table } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api, post } from '@/lib/api'
import { fmtDate } from '@/lib/format'
import { useAuth } from '@/stores/auth'
import { usePrefs } from '@/stores/prefs'
import { AccountPanel, ApiKeysPanel, AuditExport, DatasetAutomation, TeamsPanel, UserAdmin, WatchlistPanel } from './AdminPanels'

interface Rule { rule_key: string; version: number; name: string; description: string; category: string; rule_type: string; parameters: Record<string, unknown>; severity: Record<string, number>; required_fields: string[]; explanation_template: string; alternative_explanations: string[]; context_only: boolean; enabled: boolean; change_note: string; created_at: string }
interface Run { id: number; dataset_id: number; dataset_version: number; status: string; scope: { type: string }; scoring_version: number; stats: { alerts?: number }; started_at: string; error: string | null }

function RuleEditor({ rule, admin }: { rule: Rule; admin: boolean }) {
  const qc = useQueryClient()
  const [params, setParams] = useState(JSON.stringify(rule.parameters, null, 1))
  const [note, setNote] = useState('')
  const [open, setOpen] = useState(false)
  const history = useQuery({ queryKey: ['rule-history', rule.rule_key], queryFn: () => api<Rule[]>(`/api/rules/${rule.rule_key}/history`), enabled: open })
  const save = useMutation({
    mutationFn: (body: object) => api(`/api/rules/${rule.rule_key}`, { method: 'PUT', body: JSON.stringify(body) }),
    onSuccess: () => { setNote(''); qc.invalidateQueries({ queryKey: ['rules'] }); qc.invalidateQueries({ queryKey: ['rule-history', rule.rule_key] }) },
  })
  let parsed: Record<string, unknown> | null = null
  try { parsed = JSON.parse(params) } catch { parsed = null }
  return (
    <div className="rounded border border-border p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div><b>{rule.name}</b> <span className="text-xs text-muted">{rule.rule_key} v{rule.version} · {rule.category}</span> {rule.context_only && <Badge>context only</Badge>} {!rule.enabled && <Badge tone="warn">disabled</Badge>}</div>
        <Button size="sm" variant="ghost" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Inspect / edit'}</Button>
      </div>
      <p className="text-xs text-muted">{rule.description}</p>
      {open && (
        <div className="mt-2 space-y-2 text-xs">
          <div>Explanation template: <span className="font-mono">{rule.explanation_template}</span></div>
          <div>Required fields: {rule.required_fields.join(', ')} · Severity: {JSON.stringify(rule.severity)}</div>
          <div>Alternative explanations: {rule.alternative_explanations.join('; ')}</div>
          <textarea className="h-32 w-full rounded border border-border bg-surface-2 p-2 font-mono text-xs" value={params} onChange={(e) => setParams(e.target.value)} disabled={!admin} />
          {admin && (
            <div className="flex flex-wrap gap-2">
              <Input className="flex-1" placeholder="Change note (required)" value={note} onChange={(e) => setNote(e.target.value)} />
              <Button size="sm" disabled={!parsed || note.length < 3} onClick={() => save.mutate({ parameters: parsed, change_note: note })}>Save as v{rule.version + 1}</Button>
              <Button size="sm" variant="outline" disabled={note.length < 3} onClick={() => save.mutate({ enabled: !rule.enabled, change_note: note })}>{rule.enabled ? 'Disable' : 'Enable'}</Button>
            </div>
          )}
          {!parsed && <p className="text-danger">Parameters are not valid JSON.</p>}
          <ErrorNote error={save.error} />
          <div className="text-muted">Version history: {history.data?.map((h) => `v${h.version} (${fmtDate(h.created_at)}: ${h.change_note})`).join(' · ')}</div>
          <p className="text-muted">Edits never change past runs: each run stores the exact rule versions and parameters it used.</p>
        </div>
      )}
    </div>
  )
}

export function SettingsPage() {
  const qc = useQueryClient()
  const user = useAuth((s) => s.user)
  const admin = user?.role === 'admin'
  const { displayTz, setDisplayTz, datasetId } = usePrefs()
  const rules = useQuery({ queryKey: ['rules'], queryFn: () => api<Rule[]>('/api/rules') })
  const scoring = useQuery({ queryKey: ['scoring'], queryFn: () => api<{ version: number; weights: Record<string, unknown> }>('/api/scoring') })
  const runs = useQuery({ queryKey: ['runs', datasetId], queryFn: () => api<Run[]>(`/api/detection/runs${datasetId ? `?dataset_id=${datasetId}` : ''}`) })
  const models = useQuery({ queryKey: ['models'], queryFn: () => api<{ id: number; name: string; version: string; model_type: string; metrics: Record<string, unknown>; limitations: string; trained_at: string }[]>('/api/models') })
  const [weights, setWeights] = useState('')
  const [cmp, setCmp] = useState({ a: '', b: '' })
  const saveScoring = useMutation({ mutationFn: () => api('/api/scoring', { method: 'PUT', body: JSON.stringify({ weights: JSON.parse(weights) }) }), onSuccess: () => qc.invalidateQueries({ queryKey: ['scoring'] }) })
  const compare = useQuery({ queryKey: ['compare', cmp], queryFn: () => api<{ rule_changes: { rule_key: string; run_a: number; run_b: number }[]; only_in_a: { alert_id: number; title: string }[]; only_in_b: { alert_id: number; title: string }[]; in_both: { account_id: number; priority_change: number }[] }>(`/api/detection/runs/compare?a=${cmp.a}&b=${cmp.b}`), enabled: !!cmp.a && !!cmp.b })
  const purge = useMutation({ mutationFn: () => post<{ purged: number[] }>('/api/datasets/purge-expired', {}), onSuccess: () => qc.invalidateQueries() })

  return (
    <div className="space-y-3">
      <PageHeader title="Settings" icon={Settings} />
      <AccountPanel />
      <Card><CardHeader><CardTitle>Display</CardTitle></CardHeader><CardContent className="flex items-center gap-2 text-sm">
        Display timezone <Select value={displayTz} onChange={(e) => setDisplayTz(e.target.value)}>{['Asia/Kolkata', 'UTC', 'Europe/London', 'America/New_York', 'Asia/Singapore'].map((z) => <option key={z}>{z}</option>)}</Select>
        <span className="text-xs text-muted">Timestamps are stored in UTC; this changes display only.</span>
      </CardContent></Card>
      <Card><CardHeader><CardTitle>Detection rules ({rules.data?.length ?? 0})</CardTitle></CardHeader><CardContent className="space-y-2">
        {!admin && <p className="text-xs text-muted">Only administrators can edit rules.</p>}
        {rules.data?.map((r) => <RuleEditor key={`${r.rule_key}-${r.version}`} rule={r} admin={admin} />)}
      </CardContent></Card>
      <div className="grid gap-3 xl:grid-cols-2">
        <Card><CardHeader><CardTitle>Scoring weights (v{scoring.data?.version})</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
          <pre className="overflow-auto rounded bg-surface-2 p-2">{JSON.stringify(scoring.data?.weights, null, 1)}</pre>
          {admin && <>
            <textarea className="h-28 w-full rounded border border-border bg-surface-2 p-2 font-mono" placeholder='{"severity": 0.5, "evidence": 0.3, "completeness": 0.2}' value={weights} onChange={(e) => setWeights(e.target.value)} />
            <Button size="sm" onClick={() => saveScoring.mutate()} disabled={!weights}>Save new scoring version</Button><ErrorNote error={saveScoring.error} />
          </>}
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Detection runs</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
          <div className="max-h-56 overflow-auto"><Table head={['Run', 'Dataset', 'Scope', 'Status', 'Alerts', 'Scoring', 'Started']}>
            {runs.data?.map((r) => <tr key={r.id}><td className="px-2 py-1">#{r.id}</td><td className="px-2 py-1">#{r.dataset_id} v{r.dataset_version}</td><td className="px-2 py-1">{r.scope.type}</td><td className="px-2 py-1">{r.status}{r.error && ` (${r.error.slice(0, 40)})`}</td><td className="px-2 py-1">{r.stats.alerts ?? '—'}</td><td className="px-2 py-1">v{r.scoring_version}</td><td className="px-2 py-1">{fmtDate(r.started_at)}</td></tr>)}
          </Table></div>
          <div className="flex gap-2">Compare run <Input className="h-8 w-20" value={cmp.a} onChange={(e) => setCmp({ ...cmp, a: e.target.value })} /> with <Input className="h-8 w-20" value={cmp.b} onChange={(e) => setCmp({ ...cmp, b: e.target.value })} /></div>
          <ErrorNote error={compare.error} />
          {compare.data && <div className="space-y-1">
            <div>Rule changes: {compare.data.rule_changes.map((c) => `${c.rule_key} v${c.run_a}→v${c.run_b}`).join(', ') || 'none'}</div>
            <div>Only in A: {compare.data.only_in_a.map((x) => `#${x.alert_id}`).join(', ') || 'none'}</div>
            <div>Only in B: {compare.data.only_in_b.map((x) => `#${x.alert_id}`).join(', ') || 'none'}</div>
            <div>In both: {compare.data.in_both.length} (priority changed for {compare.data.in_both.filter((x) => x.priority_change !== 0).length})</div>
          </div>}
        </CardContent></Card>
        <UserAdmin admin={admin} />
        <WatchlistPanel canEdit={admin || user?.role === 'investigator'} admin={admin} />
        <DatasetAutomation datasetId={datasetId} canEdit={admin || user?.role === 'investigator'} />
        {admin && <TeamsPanel />}
        {admin && <ApiKeysPanel datasetId={datasetId} />}
        {admin && <AuditExport />}
        <Card><CardHeader><CardTitle>Model versions</CardTitle></CardHeader><CardContent className="max-h-72 space-y-1 overflow-auto text-xs">
          {!models.data?.length ? <Empty>No models trained yet (Isolation Forest is recorded on each detection run).</Empty> : models.data.map((m) => (
            <div key={m.id} className="rounded border border-border p-2"><b>{m.name}</b> {m.version} · {m.model_type} · {fmtDate(m.trained_at)}<div className="text-muted">{m.limitations}</div></div>
          ))}
        </CardContent></Card>
        {admin && <Card><CardHeader><CardTitle>Retention</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
          <p className="text-muted">Datasets with a retention period are deleted with their transactions, alerts and runs once expired. Investigations, notes and conclusions are kept and marked “dataset deleted”.</p>
          <Button size="sm" variant="outline" onClick={() => purge.mutate()}>Purge expired datasets now</Button>
          {purge.data && <span className="ml-2">Purged: {purge.data.purged.join(', ') || 'none'}</span>}
        </CardContent></Card>}
      </div>
    </div>
  )
}
