import { useQuery } from '@tanstack/react-query'
import type { Core } from 'cytoscape'
import { Pause, Play, PlayCircle, SkipBack, SkipForward } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Empty, ErrorNote, PageHeader, RequireDataset, Select } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { NetworkGraph, type GraphData } from '@/graph/NetworkGraph'
import { api } from '@/lib/api'
import { fmtDate, fmtMoney } from '@/lib/format'
import { TxDetailCard } from './TransactionsPage'

interface Ev { seq: number; id: number; transaction_id: string; from_id: string; from_account: string; to_id: string; to_account: string; timestamp: string; amount: number; currency: string; channel: string | null; status: string; dataset: string }
interface ReplayResp extends GraphData { events: Ev[]; truncated: boolean; focus: string[]; channels: string[] }

function Player({ data }: { data: ReplayResp }) {
  const [idx, setIdx] = useState(-1)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(2)
  const [inspect, setInspect] = useState<number | null>(null)
  const cy = useRef<Core | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const ev = data.events

  useEffect(() => {
    if (!playing) return
    if (idx >= ev.length - 1) { setPlaying(false); return }
    const t = setTimeout(() => setIdx((i) => i + 1), 1000 / speed)
    return () => clearTimeout(t)
  }, [playing, idx, speed, ev.length])

  useEffect(() => {
    const c = cy.current
    if (!c) return
    c.batch(() => {
      c.elements().removeClass('active seen dim flagged newly')
      const activeNodes = new Set(data.focus)
      ev.slice(0, idx + 1).forEach((e) => { activeNodes.add(e.from_id); activeNodes.add(e.to_id) })
      c.nodes().forEach((n) => { if (!activeNodes.has(n.id())) n.addClass('dim') })
      data.focus.forEach((f) => c.getElementById(f).addClass('flagged'))
      ev.slice(0, idx).forEach((e) => c.getElementById(`e${e.from_id.slice(1)}-${e.to_id.slice(1)}`).addClass('seen'))
      const cur = ev[idx]
      if (cur) {
        c.getElementById(`e${cur.from_id.slice(1)}-${cur.to_id.slice(1)}`).addClass('active')
        // A node is "newly activated" the first time it appears in the replay.
        for (const nodeId of [cur.from_id, cur.to_id]) {
          if (idx === ev.findIndex((e) => e.to_id === nodeId || e.from_id === nodeId)) c.getElementById(nodeId).addClass('newly')
        }
        c.getElementById(cur.from_id).addClass('active')
        c.getElementById(cur.to_id).addClass('active')
      }
    })
    list.current?.querySelector(`[data-seq="${idx}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [idx, ev, data.focus])

  const cur = ev[idx]
  const trail = ev.slice(0, idx + 1)
  const totals = trail.reduce<Record<string, number>>((m, e) => ({ ...m, [e.currency]: (m[e.currency] ?? 0) + e.amount }), {})
  return (
    <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
      <Card>
        <CardContent className="space-y-3 p-3">
          <NetworkGraph data={data} height={480} onReady={(c) => { cy.current = c; setIdx((i) => i) }} onEdge={() => setPlaying(false)} />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="icon" variant="outline" onClick={() => { setPlaying(false); setIdx(-1) }} aria-label="Restart"><SkipBack className="h-4 w-4" /></Button>
            <Button size="icon" onClick={() => setPlaying(!playing)} aria-label={playing ? 'Pause' : 'Play'}>{playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}</Button>
            <Button size="icon" variant="outline" onClick={() => { setPlaying(false); setIdx(Math.min(idx + 1, ev.length - 1)) }} aria-label="Step"><SkipForward className="h-4 w-4" /></Button>
            <input type="range" min={-1} max={ev.length - 1} value={idx} onChange={(e) => { setPlaying(false); setIdx(Number(e.target.value)) }} className="flex-1 accent-[var(--accent)]" aria-label="Timeline" />
            <Select value={speed} onChange={(e) => setSpeed(Number(e.target.value))} aria-label="Speed">{[0.5, 1, 2, 4, 8].map((s) => <option key={s} value={s}>{s}× / s</option>)}</Select>
            <span className="text-xs tabular-nums text-muted">{idx + 1} / {ev.length}</span>
          </div>
          {cur ? (
            <div className="rounded border border-border p-2 text-sm">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                <span className="font-mono">{cur.transaction_id}</span><span>{cur.from_account} → {cur.to_account}</span>
                <b>{fmtMoney(cur.amount, cur.currency)}</b><span className="text-muted">{fmtDate(cur.timestamp)}</span><span className="text-muted">{cur.channel ?? 'channel unknown'}</span>
                <Button size="sm" variant="outline" onClick={() => { setPlaying(false); setInspect(cur.id) }}>Inspect record</Button>
              </div>
              <div className="mt-1 text-xs text-muted">Moved so far: {Object.entries(totals).map(([c, v]) => fmtMoney(v, c)).join(' · ')}</div>
            </div>
          ) : <p className="text-xs text-muted">Press play to replay {ev.length} transactions in chronological order.</p>}
          {data.truncated && <p className="text-xs text-warn">Event list truncated to the first {ev.length} transactions; narrow the date range.</p>}
        </CardContent>
      </Card>
      <div className="space-y-3">
        {inspect && <TxDetailCard id={inspect} onClose={() => setInspect(null)} />}
        <Card>
          <div ref={list} className="max-h-[560px] overflow-auto text-xs">
            {ev.map((e) => (
              <button key={e.seq} data-seq={e.seq} onClick={() => { setPlaying(false); setIdx(e.seq); setInspect(e.id) }}
                className={`block w-full border-b border-border px-3 py-1.5 text-left hover:bg-surface-2 ${e.seq === idx ? 'bg-accent/15' : e.seq < idx ? 'opacity-70' : ''}`}>
                <div className="flex justify-between"><span className="font-mono">{e.transaction_id}</span><span className="tabular-nums">{fmtMoney(e.amount, e.currency)}</span></div>
                <div className="flex justify-between text-muted"><span>{e.from_account} → {e.to_account}</span><span>{fmtDate(e.timestamp)}</span></div>
              </button>
            ))}
          </div>
        </Card>
      </div>
    </div>
  )
}

function ReplayExplorer({ datasetId }: { datasetId: number }) {
  const params = new URLSearchParams(window.location.search)
  const [mode, setMode] = useState<'account' | 'investigation'>(params.get('investigation') ? 'investigation' : 'account')
  const [account, setAccount] = useState(params.get('account') ?? '')
  const [inv, setInv] = useState(params.get('investigation') ?? '')
  const [f, setF] = useState({ date_from: '', date_to: '', channel: '', hops: '2' })
  const [go, setGo] = useState(!!(params.get('account') || params.get('investigation')))
  const [key, setKey] = useState(0)
  const q = new URLSearchParams()
  if (mode === 'investigation') q.set('investigation_id', inv)
  else { q.set('dataset_id', String(datasetId)); q.set('account', account); q.set('hops', f.hops) }
  if (f.date_from) q.set('date_from', new Date(f.date_from).toISOString())
  if (f.date_to) q.set('date_to', new Date(f.date_to + 'T23:59:59').toISOString())
  if (f.channel) q.set('channel', f.channel)
  const { data, error, isFetching } = useQuery({ queryKey: ['replay', q.toString(), key], queryFn: () => api<ReplayResp>(`/api/replay?${q}`), enabled: go })
  return (
    <div className="space-y-3">
      <Card>
        <CardContent className="flex flex-wrap items-center gap-2">
          <Select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}><option value="account">Account + onward money flow</option><option value="investigation">Investigation</option></Select>
          {mode === 'account' ? (
            <>
              <Input className="w-40" placeholder="Account ID" value={account} onChange={(e) => setAccount(e.target.value)} />
              <Select value={f.hops} onChange={(e) => setF({ ...f, hops: e.target.value })}><option value="0">Own transactions only</option><option value="2">+ onward 2 hops</option><option value="4">+ onward 4 hops</option></Select>
            </>
          ) : <Input className="w-32" placeholder="Investigation #" value={inv} onChange={(e) => setInv(e.target.value)} />}
          <Input type="date" className="w-36" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} title="From" />
          <Input type="date" className="w-36" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} title="To" />
          <Select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}><option value="">Any channel</option>{(data?.channels ?? ['UPI', 'IMPS', 'NEFT', 'RTGS']).map((c) => <option key={c}>{c}</option>)}</Select>
          <Button onClick={() => { setGo(true); setKey((k) => k + 1) }} disabled={mode === 'account' ? !account : !inv}>Load replay</Button>
          {isFetching && <span className="text-xs text-muted">Loading…</span>}
        </CardContent>
      </Card>
      <ErrorNote error={error} />
      {data && (data.events.length ? <Player key={`${q}-${key}`} data={data} /> : <Card><Empty>No transactions for this selection.</Empty></Card>)}
      {!go && <Card><Empty>Choose an account or investigation to replay its money movement chronologically.</Empty></Card>}
    </div>
  )
}

export function ReplayPage() {
  return <div><PageHeader title="Transaction Story Replay" icon={PlayCircle} /><RequireDataset>{(id) => <ReplayExplorer key={id} datasetId={id} />}</RequireDataset></div>
}
