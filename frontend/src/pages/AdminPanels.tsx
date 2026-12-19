import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Badge, Empty, ErrorNote, Select, Table } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api, ApiError, post } from '@/lib/api'
import { fmtDate } from '@/lib/format'
import { useAuth, type User } from '@/stores/auth'

const ROLES = ['investigator', 'reviewer', 'viewer', 'admin']

/** Change your own password and manage two-factor authentication. */
export function AccountPanel() {
  const qc = useQueryClient()
  const { token, login } = useAuth()
  const me = useQuery({ queryKey: ['me'], queryFn: () => api<User & { mfa_enabled: boolean; last_login_at: string | null }>('/api/auth/me') })
  const [pw, setPw] = useState({ current_password: '', new_password: '', confirm: '' })
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null)
  const [code, setCode] = useState('')
  const change = useMutation({
    mutationFn: () => {
      if (pw.new_password !== pw.confirm) throw new ApiError(400, 'mismatch', 'New passwords do not match')
      return post<{ access_token: string }>('/api/auth/password', { current_password: pw.current_password, new_password: pw.new_password })
    },
    // Other sessions are signed out; keep this one with the fresh token.
    onSuccess: (r) => { if (me.data && token) login(r.access_token, me.data); setPw({ current_password: '', new_password: '', confirm: '' }) },
  })
  const start = useMutation({ mutationFn: () => post<{ secret: string; otpauth_uri: string }>('/api/auth/mfa/setup', {}), onSuccess: setSetup })
  const confirm = useMutation({ mutationFn: () => post('/api/auth/mfa/confirm', { code }), onSuccess: () => { setSetup(null); setCode(''); qc.invalidateQueries({ queryKey: ['me'] }) } })
  const disable = useMutation({ mutationFn: () => post('/api/auth/mfa/disable', { code }), onSuccess: () => { setCode(''); qc.invalidateQueries({ queryKey: ['me'] }) } })
  return (
    <Card><CardHeader><CardTitle>My account</CardTitle></CardHeader><CardContent className="space-y-4 text-xs">
      <div className="text-muted">Signed in as <b className="text-fg">{me.data?.username}</b> ({me.data?.role}) · last sign-in {fmtDate(me.data?.last_login_at ?? null)}</div>
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); change.mutate() }}>
        <h4 className="text-sm font-semibold">Change password</h4>
        <div className="flex flex-wrap gap-2">
          <Input className="w-44" type="password" autoComplete="current-password" placeholder="Current password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} required />
          <Input className="w-44" type="password" autoComplete="new-password" placeholder="New password (10–72)" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} required minLength={10} />
          <Input className="w-44" type="password" autoComplete="new-password" placeholder="Repeat new password" value={pw.confirm} onChange={(e) => setPw({ ...pw, confirm: e.target.value })} required />
          <Button size="sm" type="submit" disabled={change.isPending}>Update password</Button>
        </div>
        {change.isSuccess && <p className="text-ok" role="status">Password changed. Other sessions were signed out.</p>}
        <ErrorNote error={change.error} />
      </form>
      <div className="space-y-2">
        <h4 className="text-sm font-semibold">Two-factor authentication {me.data?.mfa_enabled ? <Badge tone="accent">on</Badge> : <Badge tone="warn">off</Badge>}</h4>
        {!me.data?.mfa_enabled && !setup && <Button size="sm" variant="outline" onClick={() => start.mutate()}>Set up authenticator app</Button>}
        {setup && (
          <div className="space-y-2 rounded border border-border p-2">
            <p>Add this key to Google Authenticator, Microsoft Authenticator, 1Password or similar (choose “enter a setup key”, time-based):</p>
            <code className="block break-all rounded bg-surface-2 p-2 font-mono text-sm tracking-wider">{setup.secret.match(/.{1,4}/g)?.join(' ')}</code>
            <details><summary className="cursor-pointer text-muted">Setup link (otpauth URI)</summary><code className="break-all">{setup.otpauth_uri}</code></details>
            <div className="flex gap-2"><Input className="w-32" inputMode="numeric" placeholder="6-digit code" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />
              <Button size="sm" onClick={() => confirm.mutate()} disabled={code.length !== 6}>Confirm and turn on</Button></div>
          </div>
        )}
        {me.data?.mfa_enabled && (
          <div className="flex gap-2"><Input className="w-32" inputMode="numeric" placeholder="current code" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />
            <Button size="sm" variant="outline" onClick={() => disable.mutate()} disabled={code.length !== 6}>Turn off</Button></div>
        )}
        <ErrorNote error={start.error ?? confirm.error ?? disable.error} />
      </div>
    </CardContent></Card>
  )
}

