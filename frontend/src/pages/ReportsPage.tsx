import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileText } from 'lucide-react'
import { useState } from 'react'
import { Empty, ErrorNote, PageHeader, Select, Table, download } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { api, post } from '@/lib/api'
import { fmtDate } from '@/lib/format'
import { useAuth } from '@/stores/auth'

interface Report { id: number; investigation_id: number; format: string; report_version: number; sha256: string; generated_by: string; created_at: string }

export function ReportsPage() {
  const token = useAuth((s) => s.token)
  const qc = useQueryClient()
  const invs = useQuery({ queryKey: ['investigations'], queryFn: () => api<{ id: number; title: string }[]>('/api/investigations') })
  const reports = useQuery({ queryKey: ['reports'], queryFn: () => api<Report[]>('/api/reports') })
  const [inv, setInv] = useState('')
  const [fmt, setFmt] = useState('pdf')
  const gen = useMutation({
    mutationFn: async () => {
      const r = await post<Report>('/api/reports/generate', { investigation_id: Number(inv), format: fmt })
      await download(`/api/reports/${r.id}`, `investigation-${inv}-v${r.report_version}.${fmt}`, token)
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['reports'] }),
  })
  return (
    <div className="space-y-3">
      <PageHeader title="Reports" icon={FileText} />
      <Card>
        <CardHeader><CardTitle>Export an investigation</CardTitle></CardHeader>
        <CardContent className="space-y-2">
          <div className="flex flex-wrap gap-2">
            <Select value={inv} onChange={(e) => setInv(e.target.value)}><option value="">Choose investigation…</option>{invs.data?.map((i) => <option key={i.id} value={i.id}>#{i.id} {i.title}</option>)}</Select>
            <Select value={fmt} onChange={(e) => setFmt(e.target.value)}><option value="pdf">PDF</option><option value="csv">CSV</option><option value="json">JSON</option></Select>
            <Button disabled={!inv || gen.isPending} onClick={() => gen.mutate()}>Generate &amp; download</Button>
          </div>
          <ErrorNote error={gen.error ?? invs.error} />
          <p className="text-[11px] text-muted">Reports contain the summary, period, dataset, accounts, transactions, evidence references, rules triggered, score breakdown, network visualization (PDF), analyst notes, the human review outcome and limitations. Automated findings and human conclusions are kept in separate sections. Each report gets a version number and a SHA-256 hash.</p>
        </CardContent>
      </Card>
      <Card>
        {!reports.data?.length ? <Empty>No reports generated yet.</Empty> : (
          <Table head={['Report', 'Investigation', 'Format', 'Version', 'SHA-256', 'Generated', '']}>
            {reports.data.map((r) => (
              <tr key={r.id}><td className="px-3 py-1.5">#{r.id}</td><td className="px-3 py-1.5">#{r.investigation_id}</td><td className="px-3 py-1.5 uppercase">{r.format}</td><td className="px-3 py-1.5">v{r.report_version}</td>
                <td className="px-3 py-1.5 font-mono text-[11px]">{r.sha256.slice(0, 16)}…</td><td className="px-3 py-1.5 text-xs">{fmtDate(r.created_at)} · {r.generated_by}</td>
                <td className="px-3 py-1.5"><Button size="sm" variant="outline" onClick={() => download(`/api/reports/${r.id}`, `investigation-${r.investigation_id}-v${r.report_version}.${r.format}`, token)}>Download</Button></td></tr>
            ))}
          </Table>
        )}
      </Card>
    </div>
  )
}
