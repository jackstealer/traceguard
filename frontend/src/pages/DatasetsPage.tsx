import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Boxes, Download, FileUp, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Badge, Empty, ErrorNote, PageHeader, Select, Table, download, useDatasets } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api, post } from '@/lib/api'
import { fmtDate, fmtNum, pct } from '@/lib/format'
import type { Dataset } from '@/lib/types'
import { useAuth } from '@/stores/auth'
import { usePrefs } from '@/stores/prefs'

interface Schema { transactions: { fields: string[]; required: string[] }; accounts: { fields: string[]; required: string[] } }
interface UploadOut {
  job_id: number; kind: 'transactions' | 'accounts'; columns: string[]; preview: Record<string, string>[]
  suggested_mapping: Record<string, string>; detected_preset: string | null; already_imported_job_id: number | null
}
interface ValidateOut {
  job_id: number; total_rows: number; valid_rows: number; rejected_rows: number
  error_counts: Record<string, number>; warnings: string[]
  sample_errors: { row: number; field: string; code: string; message: string; value: string }[]
}

function ImportWizard({ dataset, onDone }: { dataset: Dataset; onDone: () => void }) {
  const token = useAuth((s) => s.token)
  const schema = useQuery({ queryKey: ['schema'], queryFn: () => api<Schema>('/api/datasets/schema') })
  const [kind, setKind] = useState<'transactions' | 'accounts'>('transactions')
  const [up, setUp] = useState<UploadOut | null>(null)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [currency, setCurrency] = useState('INR')
  const [tz, setTz] = useState('Asia/Kolkata')
  const [validation, setValidation] = useState<ValidateOut | null>(null)
  const qc = useQueryClient()

  const upload = useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('kind', kind)
      return api<UploadOut>(`/api/datasets/${dataset.id}/uploads`, { method: 'POST', body: fd })
    },
    onSuccess: (r) => { setUp(r); setMapping(r.suggested_mapping); setValidation(null) },
  })
  const validate = useMutation({
    mutationFn: () => post<ValidateOut>(`/api/datasets/${dataset.id}/imports/${up!.job_id}/validate`,
      { mapping, default_currency: currency, source_timezone: tz }),
    onSuccess: setValidation,
  })
  const confirm = useMutation({
    mutationFn: () => post<Record<string, number>>(`/api/datasets/${dataset.id}/imports/${up!.job_id}/confirm`, {}),
    onSuccess: () => qc.invalidateQueries(),
  })
  const fields = schema.data?.[kind]
  const required = new Set(fields?.required ?? [])

  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>Import into “{dataset.name}”</CardTitle>
        <Button variant="ghost" size="sm" onClick={onDone}>Close</Button>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <label className="space-y-1 text-xs text-muted">File contains
            <Select value={kind} onChange={(e) => { setKind(e.target.value as typeof kind); setUp(null) }} className="block">
              <option value="transactions">Transactions</option>
              <option value="accounts">Account attributes</option>
            </Select>
          </label>
          <label className="space-y-1 text-xs text-muted">CSV or Parquet (authorized data only)
            <Input type="file" accept=".csv,.parquet,.pq" className="block pt-1.5"
              onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
          </label>
        </div>
        <ErrorNote error={upload.error} />
        {up && (
          <>
            {up.already_imported_job_id && (
              <p className="rounded bg-warn/10 p-2 text-xs text-warn">This exact file was already imported (job #{up.already_imported_job_id}). Re-importing skips existing transaction IDs, so nothing is duplicated.</p>
            )}
            {up.detected_preset && <p className="text-xs text-muted">Detected <b>{up.detected_preset.toUpperCase()}</b> export: mapping preset applied; label columns (is_sar, alert_id) are excluded.</p>}
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">Preview (first rows)</h4>
              <div className="max-h-56 overflow-auto rounded border border-border">
                <Table head={up.columns}>
                  {up.preview.slice(0, 8).map((r, i) => (
                    <tr key={i}>{up.columns.map((c) => <td key={c} className="px-3 py-1.5 whitespace-nowrap font-mono text-xs">{r[c]}</td>)}</tr>
                  ))}
                </Table>
              </div>
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">Column mapping</h4>
              <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-4">
                {fields?.fields.map((f) => (
                  <label key={f} className="space-y-1 text-xs">
                    <span className="text-muted">{f}{required.has(f) && <span className="text-danger"> *</span>}</span>
                    <Select className="block w-full" value={mapping[f] ?? ''} onChange={(e) => setMapping({ ...mapping, [f]: e.target.value })}>
                      <option value="">— not mapped —</option>
                      {up.columns.map((c) => <option key={c} value={c}>{c}</option>)}
                    </Select>
                  </label>
                ))}
                {kind === 'transactions' && (
                  <label className="space-y-1 text-xs"><span className="text-muted">Default currency (if unmapped)</span>
                    <Input value={currency} maxLength={3} onChange={(e) => setCurrency(e.target.value.toUpperCase())} /></label>
                )}
                <label className="space-y-1 text-xs"><span className="text-muted">Timezone of naive timestamps</span>
                  <Input value={tz} onChange={(e) => setTz(e.target.value)} /></label>
              </div>
            </div>
            <div className="flex gap-2">
              <Button onClick={() => validate.mutate()} disabled={validate.isPending}>Validate</Button>
              {validation && (
                <Button onClick={() => confirm.mutate()} disabled={confirm.isPending || confirm.isSuccess || validation.valid_rows === 0}>
                  Confirm import of {fmtNum(validation.valid_rows)} rows
                </Button>
              )}
            </div>
            <ErrorNote error={validate.error ?? confirm.error} />
            {validation && (
              <div className="space-y-2 rounded border border-border p-3">
                <div className="flex flex-wrap gap-4 text-sm">
                  <span>Total <b>{fmtNum(validation.total_rows)}</b></span>
                  <span className="text-ok">Valid <b>{fmtNum(validation.valid_rows)}</b></span>
                  <span className={validation.rejected_rows ? 'text-danger' : ''}>Rejected <b>{fmtNum(validation.rejected_rows)}</b></span>
                  <Button variant="outline" size="sm" onClick={() => download(`/api/datasets/${dataset.id}/imports/${validation.job_id}/report.csv`, `import-${validation.job_id}-validation.csv`, token)}>
                    <Download className="h-3.5 w-3.5" /> Validation report
                  </Button>
                </div>
                {validation.warnings.map((w) => <p key={w} className="text-xs text-warn">{w}</p>)}
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(validation.error_counts).map(([c, n]) => <Badge key={c} tone="danger">{c}: {n}</Badge>)}
                </div>
                {validation.sample_errors.length > 0 && (
                  <div className="max-h-48 overflow-auto">
                    <Table head={['Row', 'Field', 'Problem', 'Value']}>
                      {validation.sample_errors.map((e, i) => (
                        <tr key={i}><td className="px-3 py-1">{e.row}</td><td className="px-3 py-1">{e.field}</td>
                          <td className="px-3 py-1">{e.message}</td><td className="px-3 py-1 font-mono text-xs">{e.value}</td></tr>
                      ))}
                    </Table>
                  </div>
                )}
              </div>
            )}
          </>
        )}
        {confirm.data && (
          <p className="text-sm text-ok">
            Import complete. {'inserted' in confirm.data
              ? `${fmtNum(confirm.data.inserted)} transactions added, ${fmtNum(confirm.data.skipped_existing)} already present (skipped).`
              : `${fmtNum(confirm.data.accounts_upserted)} accounts updated.`} Dataset is now version {confirm.data.dataset_version}.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

interface Quality {
  status: string; transaction_count: number; account_count: number
  field_completeness: Record<string, number>; account_field_completeness: Record<string, number>
  status_distribution: Record<string, number>; currency_distribution: Record<string, number>
  channel_distribution: Record<string, number>; import_rows_total: number; import_rows_rejected: number
  rejection_error_counts: Record<string, number>; issues: string[]
  imports: { job_id: number; file_name: string; kind: string; status: string; total_rows: number; accepted_rows: number; rejected_rows: number; created_at: string }[]
}

export function QualityPanel({ datasetId }: { datasetId: number }) {
  const token = useAuth((s) => s.token)
  const { data, error } = useQuery({ queryKey: ['quality', datasetId], queryFn: () => api<Quality>(`/api/datasets/${datasetId}/quality`) })
  if (error) return <ErrorNote error={error} />
  if (!data) return null
  const dist = (title: string, d: Record<string, number>) => (
    <div><div className="mb-1 text-xs text-muted">{title}</div>
      <div className="flex flex-wrap gap-1">{Object.entries(d).map(([k, v]) => <Badge key={k}>{k}: {fmtNum(v)}</Badge>)}</div></div>
  )
  return (
    <div className="space-y-3 text-sm">
      <div className="flex items-center gap-2">Data quality: <Badge tone={data.status === 'good' ? 'ok' : data.status === 'empty' ? 'default' : 'warn'}>{data.status}</Badge></div>
      {data.issues.map((i) => <p key={i} className="text-xs text-warn">• {i}</p>)}
      <div className="grid gap-3 md:grid-cols-2">
        <div><div className="mb-1 text-xs text-muted">Transaction field completeness</div>
          {Object.entries(data.field_completeness).map(([k, v]) => <div key={k} className="flex justify-between text-xs"><span>{k}</span><span>{pct(v)}</span></div>)}</div>
        <div><div className="mb-1 text-xs text-muted">Account field completeness</div>
          {Object.entries(data.account_field_completeness).map(([k, v]) => <div key={k} className="flex justify-between text-xs"><span>{k}</span><span>{pct(v)}</span></div>)}</div>
      </div>
      {dist('Status', data.status_distribution)}
      {dist('Currency', data.currency_distribution)}
      {dist('Channel', data.channel_distribution)}
      <div className="text-xs text-muted">Imports</div>
      <Table head={['Job', 'File', 'Kind', 'Status', 'Rows', 'Accepted', 'Rejected', 'Report']}>
        {data.imports.map((j) => (
          <tr key={j.job_id}>
            <td className="px-3 py-1">#{j.job_id}</td><td className="px-3 py-1">{j.file_name}</td><td className="px-3 py-1">{j.kind}</td>
            <td className="px-3 py-1">{j.status}</td><td className="px-3 py-1">{fmtNum(j.total_rows)}</td>
            <td className="px-3 py-1">{fmtNum(j.accepted_rows)}</td><td className="px-3 py-1">{fmtNum(j.rejected_rows)}</td>
            <td className="px-3 py-1">{j.status !== 'uploaded' && (
              <button className="text-accent" onClick={() => download(`/api/datasets/${datasetId}/imports/${j.job_id}/report.csv`, `import-${j.job_id}.csv`, token)}>CSV</button>)}</td>
          </tr>
        ))}
      </Table>
    </div>
  )
}

export function DatasetsPage() {
  const { data, error } = useDatasets()
  const user = useAuth((s) => s.user)
  const { setDataset } = usePrefs()
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const [importing, setImporting] = useState<Dataset | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const canEdit = user?.role === 'admin' || user?.role === 'investigator'

  const create = useMutation({
    mutationFn: () => post<Dataset>('/api/datasets', { name }),
    onSuccess: (d) => { setName(''); qc.invalidateQueries({ queryKey: ['datasets'] }); setImporting(d); setDataset(d.id) },
  })
  const remove = useMutation({
    mutationFn: (id: number) => api(`/api/datasets/${id}`, { method: 'DELETE' }),
    onSuccess: () => qc.invalidateQueries(),
  })

  return (
    <div className="space-y-4">
      <PageHeader title="Datasets" icon={Boxes}>
        {canEdit && (
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
            <Input placeholder="New dataset name" value={name} onChange={(e) => setName(e.target.value)} required className="w-56" />
            <Button type="submit"><FileUp className="h-4 w-4" />Create &amp; import</Button>
          </form>
        )}
      </PageHeader>
      <ErrorNote error={error ?? create.error ?? remove.error} />
      {importing && <ImportWizard dataset={importing} onDone={() => setImporting(null)} />}
      <Card>
        {!data?.length ? <Empty>No datasets yet. Create one above, or generate a synthetic dataset in the Scenario Lab.</Empty> : (
          <Table head={['ID', 'Name', 'Source', 'Transactions', 'Accounts', 'Period', 'Version', '']}>
            {data.map((d) => (
              <tr key={d.id} className="hover:bg-surface-2">
                <td className="px-3 py-2">#{d.id}</td>
                <td className="px-3 py-2"><button className="font-medium text-accent" onClick={() => setSelected(selected === d.id ? null : d.id)}>{d.name}</button></td>
                <td className="px-3 py-2"><Badge tone={d.source_type === 'synthetic' ? 'accent' : 'default'}>{d.source_type}</Badge></td>
                <td className="px-3 py-2 tabular-nums">{fmtNum(d.transaction_count)}</td>
                <td className="px-3 py-2 tabular-nums">{fmtNum(d.account_count)}</td>
                <td className="px-3 py-2 text-xs">{fmtDate(d.first_transaction, false)} – {fmtDate(d.last_transaction, false)}</td>
                <td className="px-3 py-2">v{d.version}</td>
                <td className="px-3 py-2 text-right whitespace-nowrap">
                  {canEdit && <Button size="sm" variant="outline" onClick={() => setImporting(d)}>Import file</Button>}{' '}
                  {user?.role === 'admin' && (
                    <Button size="sm" variant="ghost" aria-label="Delete dataset"
                      onClick={() => { if (window.confirm(`Delete dataset "${d.name}" and all its transactions, alerts and runs? Investigations are kept.`)) remove.mutate(d.id) }}>
                      <Trash2 className="h-4 w-4 text-danger" />
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      {selected && <Card><CardHeader><CardTitle>Dataset #{selected} — quality and imports</CardTitle></CardHeader><CardContent><QualityPanel datasetId={selected} /></CardContent></Card>}
    </div>
  )
}