interface AdminUser { id: number; username: string; role: string; is_active: boolean; email?: string | null; mfa_enabled?: boolean; last_login_at?: string | null; locked_until?: string | null; pending?: boolean }

/** Admins: create users, change roles, deactivate, reset passwords and MFA. Everyone else sees the list. */
export function UserAdmin({ admin }: { admin: boolean }) {
  const qc = useQueryClient()
  const users = useQuery({ queryKey: ['users'], queryFn: () => api<AdminUser[]>('/api/users') })
  const [nu, setNu] = useState({ username: '', password: '', role: 'investigator' })
  const [reset, setReset] = useState<{ id: number; pw: string } | null>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['users'] })
  const addUser = useMutation({ mutationFn: () => post('/api/auth/register', nu), onSuccess: () => { setNu({ username: '', password: '', role: 'investigator' }); refresh() } })
  const patch = useMutation({ mutationFn: ({ id, body }: { id: number; body: Record<string, unknown> }) => api(`/api/users/${id}`, { method: 'PATCH', body: JSON.stringify(body) }), onSuccess: refresh })
  const resetPw = useMutation({ mutationFn: () => post(`/api/users/${reset!.id}/reset-password`, { new_password: reset!.pw }), onSuccess: () => { setReset(null); refresh() } })
  const resetMfa = useMutation({ mutationFn: (id: number) => post(`/api/users/${id}/reset-mfa`, {}), onSuccess: refresh })
  const decline = useMutation({ mutationFn: (id: number) => api(`/api/users/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  const locked = (u: AdminUser) => !!u.locked_until && new Date(u.locked_until) > new Date()
  return (
    <Card><CardHeader><CardTitle>Users &amp; roles</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
      <div className="overflow-auto"><Table head={admin ? ['User', 'Role', 'Status', 'MFA', 'Last sign-in', ''] : ['User', 'Role', 'Active']}>
        {users.data && [...users.data].sort((a, b) => Number(!!b.pending) - Number(!!a.pending)).map((u) => admin ? (
          <tr key={u.id}>
            <td className="px-2 py-1">{u.username}{u.email && <div className="text-muted">{u.email}</div>}</td>
            <td className="px-2 py-1"><Select value={u.role} aria-label={`Role of ${u.username}`} onChange={(e) => patch.mutate({ id: u.id, body: { role: e.target.value } })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</Select></td>
            <td className="px-2 py-1">{u.is_active ? (locked(u) ? <Badge tone="warn">locked</Badge> : 'active') : u.pending ? <Badge tone="warn">waiting for approval</Badge> : <Badge tone="danger">disabled</Badge>}</td>
            <td className="px-2 py-1">{u.mfa_enabled ? 'on' : 'off'}</td>
            <td className="px-2 py-1 whitespace-nowrap">{fmtDate(u.last_login_at ?? null)}</td>
            <td className="px-2 py-1 whitespace-nowrap space-x-1">
              <Button size="sm" variant="ghost" onClick={() => patch.mutate({ id: u.id, body: { is_active: !u.is_active } })}>{u.is_active ? 'Disable' : u.pending ? 'Approve' : 'Enable'}</Button>
              {u.pending && !u.email && <Button size="sm" variant="ghost" onClick={() => decline.mutate(u.id)}>Decline</Button>}
              {u.is_active && locked(u) && <Button size="sm" variant="ghost" onClick={() => patch.mutate({ id: u.id, body: { is_active: true } })}>Unlock</Button>}
              <Button size="sm" variant="ghost" onClick={() => setReset({ id: u.id, pw: '' })}>Reset password</Button>
              {u.mfa_enabled && <Button size="sm" variant="ghost" onClick={() => resetMfa.mutate(u.id)}>Reset MFA</Button>}
            </td>
          </tr>
        ) : <tr key={u.id}><td className="px-2 py-1">{u.username}</td><td className="px-2 py-1">{u.role}</td><td className="px-2 py-1">{u.is_active ? 'yes' : 'no'}</td></tr>)}
      </Table></div>
      <ErrorNote error={patch.error ?? decline.error ?? resetMfa.error} />
      {reset && <form className="flex flex-wrap items-center gap-2 rounded border border-border p-2" onSubmit={(e) => { e.preventDefault(); resetPw.mutate() }}>
        New password for {users.data?.find((u) => u.id === reset.id)?.username}:
        <Input className="w-44" type="password" autoComplete="new-password" placeholder="10–72 characters" value={reset.pw} onChange={(e) => setReset({ ...reset, pw: e.target.value })} />
        <Button size="sm" type="submit" disabled={reset.pw.length < 10}>Set password</Button><Button size="sm" variant="ghost" type="button" onClick={() => setReset(null)}>Cancel</Button>
        <ErrorNote error={resetPw.error} />
      </form>}
      <p className="text-muted">admin: everything · investigator: import, detect, manage investigations · reviewer: review alerts, feedback, conclusions · viewer: read-only. Role changes and disabling sign the user out at once.</p>
      {admin && <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); addUser.mutate() }}>
        <Input className="w-32" placeholder="username" value={nu.username} onChange={(e) => setNu({ ...nu, username: e.target.value })} />
        <Input className="w-40" type="password" autoComplete="new-password" placeholder="password (10–72)" value={nu.password} onChange={(e) => setNu({ ...nu, password: e.target.value })} />
        <Select value={nu.role} onChange={(e) => setNu({ ...nu, role: e.target.value })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</Select>
        <Button size="sm" type="submit">Add user</Button><ErrorNote error={addUser.error} />
      </form>}
    </CardContent></Card>
  )
}

interface Entry { id: number; list_name: string; identifier: string; reason: string; active: boolean; created_at: string }

/** Screening lists. Matching accounts become high-priority alerts on the next detection run. */
export function WatchlistPanel({ canEdit, admin }: { canEdit: boolean; admin: boolean }) {
  const qc = useQueryClient()
  const [q, setQ] = useState('')
  const [ne, setNe] = useState({ list_name: 'internal', identifier: '', reason: '' })
  const [file, setFile] = useState<File | null>(null)
  const list = useQuery({ queryKey: ['watchlists', q], queryFn: () => api<{ lists: string[]; items: Entry[] }>(`/api/watchlists${q ? `?q=${encodeURIComponent(q)}` : ''}`) })
  const refresh = () => qc.invalidateQueries({ queryKey: ['watchlists'] })
  const add = useMutation({ mutationFn: () => post('/api/watchlists', ne), onSuccess: () => { setNe({ ...ne, identifier: '', reason: '' }); refresh() } })
  const upload = useMutation({
    mutationFn: () => { const fd = new FormData(); fd.set('file', file!); fd.set('list_name', ne.list_name); return api<{ added: number; skipped: number }>('/api/watchlists/upload', { method: 'POST', body: fd }) },
    onSuccess: () => { setFile(null); refresh() },
  })
  const toggle = useMutation({ mutationFn: (e: Entry) => api(`/api/watchlists/${e.id}`, { method: 'PATCH', body: JSON.stringify({ active: !e.active }) }), onSuccess: refresh })
  const del = useMutation({ mutationFn: (id: number) => api(`/api/watchlists/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  return (
    <Card><CardHeader><CardTitle>Watchlists &amp; screening</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
      <p className="text-muted">Account identifiers to screen (sanctions, internal blocklist, law-enforcement requests). Every detection run checks all datasets' accounts against active entries; a match becomes a high-priority alert. Matching is exact on the identifier, so confirm identity before acting.</p>
      {canEdit && <>
        <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate() }}>
          <Input className="w-28" placeholder="list name" value={ne.list_name} onChange={(e) => setNe({ ...ne, list_name: e.target.value })} required />
          <Input className="w-40" placeholder="account identifier" value={ne.identifier} onChange={(e) => setNe({ ...ne, identifier: e.target.value })} required />
          <Input className="w-48" placeholder="reason (optional)" value={ne.reason} onChange={(e) => setNe({ ...ne, reason: e.target.value })} />
          <Button size="sm" type="submit">Add</Button>
        </form>
        <div className="flex flex-wrap items-center gap-2">
          <input type="file" accept=".csv,text/csv" aria-label="Watchlist CSV" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <Button size="sm" variant="outline" disabled={!file || upload.isPending} onClick={() => upload.mutate()}>Upload CSV to “{ne.list_name}”</Button>
          <span className="text-muted">CSV with an <code>identifier</code> column (optional <code>reason</code>), max 10 MB.</span>
          {upload.data && <span className="text-ok">Added {upload.data.added}, skipped {upload.data.skipped}.</span>}
        </div>
        <ErrorNote error={add.error ?? upload.error ?? toggle.error ?? del.error} />
      </>}
      <Input className="w-56" placeholder="Search identifiers" value={q} onChange={(e) => setQ(e.target.value)} />
      <ErrorNote error={list.error} />
      {!list.data?.items.length ? <Empty>No watchlist entries.</Empty> : (
        <div className="max-h-64 overflow-auto"><Table head={['List', 'Identifier', 'Reason', 'Status', '']}>
          {list.data.items.map((e) => <tr key={e.id}>
            <td className="px-2 py-1">{e.list_name}</td><td className="px-2 py-1 font-mono">{e.identifier}</td><td className="px-2 py-1 text-muted">{e.reason || '—'}</td>
            <td className="px-2 py-1">{e.active ? 'active' : <Badge>inactive</Badge>}</td>
            <td className="px-2 py-1 whitespace-nowrap">{canEdit && <Button size="sm" variant="ghost" onClick={() => toggle.mutate(e)}>{e.active ? 'Deactivate' : 'Activate'}</Button>}
              {admin && <Button size="sm" variant="ghost" onClick={() => del.mutate(e.id)}>Delete</Button>}</td>
          </tr>)}
        </Table></div>
      )}
    </CardContent></Card>
  )
}

