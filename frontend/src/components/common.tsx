import { useQuery } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import type { ReactNode, SelectHTMLAttributes } from 'react'
import { Link } from 'react-router'
import { Card, CardContent } from '@/components/ui/card'
import { api } from '@/lib/api'
import type { Dataset } from '@/lib/types'
import { cn } from '@/lib/utils'
import { usePrefs } from '@/stores/prefs'

export function PageHeader({ title, icon: Icon, children }: { title: string; icon?: LucideIcon; children?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
        {Icon && <Icon className="h-5 w-5 text-accent" />}{title}
      </h1>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </div>
  )
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-xs text-muted">{label}</div>
        <div className="mt-1 text-xl font-semibold tabular-nums">{value}</div>
        {hint && <div className="mt-0.5 text-[11px] text-muted">{hint}</div>}
      </CardContent>
    </Card>
  )
}

export function Select({ className, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn('h-9 rounded-md border border-border bg-surface-2 px-2 text-sm focus-visible:outline-2 focus-visible:outline-accent', className)}
      {...props}
    />
  )
}

export function Badge({ children, tone = 'default' }: { children: ReactNode; tone?: 'default' | 'ok' | 'warn' | 'danger' | 'accent' }) {
  const tones = {
    default: 'bg-surface-2 text-muted',
    ok: 'bg-ok/15 text-ok',
    warn: 'bg-warn/15 text-warn',
    danger: 'bg-danger/15 text-danger',
    accent: 'bg-accent/15 text-accent',
  }
  return <span className={cn('inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium', tones[tone])}>{children}</span>
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  return <p className="text-sm text-danger">{(error as Error).message}</p>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-10 text-center text-sm text-muted">{children}</div>
}

export const useDatasets = () => useQuery({ queryKey: ['datasets'], queryFn: () => api<Dataset[]>('/api/datasets') })

/** Header control choosing the dataset most pages work on. */
export function DatasetPicker() {
  const { data, isFetching } = useDatasets()
  const { datasetId, setDataset } = usePrefs()
  if (!data?.length) return <Link to="/datasets" className="text-xs text-accent">No datasets — import one</Link>
  const current = data.find((d) => d.id === datasetId)
  // Auto-select only when nothing is chosen, or the chosen dataset is gone from a fresh list
  // (a stale list during refetch must not override a dataset that was just created).
  if (!current && (datasetId === null || !isFetching)) queueMicrotask(() => setDataset(data[0].id))
  return (
    <Select value={current?.id ?? ''} onChange={(e) => setDataset(Number(e.target.value))} className="h-8 max-w-64 text-xs" aria-label="Active dataset">
      {data.map((d) => <option key={d.id} value={d.id}>#{d.id} {d.name} ({d.transaction_count.toLocaleString()} tx)</option>)}
    </Select>
  )
}

/** Wraps pages that need an active dataset. */
export function RequireDataset({ children }: { children: (datasetId: number) => ReactNode }) {
  const datasetId = usePrefs((s) => s.datasetId)
  const { data, isLoading } = useDatasets()
  if (isLoading) return <Empty>Loading…</Empty>
  if (!data?.length || !datasetId) {
    return (
      <Card><Empty>No dataset selected. <Link className="text-accent" to="/datasets">Import a file</Link> or generate one in the <Link className="text-accent" to="/lab">Scenario Lab</Link>.</Empty></Card>
    )
  }
  return <>{children(datasetId)}</>
}

export function Table({ head, children }: { head: ReactNode[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[13px]">
        <thead className="border-b border-border text-xs text-muted">
          <tr>{head.map((h, i) => <th key={i} className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-border">{children}</tbody>
      </table>
    </div>
  )
}

export function download(url: string, filename: string, token: string | null) {
  return fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
    .then(async (r) => {
      if (!r.ok) throw new Error((await r.json().catch(() => null))?.error?.message ?? r.statusText)
      return r.blob()
    })
    .then((blob) => {
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = filename
      a.click()
      URL.revokeObjectURL(a.href)
    })
}
