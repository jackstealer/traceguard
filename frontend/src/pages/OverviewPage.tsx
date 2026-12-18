import { useQuery } from '@tanstack/react-query'
import { Database, FlaskConical, LayoutDashboard, Upload } from 'lucide-react'
import { Link } from 'react-router'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge, Empty, ErrorNote, PageHeader, Stat, useDatasets } from '@/components/common'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useChartTheme } from '@/charts/theme'
import { api } from '@/lib/api'
import { fmtMoney, fmtNum, pct } from '@/lib/format'
import { usePrefs } from '@/stores/prefs'

interface Overview {
  dataset: { name: string; source_type: string; version: number }
  totals: { transactions: number; accounts: number; connected_networks: number; largest_network: number; alerts_latest_run: number; alerts_all_runs: number; unreviewed_alerts: number; investigations_open: number; data_quality: string; overdue_alerts: number }
  main_currency: string | null
  daily_volume: { date: string; count: number; amount: number }[]
  weekly_flows: { week: string; inflow: number; outflow: number }[]
  flow_note: string
  channel_mix: Record<string, number>
  alert_trend: { week: string; alerts: number }[]
  alert_categories: Record<string, number>
  alert_priorities: Record<string, number>
  network_trend: { period: string; active_accounts: number; new_relationships: number; components: number }[]
  quality: { status: string; field_completeness: Record<string, number>; import_rows_total: number; import_rows_rejected: number; issues: string[] }
  latest_run: { id: number } | null
}

function EmptyState() {
  return (
    <Card>
      <CardContent className="flex flex-col items-center gap-4 px-6 py-14 text-center">
        <Database className="h-10 w-10 text-muted" />
        <div className="space-y-1">
          <p className="text-base font-medium">No datasets imported yet</p>
          <p className="max-w-md text-sm text-muted">Metrics and charts here are computed from stored transactions. Import an authorized CSV/Parquet file or generate a clearly-labelled synthetic dataset to begin.</p>
        </div>
        <div className="flex gap-4 text-sm">
          <Link to="/datasets" className="flex items-center gap-1.5 text-accent"><Upload className="h-4 w-4" /> Import data</Link>
          <Link to="/lab" className="flex items-center gap-1.5 text-accent"><FlaskConical className="h-4 w-4" /> Generate synthetic data</Link>
        </div>
      </CardContent>
    </Card>
  )
}

