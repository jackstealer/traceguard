import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FlaskConical } from 'lucide-react'
import { useState } from 'react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge, Empty, ErrorNote, PageHeader, Select, Table, download } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { useChartTheme } from '@/charts/theme'
import { api, post } from '@/lib/api'
import { fmtDate, fmtNum } from '@/lib/format'
import { useAuth } from '@/stores/auth'
import { usePrefs } from '@/stores/prefs'

interface Metrics {
  tp: number; fp: number; fn: number; tn: number; precision: number; recall: number; f1: number; pr_auc: number | null
  at_k: Record<string, { precision: number; recall: number }>; pr_curve: { precision: number; recall: number }[]; flagged: number; positives: number; accounts: number
  coverage?: { patterns_total: number; patterns_detected: number; coverage: number | null; by_type: Record<string, { total: number; detected: number }>; missed_patterns: { pattern_id: string; pattern_type: string; accounts: number }[] }
}
interface Evaluation {
  evaluated_at: string; experiment_id: number; detection_run_id: number; unit: string
  methods: { combined_alerts: Metrics; rules_core_only: Metrics; isolation_forest_only: Metrics
    supervised_experiment: { status: string; reason?: string; metrics?: Metrics; feature_importance?: { feature: string; importance: number }[]; split?: string; train_patterns?: number; test_patterns?: number } }
  detection_runtime_seconds: number; evaluation_runtime_seconds: number; warnings: string[]; disclaimer: string
}
interface Experiment { id: number; name: string; dataset_id: number | null; seed: number; config: Record<string, unknown>; generator_version: string; data_fingerprint: string; evaluations: Evaluation[]; created_at: string }
interface Presets { presets: Record<string, Record<string, unknown>>; pattern_types: string[]; defaults: Record<string, unknown> & { patterns: Record<string, number> } }

function MetricsView({ ev }: { ev: Evaluation }) {
  const ct = useChartTheme()
  const m = ev.methods.combined_alerts
  const sup = ev.methods.supervised_experiment
  const methods: [string, Metrics | undefined][] = [['Combined alerts (rules + context)', m], ['Rule indicators only', ev.methods.rules_core_only], ['Isolation Forest only', ev.methods.isolation_forest_only], ['Supervised experiment (held-out)', sup.metrics]]
  const f = (x: number | null | undefined) => (x === null || x === undefined ? '—' : x.toFixed(3))
  return (
    <div className="space-y-3">
      <p className="rounded bg-warn/10 p-2 text-xs text-warn">{ev.disclaimer}</p>
      {ev.warnings.map((w) => <p key={w} className="rounded bg-danger/10 p-2 text-xs text-danger">{w}</p>)}
      <div className="grid gap-3 md:grid-cols-[260px_1fr]">
        <div className="space-y-2 text-sm">
          <div className="text-xs text-muted">Confusion matrix (accounts, combined alerts)</div>
          <div className="overflow-x-auto">
          <table className="w-full text-center text-sm">
            <tbody>
              <tr><td /><td className="text-xs text-muted">Pattern</td><td className="text-xs text-muted">No pattern</td></tr>
              <tr><td className="text-xs text-muted">Flagged</td><td className="rounded bg-ok/15 p-2 font-semibold">TP {m.tp}</td><td className="rounded bg-danger/15 p-2">FP {m.fp}</td></tr>
              <tr><td className="text-xs text-muted">Not flagged</td><td className="rounded bg-warn/15 p-2">FN {m.fn}</td><td className="p-2 text-muted">TN {m.tn}</td></tr>
            </tbody>
          </table></div>
          <div className="grid grid-cols-2 gap-1 text-xs">
            {[['Precision', m.precision], ['Recall', m.recall], ['F1', m.f1], ['PR-AUC', m.pr_auc]].map(([k, v]) => <div key={String(k)} className="rounded bg-surface-2 p-2"><div className="text-muted">{k}</div><div className="text-base font-semibold">{f(v as number)}</div></div>)}
          </div>
          <div className="text-xs text-muted">Coverage: {m.coverage?.patterns_detected}/{m.coverage?.patterns_total} injected patterns · runtime detection {ev.detection_runtime_seconds}s, evaluation {ev.evaluation_runtime_seconds}s</div>
        </div>
        <div className="h-64">
          <ResponsiveContainer>
            <LineChart><CartesianGrid stroke={ct.grid} /><XAxis type="number" dataKey="recall" domain={[0, 1]} tick={ct.tick} label={{ value: 'recall', position: 'insideBottom', fill: ct.tick.fill, fontSize: 11 }} /><YAxis type="number" domain={[0, 1]} tick={ct.tick} />
              <Tooltip contentStyle={ct.tooltip} /><Legend />
              {methods.map(([name, mm], i) => mm?.pr_curve?.length ? <Line key={name} data={[...mm.pr_curve].sort((a, b) => a.recall - b.recall)} dataKey="precision" name={name} stroke={ct.series[i]} dot={false} /> : null)}
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
      <Table head={['Method', 'Flagged', 'Precision', 'Recall', 'F1', 'PR-AUC', 'P@10', 'R@10', 'P@50', 'R@50']}>
        {methods.map(([name, mm]) => (
          <tr key={name}><td className="px-3 py-1">{name}</td>{mm ? <>
            <td className="px-3 py-1">{mm.flagged}</td><td className="px-3 py-1">{f(mm.precision)}</td><td className="px-3 py-1">{f(mm.recall)}</td><td className="px-3 py-1">{f(mm.f1)}</td><td className="px-3 py-1">{f(mm.pr_auc)}</td>
            <td className="px-3 py-1">{f(mm.at_k['10']?.precision)}</td><td className="px-3 py-1">{f(mm.at_k['10']?.recall)}</td><td className="px-3 py-1">{f(mm.at_k['50']?.precision)}</td><td className="px-3 py-1">{f(mm.at_k['50']?.recall)}</td></> : <td colSpan={9} className="px-3 py-1 text-muted">{sup.reason}</td>}</tr>
        ))}
      </Table>
      <div className="grid gap-3 md:grid-cols-2 text-xs">
        <div>
          <div className="mb-1 font-medium">Detection coverage by pattern type</div>
          {Object.entries(m.coverage?.by_type ?? {}).map(([k, v]) => <div key={k} className="flex justify-between"><span>{k}</span><span>{v.detected}/{v.total}</span></div>)}
          <div className="mt-2 mb-1 font-medium">Missed synthetic patterns</div>
          {m.coverage?.missed_patterns.length ? m.coverage.missed_patterns.map((p) => <div key={p.pattern_id}>{p.pattern_id} ({p.pattern_type}, {p.accounts} accounts)</div>) : <p className="text-muted">None</p>}
        </div>
        {sup.feature_importance && (
          <div>
            <div className="mb-1 font-medium">Supervised experiment feature importance</div>
            <p className="mb-1 text-muted">{sup.split}; {sup.train_patterns} train / {sup.test_patterns} test patterns.</p>
            {sup.feature_importance.map((x) => <div key={x.feature} className="flex items-center gap-2"><span className="w-44">{x.feature}</span><div className="h-1.5 flex-1 rounded bg-surface-2"><div className="h-1.5 rounded bg-accent" style={{ width: `${x.importance * 100}%` }} /></div><span className="w-10 text-right">{x.importance.toFixed(2)}</span></div>)}
          </div>
        )}
      </div>
      <p className="text-[11px] text-muted">Accuracy is deliberately not reported: with heavily imbalanced classes it is dominated by true negatives.</p>
    </div>
  )
}

