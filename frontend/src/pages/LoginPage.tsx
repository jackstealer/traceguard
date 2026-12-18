import { useMutation, useQuery } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api, post, type ApiError } from '@/lib/api'
import { useAuth, type User } from '@/stores/auth'

interface TokenOut { access_token: string | null; user: User | null; mfa_required?: boolean; mfa_token?: string | null }

export function LoginPage() {
  const login = useAuth((s) => s.login)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [mfaToken, setMfaToken] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const setup = useQuery({
    queryKey: ['bootstrap'],
    queryFn: () => api<{ needs_setup: boolean }>('/api/auth/bootstrap-status'),
  })
  const needsSetup = setup.data?.needs_setup ?? false
  const sso = useQuery({ queryKey: ['sso-config'], queryFn: () => api<{ enabled: boolean; label: string }>('/api/auth/oidc/config') })
  const saml = useQuery({ queryKey: ['saml-config'], queryFn: () => api<{ enabled: boolean; label: string }>('/api/auth/saml/config') })
  const [ssoError, setSsoError] = useState<string | null>(null)
  // The SSO callback lands on /#sso=<one-time token> (or #sso_error=...); swap it for a session.
  useEffect(() => {
    const h = new URLSearchParams(window.location.hash.slice(1))
    const t = h.get('sso'), err = h.get('sso_error')
    if (!t && !err) return
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
    if (err) { setSsoError(err); return }
    post<TokenOut>('/api/auth/oidc/exchange', { token: t }).then((r) => { if (r.access_token && r.user) login(r.access_token, r.user) })
      .catch((e: ApiError) => setSsoError(e.message))
  }, [login])

  const finish = (r: TokenOut) => {
    if (r.mfa_required && r.mfa_token) { setMfaToken(r.mfa_token); return }
    if (r.access_token && r.user) login(r.access_token, r.user)
  }
  const submit = useMutation({
    mutationFn: async () => {
      if (mfaToken) return post<TokenOut>('/api/auth/login/mfa', { mfa_token: mfaToken, code })
      if (needsSetup) await post('/api/auth/register', { username, password })
      return post<TokenOut>('/api/auth/login', { username, password })
    },
    onSuccess: finish,
    onError: (e: ApiError) => { if (mfaToken && e.message.includes('expired')) { setMfaToken(null); setCode('') } },
  })

  const onSubmit = (e: FormEvent) => { e.preventDefault(); submit.mutate() }
  const error = submit.error as ApiError | null
  // Turn the API's field-level validation details into readable messages.
  const FIELD_HINT: Record<string, string> = {
    username: 'Username must be 3–64 characters: letters, digits and . _ - @ + (no spaces).',
    password: 'Password must be at least 10 characters.',
  }
  const errorText = error?.code === 'validation_error' && Array.isArray(error.details)
    ? [...new Set((error.details as { loc: string[]; msg: string }[]).map((d) =>
        d.msg.includes('72 bytes') || d.msg.includes('spaces') ? d.msg.replace(/^Value error, /, '') : FIELD_HINT[d.loc.at(-1) ?? ''] ?? 'Please check the form.'))].join(' ')
    : error?.message

  return (
    <div className="flex h-full items-center justify-center p-6">
      <Card className="w-full max-w-sm">
        <CardContent className="space-y-5 p-6">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-6 w-6 text-accent" />
            <div>
              <h1 className="text-lg font-semibold tracking-tight">TraceGuard</h1>
              <p className="text-xs text-muted">Financial crime intelligence &amp; investigation</p>
            </div>
          </div>
          {setup.isError && <p className="text-sm text-danger">Cannot reach the API. Is the backend running?</p>}
          {needsSetup && (
            <p className="rounded-md bg-surface-2 p-3 text-xs text-muted">
              No accounts exist yet. The account you create now becomes the administrator.
            </p>
          )}
          {mfaToken ? (
            <form onSubmit={onSubmit} className="space-y-3">
              <label className="block space-y-1">
                <span className="text-xs text-muted">Authentication code from your authenticator app</span>
                <Input value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} inputMode="numeric"
                  autoComplete="one-time-code" autoFocus required placeholder="123456" />
              </label>
              {errorText && <p className="text-sm text-danger" role="alert">{errorText}</p>}
              <Button type="submit" className="w-full" disabled={submit.isPending || code.length !== 6}>Verify</Button>
              <button type="button" className="w-full text-xs text-muted underline" onClick={() => { setMfaToken(null); setCode('') }}>Back</button>
            </form>
          ) : (
          <form onSubmit={onSubmit} className="space-y-3">
            <label className="block space-y-1">
              <span className="text-xs text-muted">Username</span>
              <Input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
            </label>
            <label className="block space-y-1">
              <span className="text-xs text-muted">Password{needsSetup && ' (min. 10 characters)'}</span>
              <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                autoComplete={needsSetup ? 'new-password' : 'current-password'} required />
            </label>
            {needsSetup && <p className="text-[11px] text-muted">{FIELD_HINT.username} {FIELD_HINT.password}</p>}
            {errorText && <p className="text-sm text-danger" role="alert">{errorText}</p>}
            <Button type="submit" className="w-full" disabled={submit.isPending || setup.isLoading}>
              {needsSetup ? 'Create admin account' : 'Sign in'}
            </Button>
            {!needsSetup && (sso.data?.enabled || saml.data?.enabled) && <div className="text-center text-[11px] text-muted">or</div>}
            {!needsSetup && sso.data?.enabled && <Button type="button" variant="outline" className="w-full" onClick={() => { window.location.href = '/api/auth/oidc/login' }}>{sso.data.label}</Button>}
            {!needsSetup && saml.data?.enabled && <Button type="button" variant="outline" className="w-full" onClick={() => { window.location.href = '/api/auth/saml/login' }}>{saml.data.label}</Button>}
            {ssoError && <p className="text-sm text-danger" role="alert">Single sign-on failed: {ssoError}</p>}
          </form>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