/** Admin: download the full audit trail as CSV. */
export function AuditExport() {
  const token = useAuth((s) => s.token)
  const [err, setErr] = useState<Error | null>(null)
  const download = async () => {
    setErr(null)
    const res = await fetch('/api/audit/export.csv', { headers: { Authorization: `Bearer ${token}` } })
    if (!res.ok) { setErr(new Error(`Export failed (${res.status})`)); return }
    const url = URL.createObjectURL(await res.blob())
    const a = Object.assign(document.createElement('a'), { href: url, download: `traceguard-audit-${new Date().toISOString().slice(0, 10)}.csv` })
    a.click()
    URL.revokeObjectURL(url)
  }
  return (
    <Card><CardHeader><CardTitle>Audit trail</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
      <p className="text-muted">Every sign-in, import, rule change, alert decision and export is recorded. Download it for auditors or your SIEM.</p>
      <Button size="sm" variant="outline" onClick={download}>Download audit log (CSV)</Button>
      <ErrorNote error={err} />
    </CardContent></Card>
  )
}

/** Toggle automatic detection after each import for the selected dataset. */
export function DatasetAutomation({ datasetId, canEdit }: { datasetId: number | null; canEdit: boolean }) {
  const qc = useQueryClient()
  const ds = useQuery({ queryKey: ['dataset', datasetId], enabled: !!datasetId, queryFn: () => api<{ id: number; name: string; auto_detect: boolean; team_id: number | null }>(`/api/datasets/${datasetId}`) })
  const teams = useQuery({ queryKey: ['teams'], queryFn: () => api<Team[]>('/api/teams') })
  const save = useMutation({ mutationFn: (body: Record<string, unknown>) => api(`/api/datasets/${datasetId}`, { method: 'PATCH', body: JSON.stringify(body) }), onSuccess: () => { qc.invalidateQueries({ queryKey: ['dataset', datasetId] }); qc.invalidateQueries({ queryKey: ['teams'] }) } })
  if (!datasetId || !ds.data) return null
  return (
    <Card><CardHeader><CardTitle>Automation</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
      <label className="flex items-center gap-2"><input type="checkbox" disabled={!canEdit} checked={ds.data.auto_detect} onChange={(e) => save.mutate({ auto_detect: e.target.checked })} />
        Run detection automatically after each import into “{ds.data.name}”</label>
      {(teams.data?.length ?? 0) > 0 && <label className="flex items-center gap-2">Visible to
        <Select aria-label="Dataset team" disabled={!canEdit} value={ds.data.team_id ?? ''} onChange={(e) => save.mutate({ team_id: e.target.value ? Number(e.target.value) : null })}>
          <option value="">everyone</option>{teams.data?.map((t) => <option key={t.id} value={t.id}>team {t.name} only</option>)}
        </Select></label>}
      <ErrorNote error={save.error} />
    </CardContent></Card>
  )
}