function Dashboard({ datasetId }: { datasetId: number }) {
  const ct = useChartTheme()
  const { data: o, error } = useQuery({ queryKey: ['overview', datasetId], queryFn: () => api<Overview>(`/api/analytics/overview?dataset_id=${datasetId}`) })
  if (error) return <ErrorNote error={error} />
  if (!o) return <Empty>Computing overview…</Empty>
  const t = o.totals
  const cur = o.main_currency ?? 'INR'
  const pie = (d: Record<string, number>) => Object.entries(d).map(([name, value]) => ({ name, value }))
  const axis = { tick: ct.tick, stroke: ct.grid }
  return (
    <div className="space-y-3">
      {o.dataset.source_type === 'synthetic' && <p className="rounded bg-accent/10 px-3 py-2 text-xs text-accent">Synthetic demo dataset “{o.dataset.name}” — generated data, no real people or accounts.</p>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <Stat label="Transactions processed" value={fmtNum(t.transactions)} />
        <Stat label="Accounts analysed" value={fmtNum(t.accounts)} />
        <Stat label="Connected networks" value={fmtNum(t.connected_networks)} hint={`largest: ${fmtNum(t.largest_network)} accounts`} />
        <Stat label="Alerts (latest run)" value={fmtNum(t.alerts_latest_run)} hint={o.latest_run ? `run #${o.latest_run.id}` : 'no detection run yet'} />
        <Stat label="Unreviewed alerts" value={fmtNum(t.unreviewed_alerts)} />
        <Stat label="Overdue alerts" value={fmtNum(t.overdue_alerts)} hint="open past their review deadline (SLA)" />
        <Stat label="Investigations open" value={fmtNum(t.investigations_open)} />
        <Stat label="Data quality" value={<Badge tone={t.data_quality === 'good' ? 'ok' : 'warn'}>{t.data_quality}</Badge>} hint={`${fmtNum(o.quality.import_rows_rejected)} rows rejected at import`} />
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        <Card><CardHeader><CardTitle>Transaction volume over time ({cur}, daily)</CardTitle></CardHeader><CardContent className="h-64">
          <ResponsiveContainer><AreaChart data={o.daily_volume}><CartesianGrid stroke={ct.grid} vertical={false} /><XAxis dataKey="date" {...axis} minTickGap={30} /><YAxis yAxisId="c" {...axis} /><YAxis yAxisId="a" orientation="right" {...axis} tickFormatter={(v) => `${(v / 1e5).toFixed(0)}L`} />
            <Tooltip contentStyle={ct.tooltip} formatter={(v, n) => (n === 'amount' ? fmtMoney(Number(v), cur) : v)} /><Legend />
            <Area yAxisId="a" dataKey="amount" stroke={ct.series[1]} fill={ct.series[1]} fillOpacity={0.15} /><Area yAxisId="c" dataKey="count" stroke={ct.series[0]} fill={ct.series[0]} fillOpacity={0.2} /></AreaChart></ResponsiveContainer>
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Incoming vs outgoing activity (weekly)</CardTitle></CardHeader><CardContent className="h-64">
          <ResponsiveContainer><BarChart data={o.weekly_flows}><CartesianGrid stroke={ct.grid} vertical={false} /><XAxis dataKey="week" {...axis} minTickGap={30} /><YAxis {...axis} tickFormatter={(v) => `${(v / 1e5).toFixed(0)}L`} />
            <Tooltip contentStyle={ct.tooltip} formatter={(v) => fmtMoney(Number(v), cur)} /><Legend /><Bar dataKey="inflow" fill={ct.series[2]} /><Bar dataKey="outflow" fill={ct.series[4]} /></BarChart></ResponsiveContainer>
        </CardContent><p className="px-4 pb-3 text-[11px] text-muted">{o.flow_note}</p></Card>
        <Card><CardHeader><CardTitle>Alert trend (by week of first activity, latest run)</CardTitle></CardHeader><CardContent className="h-56">
          {o.alert_trend.length ? <ResponsiveContainer><BarChart data={o.alert_trend}><CartesianGrid stroke={ct.grid} vertical={false} /><XAxis dataKey="week" {...axis} /><YAxis allowDecimals={false} {...axis} /><Tooltip contentStyle={ct.tooltip} /><Bar dataKey="alerts" fill={ct.series[1]} /></BarChart></ResponsiveContainer>
            : <Empty>No alerts yet. <Link className="text-accent" to="/alerts">Run detection</Link>.</Empty>}
        </CardContent></Card>
        <div className="grid grid-cols-2 gap-3">
          <Card><CardHeader><CardTitle>Detection categories</CardTitle></CardHeader><CardContent className="h-56">
            {Object.keys(o.alert_categories).length ? <ResponsiveContainer><PieChart><Pie data={pie(o.alert_categories)} dataKey="value" nameKey="name" innerRadius={40} outerRadius={70}>{pie(o.alert_categories).map((_, i) => <Cell key={i} fill={ct.series[i % ct.series.length]} />)}</Pie><Tooltip contentStyle={ct.tooltip} /><Legend /></PieChart></ResponsiveContainer> : <Empty>No alerts</Empty>}
          </CardContent></Card>
          <Card><CardHeader><CardTitle>Channel mix</CardTitle></CardHeader><CardContent className="h-56">
            <ResponsiveContainer><PieChart><Pie data={pie(o.channel_mix)} dataKey="value" nameKey="name" innerRadius={40} outerRadius={70}>{pie(o.channel_mix).map((_, i) => <Cell key={i} fill={ct.series[i % ct.series.length]} />)}</Pie><Tooltip contentStyle={ct.tooltip} /><Legend /></PieChart></ResponsiveContainer>
          </CardContent></Card>
        </div>
        <Card><CardHeader><CardTitle>Network activity trend (weekly)</CardTitle></CardHeader><CardContent className="h-56">
          <ResponsiveContainer><LineChart data={o.network_trend}><CartesianGrid stroke={ct.grid} vertical={false} /><XAxis dataKey="period" {...axis} minTickGap={30} /><YAxis {...axis} /><Tooltip contentStyle={ct.tooltip} /><Legend />
            <Line dataKey="active_accounts" stroke={ct.series[0]} dot={false} name="Active accounts" /><Line dataKey="new_relationships" stroke={ct.series[1]} dot={false} name="New relationships" /></LineChart></ResponsiveContainer>
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Dataset quality</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
          {Object.entries(o.quality.field_completeness).map(([k, v]) => (
            <div key={k}><div className="flex justify-between"><span className="text-muted">{k} populated</span><span>{pct(v)}</span></div><div className="mt-1 h-1.5 rounded bg-surface-2"><div className="h-1.5 rounded bg-accent" style={{ width: `${v}%` }} /></div></div>
          ))}
          <div className="flex justify-between pt-1"><span className="text-muted">Import rows rejected</span><span>{fmtNum(o.quality.import_rows_rejected)} / {fmtNum(o.quality.import_rows_total)}</span></div>
          {o.quality.issues.map((i) => <p key={i} className="text-warn">• {i}</p>)}
        </CardContent></Card>
      </div>
    </div>
  )
}

export function OverviewPage() {
  const { data, isLoading } = useDatasets()
  const datasetId = usePrefs((s) => s.datasetId)
  return (
    <div>
      <PageHeader title="Overview" icon={LayoutDashboard} />
      {isLoading ? <Empty>Loading…</Empty> : !data?.length || !datasetId ? <EmptyState /> : <Dashboard datasetId={datasetId} />}
    </div>
  )
}
