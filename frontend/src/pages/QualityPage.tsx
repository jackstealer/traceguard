import { useQuery } from '@tanstack/react-query'
import { Gauge } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge, Empty, ErrorNote, PageHeader, Stat, Table } from '@/components/common'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useChartTheme } from '@/charts/theme'
import { api } from '@/lib/api'
import { fmtDate } from '@/lib/format'
import { usePrefs } from '@/stores/prefs'

interface RuleStat { alerts: number; feedback: number; false_positive: number; low_completeness: number; fp_rate: number | null; share_of_latest_alerts: number; noisy: boolean }
interface QM {
  alerts_total: number; unresolved: number; alerts_per_dataset: { dataset_id: number; name: string; alerts: number; open: number; runs: number }[]
  alerts_per_rule: Record<string, RuleStat>; repeated_alerts: number; repeated_note: string; feedback_total: number; false_positive_feedback: number
  false_positive_rate: number | null; average_hours_to_first_review: number | null; average_hours_to_close: number | null; incomplete_evidence_alerts: number
  noisy_rules: string[]; input_quality: { job_id: number; dataset_id: number; file: string; imported_at: string | null; rejected_rate: number }[]
  model_performance: { experiment_id: number; evaluated_at: string; run_id: number; precision: number; recall: number; pr_auc: number | null }[]
  drift: { status: string; split_at?: string; features?: { feature: string; psi: number; level: string }[]; warning?: string | null; note?: string } | null
}

export function QualityPage() {
  const ct = useChartTheme()
  const datasetId = usePrefs((s) => s.datasetId)
  const { data: q, error } = useQuery({ queryKey: ['qm', datasetId], queryFn: () => api<QM>(`/api/analytics/quality-monitor${datasetId ? `?dataset_id=${datasetId}` : ''}`) })
  const rules = Object.entries(q?.alerts_per_rule ?? {}).map(([rule, s]) => ({ rule, ...s }))
  return (
    <div className="space-y-3">
      <PageHeader title="Detection Quality" icon={Gauge} />
      <ErrorNote error={error} />
      {!q ? <Empty>Loading…</Empty> : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
            <Stat label="Alerts (all runs)" value={q.alerts_total} />
            <Stat label="Unresolved" value={q.unresolved} />
            <Stat label="Repeated alerts" value={q.repeated_alerts} hint={q.repeated_note} />
            <Stat label="False-positive feedback rate" value={q.false_positive_rate === null ? '—' : `${(q.false_positive_rate * 100).toFixed(0)}%`} hint={`${q.false_positive_feedback} of ${q.feedback_total} feedback items`} />
            <Stat label="Avg. hours to first review" value={q.average_hours_to_first_review ?? '—'} />
            <Stat label="Avg. hours to close" value={q.average_hours_to_close ?? '—'} />
            <Stat label="Incomplete-evidence alerts" value={q.incomplete_evidence_alerts} hint="completeness < 60" />
          </div>
          <div className="grid gap-3 xl:grid-cols-2">
            <Card><CardHeader><CardTitle>Alerts per rule</CardTitle></CardHeader><CardContent className="space-y-2">
              <div className="h-60"><ResponsiveContainer><BarChart data={rules}><CartesianGrid stroke={ct.grid} vertical={false} /><XAxis dataKey="rule" tick={ct.tick} interval={0} angle={-25} textAnchor="end" height={60} /><YAxis tick={ct.tick} allowDecimals={false} /><Tooltip contentStyle={ct.tooltip} /><Legend />
                <Bar dataKey="alerts" fill={ct.series[0]} /><Bar dataKey="false_positive" fill={ct.series[4]} name="false-positive feedback" /></BarChart></ResponsiveContainer></div>
              <Table head={['Rule', 'Alerts', 'Share (latest)', 'Feedback', 'FP rate', 'Low completeness', '']}>
                {rules.map((r) => <tr key={r.rule}><td className="px-3 py-1">{r.rule}</td><td className="px-3 py-1">{r.alerts}</td><td className="px-3 py-1">{(r.share_of_latest_alerts * 100).toFixed(0)}%</td><td className="px-3 py-1">{r.feedback}</td>
                  <td className="px-3 py-1">{r.fp_rate === null ? '—' : `${(r.fp_rate * 100).toFixed(0)}%`}</td><td className="px-3 py-1">{r.low_completeness}</td><td className="px-3 py-1">{r.noisy && <Badge tone="warn">generates many alerts / FP feedback</Badge>}</td></tr>)}
              </Table>
            </CardContent></Card>
            <div className="space-y-3">
              <Card><CardHeader><CardTitle>Input-data change (drift)</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
                {!q.drift ? <p className="text-muted">Select a dataset to compute drift.</p> : q.drift.status !== 'ok' ? <p className="text-muted">Not enough data.</p> : (
                  <>
                    <p className="text-muted">First half vs second half of the dataset (split at {fmtDate(q.drift.split_at)}). PSI &lt; 0.1 stable, 0.1–0.25 moderate, &gt; 0.25 significant.</p>
                    {q.drift.features?.map((f) => <div key={f.feature} className="flex justify-between"><span>{f.feature}</span><span>PSI {f.psi} <Badge tone={f.level === 'stable' ? 'ok' : 'warn'}>{f.level}</Badge></span></div>)}
                    {q.drift.warning && <p className="text-warn">{q.drift.warning}</p>}
                    <p className="rounded bg-surface-2 p-2">{q.drift.note}</p>
                  </>
                )}
              </CardContent></Card>
              <Card><CardHeader><CardTitle>Model performance over evaluations (synthetic)</CardTitle></CardHeader><CardContent className="h-52">
                {q.model_performance.length ? <ResponsiveContainer><LineChart data={q.model_performance}><CartesianGrid stroke={ct.grid} /><XAxis dataKey="run_id" tick={ct.tick} /><YAxis domain={[0, 1]} tick={ct.tick} /><Tooltip contentStyle={ct.tooltip} /><Legend />
                  <Line dataKey="precision" stroke={ct.series[0]} /><Line dataKey="recall" stroke={ct.series[1]} /><Line dataKey="pr_auc" stroke={ct.series[2]} /></LineChart></ResponsiveContainer> : <Empty>No Scenario Lab evaluations yet.</Empty>}
              </CardContent></Card>
            </div>
            <Card><CardHeader><CardTitle>Alerts per dataset</CardTitle></CardHeader><CardContent>
              <Table head={['Dataset', 'Alerts', 'Open', 'Runs']}>{q.alerts_per_dataset.map((d) => <tr key={d.dataset_id}><td className="px-3 py-1">#{d.dataset_id} {d.name}</td><td className="px-3 py-1">{d.alerts}</td><td className="px-3 py-1">{d.open}</td><td className="px-3 py-1">{d.runs}</td></tr>)}</Table>
            </CardContent></Card>
            <Card><CardHeader><CardTitle>Input data quality per import</CardTitle></CardHeader><CardContent>
              {q.input_quality.length ? <Table head={['Job', 'File', 'Imported', 'Rejected rows']}>{q.input_quality.map((j) => <tr key={j.job_id}><td className="px-3 py-1">#{j.job_id}</td><td className="px-3 py-1">{j.file}</td><td className="px-3 py-1 text-xs">{fmtDate(j.imported_at)}</td><td className="px-3 py-1">{(j.rejected_rate * 100).toFixed(1)}%</td></tr>)}</Table> : <Empty>No file imports (synthetic datasets are generated, not imported).</Empty>}
            </CardContent></Card>
          </div>
        </>
      )}
    </div>
  )
}