export function ScenarioLabPage() {
  const qc = useQueryClient()
  const token = useAuth((s) => s.token)
  const setDataset = usePrefs((s) => s.setDataset)
  const presets = useQuery({ queryKey: ['presets'], queryFn: () => api<Presets>('/api/simulator/presets') })
  const exps = useQuery({ queryKey: ['experiments'], queryFn: () => api<Experiment[]>('/api/simulator/experiments') })
  const [cfg, setCfg] = useState({ preset: 'small', seed: 42, name: '', n_accounts: '', n_customers: '', n_normal_transactions: '', start_date: '', days: '', amount_scale: '', benign_shared_devices: '' })
  const [patterns, setPatterns] = useState<Record<string, string>>({})
  const [selected, setSelected] = useState<{ exp: number; ev: number } | null>(null)
  const gen = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { preset: cfg.preset || null, seed: Number(cfg.seed), name: cfg.name || null }
      for (const k of ['n_accounts', 'n_customers', 'n_normal_transactions', 'days', 'benign_shared_devices'] as const) if (cfg[k]) body[k] = Number(cfg[k])
      if (cfg.amount_scale) body.amount_scale = Number(cfg.amount_scale)
      if (cfg.start_date) body.start_date = cfg.start_date
      const pt = Object.fromEntries(Object.entries(patterns).filter(([, v]) => v !== '').map(([k, v]) => [k, Number(v)]))
      if (Object.keys(pt).length) body.patterns = { ...(presets.data?.presets[cfg.preset]?.patterns as object ?? presets.data?.defaults.patterns), ...pt }
      return post<{ dataset_id: number }>('/api/simulator/generate', body)
    },
    onSuccess: (r) => { setDataset(r.dataset_id); qc.invalidateQueries() },
  })
  const evaluate = useMutation({
    mutationFn: (exp: number) => post<Evaluation>('/api/simulator/evaluate', { experiment_id: exp }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['experiments'] }),
  })
  const set = (k: keyof typeof cfg) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setCfg({ ...cfg, [k]: e.target.value })
  const shownExp = exps.data?.find((e) => e.id === selected?.exp)
  const shownEv = shownExp?.evaluations[selected!.ev]
  return (
    <div className="space-y-3">
      <PageHeader title="Scenario Lab" icon={FlaskConical} />
      <Card>
        <CardHeader><CardTitle>Generate a synthetic dataset</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
            <label className="space-y-1 text-xs"><span className="text-muted">Preset</span><Select className="block w-full" value={cfg.preset} onChange={set('preset')}><option value="">Custom</option>{Object.keys(presets.data?.presets ?? {}).map((p) => <option key={p}>{p}</option>)}</Select></label>
            <label className="space-y-1 text-xs"><span className="text-muted">Random seed</span><Input type="number" value={cfg.seed} onChange={set('seed')} /></label>
            <label className="space-y-1 text-xs"><span className="text-muted">Name (optional)</span><Input value={cfg.name} onChange={set('name')} /></label>
            {([['n_accounts', 'Accounts'], ['n_customers', 'Customers'], ['n_normal_transactions', 'Normal transactions'], ['start_date', 'Start date (YYYY-MM-DD)'], ['days', 'Days covered'], ['amount_scale', 'Amount scale'], ['benign_shared_devices', 'Benign shared-device households']] as const).map(([k, l]) => (
              <label key={k} className="space-y-1 text-xs"><span className="text-muted">{l}</span><Input placeholder={String((presets.data?.presets[cfg.preset] as Record<string, unknown> | undefined)?.[k] ?? presets.data?.defaults[k] ?? '')} value={cfg[k]} onChange={set(k)} /></label>
            ))}
          </div>
          <div>
            <div className="mb-1 text-xs text-muted">Injected unusual patterns (count of each)</div>
            <div className="grid grid-cols-3 gap-2 md:grid-cols-6">
              {presets.data?.pattern_types.map((p) => (
                <label key={p} className="space-y-1 text-xs"><span>{p}</span>
                  <Input type="number" min={0} placeholder={String((presets.data?.presets[cfg.preset]?.patterns as Record<string, number> | undefined)?.[p] ?? presets.data?.defaults.patterns[p])} value={patterns[p] ?? ''} onChange={(e) => setPatterns({ ...patterns, [p]: e.target.value })} /></label>
              ))}
            </div>
          </div>
          <div className="flex items-center gap-3">
            <Button onClick={() => gen.mutate()} disabled={gen.isPending}>{gen.isPending ? 'Generating…' : 'Generate dataset'}</Button>
            {gen.data && <span className="text-xs text-ok">Dataset #{gen.data.dataset_id} created and selected.</span>}
            <ErrorNote error={gen.error} />
          </div>
          <p className="text-[11px] text-muted">Ground-truth labels go to a separate evaluation-only table. Detection never reads them. Same seed + settings ⇒ identical data (see fingerprint).</p>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Experiments</CardTitle></CardHeader>
        <CardContent>
          {!exps.data?.length ? <Empty>No experiments yet.</Empty> : (
            <Table head={['#', 'Name', 'Dataset', 'Seed', 'Fingerprint', 'Created', 'Evaluations', '']}>
              {exps.data.map((e) => (
                <tr key={e.id}>
                  <td className="px-3 py-1.5">{e.id}</td><td className="px-3 py-1.5">{e.name}</td><td className="px-3 py-1.5">{e.dataset_id ? `#${e.dataset_id}` : <Badge tone="warn">deleted</Badge>}</td>
                  <td className="px-3 py-1.5">{e.seed}</td><td className="px-3 py-1.5 font-mono text-[11px]">{e.data_fingerprint.slice(0, 12)}…</td><td className="px-3 py-1.5 text-xs">{fmtDate(e.created_at)}</td>
                  <td className="px-3 py-1.5 text-xs">{e.evaluations.map((ev, i) => <button key={i} className="mr-1 text-accent" onClick={() => setSelected({ exp: e.id, ev: i })}>run {ev.detection_run_id} (F1 {ev.methods.combined_alerts.f1.toFixed(2)})</button>)}</td>
                  <td className="px-3 py-1.5 whitespace-nowrap">
                    <Button size="sm" disabled={!e.dataset_id || evaluate.isPending} onClick={() => evaluate.mutate(e.id, { onSuccess: () => setSelected({ exp: e.id, ev: e.evaluations.length }) })}>Run detection + evaluate</Button>{' '}
                    <Button size="sm" variant="outline" onClick={() => download(`/api/simulator/experiments/${e.id}/export`, `experiment-${e.id}.zip`, token)} aria-label="Export"><Download className="h-3.5 w-3.5" /></Button>
                  </td>
                </tr>
              ))}
            </Table>
          )}
          <ErrorNote error={evaluate.error} />
          {evaluate.isPending && <p className="text-xs text-muted">Running detection and evaluation…</p>}
          <p className="mt-2 text-[11px] text-muted">{fmtNum(exps.data?.length)} experiments. Re-running an evaluation with the same run gives identical metrics.</p>
        </CardContent>
      </Card>
      {shownEv && <Card><CardHeader><CardTitle>Evaluation — experiment #{shownExp!.id}, detection run #{shownEv.detection_run_id} ({fmtDate(shownEv.evaluated_at)})</CardTitle></CardHeader><CardContent><MetricsView ev={shownEv} /></CardContent></Card>}
    </div>
  )
}