interface Team { id: number; name: string; description: string; members: { id: number; username: string }[]; datasets: number }

/** Teams restrict who can see a dataset. Datasets without a team are visible to everyone. */
export function TeamsPanel() {
  const qc = useQueryClient()
  const teams = useQuery({ queryKey: ['teams'], queryFn: () => api<Team[]>('/api/teams') })
  const users = useQuery({ queryKey: ['users'], queryFn: () => api<AdminUser[]>('/api/users') })
  const [name, setName] = useState('')
  const refresh = () => qc.invalidateQueries({ queryKey: ['teams'] })
  const create = useMutation({ mutationFn: () => post('/api/teams', { name }), onSuccess: () => { setName(''); refresh() } })
  const setMembers = useMutation({ mutationFn: ({ id, ids }: { id: number; ids: number[] }) => api(`/api/teams/${id}/members`, { method: 'PUT', body: JSON.stringify({ user_ids: ids }) }), onSuccess: refresh })
  const remove = useMutation({ mutationFn: (id: number) => api(`/api/teams/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  return (
    <Card><CardHeader><CardTitle>Teams &amp; data access</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
      <p className="text-muted">A dataset assigned to a team is visible only to its members and admins. Unassigned datasets are visible to everyone.</p>
      {teams.data?.length ? teams.data.map((t) => (
        <div key={t.id} className="rounded border border-border p-2 space-y-1">
          <div className="flex items-center justify-between"><b>{t.name}</b><span className="text-muted">{t.datasets} dataset(s)</span></div>
          <div className="flex flex-wrap gap-2">
            {users.data?.map((u) => {
              const on = t.members.some((m) => m.id === u.id)
              return <label key={u.id} className="flex items-center gap-1"><input type="checkbox" checked={on} aria-label={`${u.username} in ${t.name}`}
                onChange={() => setMembers.mutate({ id: t.id, ids: on ? t.members.filter((m) => m.id !== u.id).map((m) => m.id) : [...t.members.map((m) => m.id), u.id] })} />{u.username}</label>
            })}
          </div>
          {t.datasets === 0 && <Button size="sm" variant="ghost" onClick={() => remove.mutate(t.id)}>Delete team</Button>}
        </div>
      )) : <Empty>No teams yet: every dataset is visible to every user.</Empty>}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
        <Input className="w-48" placeholder="new team name" value={name} onChange={(e) => setName(e.target.value)} />
        <Button size="sm" type="submit" disabled={name.trim().length < 2}>Add team</Button>
      </form>
      <ErrorNote error={create.error ?? setMembers.error ?? remove.error} />
    </CardContent></Card>
  )
}

interface Key { id: number; name: string; prefix: string; scopes: string[]; dataset_id: number | null; created_at: string; last_used_at: string | null; revoked_at: string | null }

/** API keys let core banking or a payment switch call POST /api/v1/score in real time. */
export function ApiKeysPanel({ datasetId }: { datasetId: number | null }) {
  const qc = useQueryClient()
  const keys = useQuery({ queryKey: ['api-keys'], queryFn: () => api<Key[]>('/api/api-keys') })
  const [name, setName] = useState('')
  const [scope, setScope] = useState<'score' | 'scim'>('score')
  const [created, setCreated] = useState<string | null>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['api-keys'] })
  const create = useMutation({ mutationFn: () => post<{ key: string }>('/api/api-keys', { name, scopes: [scope], dataset_id: scope === 'score' ? datasetId : null }), onSuccess: (r) => { setCreated(r.key); setName(''); refresh() } })
  const revoke = useMutation({ mutationFn: (id: number) => api(`/api/api-keys/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  return (
    <Card><CardHeader><CardTitle>API keys (real-time scoring and SCIM provisioning)</CardTitle></CardHeader><CardContent className="space-y-2 text-xs">
      <p className="text-muted">Systems send each payment to <code>POST /api/v1/score</code> with header <code>X-API-Key</code> and get an explained risk score back. Scoring keys are bound to the selected dataset. A <b>SCIM</b> key lets your directory (Okta, Entra ID) create, update and deactivate users and teams at <code>{location.origin}/api/scim/v2</code>, sent as a bearer token.</p>
      {created && <div className="rounded border border-warn p-2 space-y-1"><b>Copy this key now; it is not shown again:</b><code className="block break-all select-all">{created}</code>
        <Button size="sm" variant="ghost" onClick={() => setCreated(null)}>Done</Button></div>}
      {keys.data?.length ? <Table head={['Name', 'Key', 'Use', 'Dataset', 'Last used', '']}>
        {keys.data.map((k) => <tr key={k.id}><td className="px-2 py-1">{k.name}</td><td className="px-2 py-1 font-mono">{k.prefix}…</td>
          <td className="px-2 py-1">{(k.scopes ?? []).join(', ')}</td><td className="px-2 py-1">{k.dataset_id ?? 'any'}</td><td className="px-2 py-1">{fmtDate(k.last_used_at)}</td>
          <td className="px-2 py-1">{k.revoked_at ? <Badge tone="danger">revoked</Badge> : <Button size="sm" variant="ghost" onClick={() => revoke.mutate(k.id)}>Revoke</Button>}</td></tr>)}
      </Table> : <Empty>No API keys.</Empty>}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
        <Input className="w-48" placeholder="key name (e.g. core banking)" value={name} onChange={(e) => setName(e.target.value)} />
        <Select aria-label="Key use" value={scope} onChange={(e) => setScope(e.target.value as 'score' | 'scim')}><option value="score">Real-time scoring</option><option value="scim">SCIM provisioning</option></Select>
        <Button size="sm" type="submit" disabled={name.trim().length < 2 || (scope === 'score' && !datasetId)}>Create key</Button>
      </form>
      <ErrorNote error={create.error ?? revoke.error} />
    </CardContent></Card>
  )
}
