import { useQuery } from '@tanstack/react-query'
import { ListOrdered, X } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { Badge, Empty, ErrorNote, PageHeader, RequireDataset, Select, Table } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { fmtDate, fmtMoney, fmtNum } from '@/lib/format'
import type { Page, Tx } from '@/lib/types'

interface TxPage extends Page<Tx> { facets: { channels: string[]; currencies: string[]; statuses: string[] } }
type TxDetail = Tx & { metadata: Record<string, string>; device: string | null; merchant: string | null
  provenance: { dataset: string; dataset_id: number; import_job_id: number | null; source_file: string | null; source_file_sha256: string | null; source_record_id: string | null } }

export function TxDetailCard({ id, onClose }: { id: number; onClose?: () => void }) {
  const { data, error } = useQuery({ queryKey: ['tx', id], queryFn: () => api<TxDetail>(`/api/transactions/${id}`) })
  if (error) return <ErrorNote error={error} />
  if (!data) return null
  const row = (k: string, v: React.ReactNode) => <div className="flex justify-between gap-3 py-1 text-xs"><span className="text-muted">{k}</span><span className="text-right font-mono">{v ?? '—'}</span></div>
  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>Transaction {data.transaction_id}</CardTitle>
        {onClose && <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></Button>}
      </CardHeader>
      <CardContent className="divide-y divide-border">
        {row('From', <Link className="text-accent" to={`/accounts?account=${encodeURIComponent(data.from_account)}`}>{data.from_account}</Link>)}
        {row('To', <Link className="text-accent" to={`/accounts?account=${encodeURIComponent(data.to_account)}`}>{data.to_account}</Link>)}
        {row('Timestamp', fmtDate(data.timestamp))}
        {row('Timestamp (UTC)', data.timestamp)}
        {row('Source timezone', data.source_timezone ?? 'given with offset')}
        {row('Amount', fmtMoney(data.amount, data.currency))}
        {row('Currency', data.currency)}
        {row('Channel', data.channel)}
        {row('Type', data.transaction_type)}
        {row('Status', data.status)}
        {row('Device', data.device)}
        {row('Merchant', data.merchant)}
        {row('Reference', data.reference)}
        {row('Dataset', `#${data.provenance.dataset_id} ${data.provenance.dataset}`)}
        {row('Source file', data.provenance.source_file ?? 'generated')}
        {row('Source record', data.provenance.source_record_id)}
        {Object.entries(data.metadata ?? {}).map(([k, v]) => row(`meta.${k}`, v))}
      </CardContent>
    </Card>
  )
}

function Explorer({ datasetId }: { datasetId: number }) {
  const [f, setF] = useState({ account: '', q: '', date_from: '', date_to: '', min_amount: '', max_amount: '', channel: '', currency: '', status: '' })
  const [sort, setSort] = useState('-timestamp')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<number | null>(null)
  const params = new URLSearchParams({ dataset_id: String(datasetId), sort, page: String(page), page_size: '50' })
  Object.entries(f).forEach(([k, v]) => v && params.set(k, k.startsWith('date') ? new Date(v).toISOString() : v))
  const { data, error, isFetching } = useQuery({ queryKey: ['txs', params.toString()], queryFn: () => api<TxPage>(`/api/transactions?${params}`) })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => { setF({ ...f, [k]: e.target.value }); setPage(1) }
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
      <Card>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-5">
            <Input placeholder="Account ID" value={f.account} onChange={set('account')} />
            <Input placeholder="Transaction ID contains" value={f.q} onChange={set('q')} />
            <Input type="datetime-local" value={f.date_from} onChange={set('date_from')} title="From" />
            <Input type="datetime-local" value={f.date_to} onChange={set('date_to')} title="To" />
            <div className="flex gap-1"><Input placeholder="Min" value={f.min_amount} onChange={set('min_amount')} /><Input placeholder="Max" value={f.max_amount} onChange={set('max_amount')} /></div>
            <Select value={f.channel} onChange={set('channel')}><option value="">All channels</option>{data?.facets.channels.map((c) => <option key={c}>{c}</option>)}</Select>
            <Select value={f.currency} onChange={set('currency')}><option value="">All currencies</option>{data?.facets.currencies.map((c) => <option key={c}>{c}</option>)}</Select>
            <Select value={f.status} onChange={set('status')}><option value="">All statuses</option>{data?.facets.statuses.map((c) => <option key={c}>{c}</option>)}</Select>
            <Select value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="-timestamp">Newest first</option><option value="timestamp">Oldest first</option>
              <option value="-amount">Largest amount</option><option value="amount">Smallest amount</option>
            </Select>
          </div>
          <ErrorNote error={error} />
          <div className="flex items-center justify-between text-xs text-muted">
            <span>{data ? `${fmtNum(data.total)} transactions` : 'Loading…'}{isFetching && ' · updating'}</span>
            <span className="flex items-center gap-2">
              <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</Button>
              Page {page} / {pages}
              <Button size="sm" variant="outline" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
            </span>
          </div>
          {data?.items.length === 0 ? <Empty>No transactions match these filters.</Empty> : (
            <Table head={['Time', 'Transaction', 'From', 'To', 'Amount', 'Channel', 'Status']}>
              {data?.items.map((t) => (
                <tr key={t.id} onClick={() => setSelected(t.id)} className={`cursor-pointer hover:bg-surface-2 ${selected === t.id ? 'bg-surface-2' : ''}`}>
                  <td className="px-3 py-1.5 whitespace-nowrap text-xs">{fmtDate(t.timestamp)}</td>
                  <td className="px-3 py-1.5 font-mono text-xs">{t.transaction_id}</td>
                  <td className="px-3 py-1.5 font-mono text-xs">{t.from_account}</td>
                  <td className="px-3 py-1.5 font-mono text-xs">{t.to_account}</td>
                  <td className="px-3 py-1.5 text-right tabular-nums">{fmtMoney(t.amount, t.currency)}</td>
                  <td className="px-3 py-1.5">{t.channel ?? '—'}</td>
                  <td className="px-3 py-1.5"><Badge tone={t.status === 'completed' ? 'ok' : t.status === 'failed' ? 'danger' : 'warn'}>{t.status}</Badge></td>
                </tr>
              ))}
            </Table>
          )}
        </CardContent>
      </Card>
      <div>{selected ? <TxDetailCard id={selected} onClose={() => setSelected(null)} /> : <Card><Empty>Select a transaction to see its full record and provenance.</Empty></Card>}</div>
    </div>
  )
}

export function TransactionsPage() {
  return (
    <div>
      <PageHeader title="Transaction Explorer" icon={ListOrdered} />
      <RequireDataset>{(id) => <Explorer datasetId={id} />}</RequireDataset>
    </div>
  )
}
