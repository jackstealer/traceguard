import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileCheck2, Save } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { ErrorNote, Select, download } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ApiError, api, post } from '@/lib/api'
import { useAuth } from '@/stores/auth'

type Value = string | boolean | null
interface Field { key: string; label: string; required: boolean; type: 'text' | 'textarea' | 'select' | 'date' | 'bool'; value: Value; group: string; options?: { value: string; label: string }[]; help?: string }
interface Ack { bsa_id: string | null; accepted: boolean; error_count: number; activities: { errors: { code: string | null; level: string | null; text: string | null }[] }[] }
interface Report { id: number; format: string; report_version: number; created_at: string; acknowledgement: Ack | null }
interface Filing { regime: string; fields: Field[]; problems: string[]; concluded: boolean }

const REGIMES = {
  fincen_sar: { label: 'FinCEN SAR (BSA E-Filing XML)', format: 'sar_xml', ext: 'xml' },
  fiu_ind_str: { label: 'FIU-IND STR (FINGate 2.0 pack)', format: 'str_pack', ext: 'zip' },
} as const
type Regime = keyof typeof REGIMES

/** Officer completes the fields only the institution knows, then downloads a regulator submission file. */
export function FilingPanel({ investigationId }: { investigationId: number }) {
  const qc = useQueryClient()
  const token = useAuth((s) => s.token)
  const [regime, setRegime] = useState<Regime>('fincen_sar')
  const [values, setValues] = useState<Record<string, Value>>({})
  const key = ['filing', investigationId, regime]
  const q = useQuery({ queryKey: key, queryFn: () => api<Filing>(`/api/investigations/${investigationId}/filing?regime=${regime}`) })
  useEffect(() => { if (q.data) setValues(Object.fromEntries(q.data.fields.map((f) => [f.key, f.value]))) }, [q.data])
  const groups = useMemo(() => {
    const m = new Map<string, Field[]>()
    for (const f of q.data?.fields ?? []) m.set(f.group, [...(m.get(f.group) ?? []), f])
    return [...m.entries()]
  }, [q.data])
  const save = useMutation({
    mutationFn: () => api<Filing>(`/api/investigations/${investigationId}/filing`, { method: 'PUT', body: JSON.stringify({ regime, values }) }),
    onSuccess: (d) => qc.setQueryData(key, d),
  })
  const generate = useMutation({
    mutationFn: async () => {
      const saved = await save.mutateAsync()
      if (saved.problems.length) return
      const { format, ext } = REGIMES[regime]
      const r = await post<{ id: number; report_version: number }>('/api/reports/generate', { investigation_id: investigationId, format })
      qc.invalidateQueries({ queryKey: ['reports', investigationId] })
      await download(`/api/reports/${r.id}`, `investigation-${investigationId}-${format}-v${r.report_version}.${ext}`, token)
    },
  })
  const problems = (generate.error instanceof ApiError && Array.isArray(generate.error.details) ? generate.error.details as string[] : null) ?? q.data?.problems ?? []
  const reports = useQuery({ queryKey: ['reports', investigationId], queryFn: () => api<Report[]>(`/api/reports?investigation_id=${investigationId}`) })
  const ack = useMutation({
    mutationFn: ({ id, file }: { id: number; file: File }) => { const fd = new FormData(); fd.append('file', file); return api(`/api/reports/${id}/acknowledgement`, { method: 'POST', body: fd }) },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['reports', investigationId] }),
  })
  const sars = (reports.data ?? []).filter((r) => r.format === 'sar_xml')
  const set = (k: string, v: Value) => setValues((s) => ({ ...s, [k]: v }))

  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-1.5"><FileCheck2 className="h-4 w-4 text-accent" />File with the regulator</CardTitle></CardHeader>
      <CardContent className="space-y-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <Select aria-label="Filing regime" value={regime} onChange={(e) => setRegime(e.target.value as Regime)}>
            {Object.entries(REGIMES).map(([k, r]) => <option key={k} value={k}>{r.label}</option>)}
          </Select>
          <Button size="sm" variant="outline" onClick={() => save.mutate()} disabled={save.isPending || !q.data}><Save className="h-4 w-4" />Save progress</Button>
          <Button size="sm" onClick={() => generate.mutate()} disabled={generate.isPending || !q.data}><FileCheck2 className="h-4 w-4" />Validate and download</Button>
        </div>
        <p className="text-muted">
          {regime === 'fincen_sar'
            ? 'Produces a FinCEN SAR batch XML file, checked against FinCEN\'s published schema, ready to upload through BSA E-Filing. Check the acknowledgement file FinCEN returns.'
            : 'Produces a FINGate 2.0 report pack: KYC (KC1/KC2), General Transaction (GT1) and Grounds of Suspicion (GS1) files for upload through FINGate. Check the column headers against your FINGate bulk template on first use.'}
          {' '}Values are stored encrypted with the investigation. Nothing is sent to the regulator from here.
        </p>
        {q.data && !q.data.concluded && <p className="rounded bg-warn/10 p-2 text-warn">The investigation is not concluded as warranting escalation.</p>}
        {problems.length > 0 && (
          <div className="rounded border border-danger/40 p-2">
            <b className="text-danger">{problems.length} item(s) to complete before the file can be produced:</b>
            <ul className="mt-1 list-disc pl-5">{problems.slice(0, 30).map((p) => <li key={p}>{p}</li>)}</ul>
          </div>
        )}
        <ErrorNote error={q.error ?? save.error ?? (problems.length ? null : generate.error)} />
        {regime === 'fincen_sar' && sars.length > 0 && (
          <div className="rounded border border-border p-2">
            <b>FinCEN acknowledgements</b>
            <p className="text-muted">After uploading a file in BSA E-Filing, import the acknowledgement XML FinCEN returns to record the BSA ID and any errors.</p>
            <ul className="mt-1 space-y-1">{sars.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-2">
                <span>SAR XML v{r.report_version}:</span>
                {r.acknowledgement
                  ? <span className={r.acknowledgement.accepted ? 'text-ok' : 'text-danger'}>BSA ID {r.acknowledgement.bsa_id ?? '—'} · {r.acknowledgement.accepted ? 'accepted' : 'rejected'} · {r.acknowledgement.error_count} error(s){r.acknowledgement.activities.flatMap((a) => a.errors).slice(0, 3).map((e, i) => <span key={i} className="block text-muted">{e.code} {e.level}: {e.text}</span>)}</span>
                  : <label className="cursor-pointer text-accent">Import acknowledgement<input type="file" accept=".xml,text/xml,application/xml" className="sr-only" aria-label={`Import acknowledgement for SAR v${r.report_version}`} onChange={(e) => { const file = e.target.files?.[0]; if (file) ack.mutate({ id: r.id, file }) }} /></label>}
              </li>))}
            </ul>
            <ErrorNote error={ack.error} />
          </div>
        )}
        {groups.map(([group, fields]) => (
          <fieldset key={group} className="rounded border border-border p-2">
            <legend className="px-1 font-medium">{group}</legend>
            <div className="grid gap-2 md:grid-cols-2">
              {fields.map((f) => {
                const v = values[f.key]
                const id = `filing-${f.key}`
                const label = <label htmlFor={id} className="block text-[11px] text-muted">{f.label}{f.required && <span className="text-danger"> *</span>}</label>
                if (f.type === 'bool') return <label key={f.key} className="flex items-center gap-2"><input id={id} type="checkbox" checked={!!v} onChange={(e) => set(f.key, e.target.checked)} />{f.label}</label>
                return (
                  <div key={f.key} className={f.type === 'textarea' ? 'md:col-span-2' : ''}>
                    {label}
                    {f.type === 'textarea' ? <textarea id={id} className="min-h-24 w-full rounded-md border border-border bg-surface-2 p-2 text-sm" value={String(v ?? '')} onChange={(e) => set(f.key, e.target.value)} />
                      : f.type === 'select' ? <Select id={id} className="w-full" value={String(v ?? '')} onChange={(e) => set(f.key, e.target.value)}>{f.options?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</Select>
                        : <Input id={id} type={f.type === 'date' ? 'date' : 'text'} value={String(v ?? '')} onChange={(e) => set(f.key, e.target.value)} />}
                    {f.help && <p className="mt-0.5 text-[10px] text-muted">{f.help}</p>}
                  </div>
                )
              })}
            </div>
          </fieldset>
        ))}
      </CardContent>
    </Card>
  )
}
