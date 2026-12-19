import { useMutation, useQuery } from '@tanstack/react-query'
import { ShieldCheck, UserCog, UserRound } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { FlowBackground } from '@/graph/FlowBackground'
import { api, post, type ApiError } from '@/lib/api'
import { useAuth, type User } from '@/stores/auth'

interface TokenOut { access_token: string | null; user: User | null; mfa_required?: boolean; mfa_token?: string | null }

interface SsoConfig { enabled: boolean; label: string; google: boolean; signup: boolean; role: string; approval: boolean }

function GoogleIcon() {
  return (
    <svg viewBox="0 0 48 48" className="h-4 w-4" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24s.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  )
}

const firstStage = () => 0

export function LoginPage() {
  const login = useAuth((s) => s.login)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [mfaToken, setMfaToken] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const [creating, setCreating] = useState(useLocation().pathname === '/signup')
  const [loginAs, setLoginAs] = useState<'user' | 'admin'>('user')
  const [showPassword, setShowPassword] = useState(false)
  const [requested, setRequested] = useState(false)
  const setup = useQuery({
    queryKey: ['bootstrap'],
    queryFn: () => api<{ needs_setup: boolean; signup: boolean }>('/api/auth/bootstrap-status'),
  })
  const needsSetup = setup.data?.needs_setup ?? false
  const sso = useQuery({ queryKey: ['sso-config'], queryFn: () => api<SsoConfig>('/api/auth/oidc/config') })
  const google = !needsSetup && !!sso.data?.enabled && sso.data.google
  const passwordSignUp = !needsSetup && !!setup.data?.signup
  const canSignUp = passwordSignUp || (google && !!sso.data?.signup)
  const signingUp = creating && canSignUp
  const newPassword = needsSetup || signingUp
  const saml = useQuery({ queryKey: ['saml-config'], queryFn: () => api<{ enabled: boolean; label: string }>('/api/auth/saml/config') })
  const [ssoError, setSsoError] = useState<string | null>(null)
  // The SSO callback lands on /#sso=<one-time token> (or #sso_error=...); swap it for a session.
  useEffect(() => {
    const h = new URLSearchParams(window.location.hash.slice(1))
    const t = h.get('sso'), err = h.get('sso_error')
    if (!t && !err) return
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
    if (err) { setSsoError(err); return }
    post<TokenOut>('/api/auth/oidc/exchange', { token: t }).then((r) => {
      if (r.mfa_required && r.mfa_token) setMfaToken(r.mfa_token)
      else if (r.access_token && r.user) login(r.access_token, r.user)
    })
      .catch((e: ApiError) => setSsoError(e.message))
  }, [login])

  const finish = (r: TokenOut) => {
    if (r.mfa_required && r.mfa_token) { setMfaToken(r.mfa_token); return }
    if (r.access_token && r.user) login(r.access_token, r.user)
  }
  const submit = useMutation({
    mutationFn: async () => {
      if (mfaToken) return post<TokenOut>('/api/auth/login/mfa', { mfa_token: mfaToken, code })
      if (signingUp) {
        await post('/api/auth/signup', { username, password })
        return null
      }
      if (needsSetup) await post('/api/auth/register', { username, password })
      return post<TokenOut>('/api/auth/login', { username, password, ...(!needsSetup && { login_as: loginAs }) })
    },
    onSuccess: (r) => {
      if (r) { finish(r); return }
      setPassword('')
      setRequested(true)
    },
    onError: (e: ApiError) => { if (mfaToken && e.message.includes('expired')) { setMfaToken(null); setCode('') } },
  })

  const switchTo = (create: boolean) => { setCreating(create); setRequested(false); setSsoError(null); submit.reset() }
  const heading = mfaToken ? 'Enter your code' : requested ? 'Request sent' : needsSetup ? 'Set up TraceGuard' : signingUp ? 'Create your account' : 'Welcome back'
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

  const signUpNote = [
    (passwordSignUp || sso.data?.approval) && 'An administrator approves each new account before its first sign-in.',
    passwordSignUp || sso.data?.role === 'viewer'
      ? 'New accounts are read-only until an administrator gives you more access.'
      : `New accounts start with the ${sso.data?.role} role.`,
    google && 'If your Google email matches an existing account, you are signed in to that account.',
  ].filter(Boolean).join(' ')

  return (
    <div className="flex min-h-full flex-col items-center justify-center gap-5 p-6">
      <FlowBackground stage={firstStage} backdrop />
      <Card className="relative w-full max-w-sm shadow-2xl">
        <CardContent className="space-y-5 p-6">
          <div className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-semibold"><ShieldCheck className="h-5 w-5 text-accent" />TraceGuard</div>
            <h1 className="text-2xl font-semibold tracking-tight">{heading}</h1>
          </div>
          {setup.isError && <p className="text-sm text-danger">Cannot reach the API. Is the backend running?</p>}
          {needsSetup && (
            <p className="rounded-md bg-surface-2 p-3 text-xs text-muted">
              No accounts exist yet. The account you create now becomes the administrator.
            </p>
          )}
          {!mfaToken && canSignUp && !requested && (
            <div role="group" aria-label="Sign in or create an account" className="grid grid-cols-2 gap-1 rounded-md bg-surface-2 p-1 text-sm">
              {[false, true].map((c) => (
                <button key={String(c)} type="button" aria-pressed={creating === c} onClick={() => switchTo(c)}
                  className={`rounded px-3 py-2 focus-visible:outline-2 focus-visible:outline-accent ${creating === c ? 'bg-surface font-medium shadow-sm' : 'text-muted'}`}>
                  {c ? 'Create account' : 'Sign in'}
                </button>
              ))}
            </div>
          )}
          {!mfaToken && google && !requested && (!signingUp || sso.data?.signup) && (
            <Button type="button" variant="outline" className="w-full gap-2" onClick={() => { window.location.href = '/api/auth/oidc/login' }}>
              <GoogleIcon />{signingUp ? 'Sign up with Google' : 'Continue with Google'}
            </Button>
          )}
          {!mfaToken && ssoError && <p className={`text-sm ${ssoError.includes('approval') ? '' : 'text-danger'}`} role="alert">{ssoError}</p>}
          {!mfaToken && google && !requested && (signingUp ? passwordSignUp && sso.data?.signup : true) && <div className="text-center text-[11px] text-muted">or</div>}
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
          ) : requested ? (
            <div className="space-y-4 text-sm" role="status">
              <p>An administrator has to approve <strong className="break-words">{username}</strong> before you can sign in. Tell them you have asked for an account, then sign in here with the password you chose.</p>
              <Button type="button" className="w-full" onClick={() => switchTo(false)}>Back to sign in</Button>
            </div>
          ) : signingUp && !passwordSignUp ? (
            <p className="text-xs text-muted">{signUpNote}</p>
          ) : (
          <form onSubmit={onSubmit} className="space-y-3">
            {!newPassword && (
              <fieldset className="grid grid-cols-2 gap-2">
                <legend className="mb-1 text-xs text-muted">Sign in as</legend>
                {([['user', 'User', 'Review and investigate', UserRound], ['admin', 'Admin', 'Manage people and settings', UserCog]] as const).map(([value, title, hint, Icon]) => (
                  <label key={value} className="cursor-pointer rounded-md border border-border p-3 has-checked:border-accent has-checked:bg-surface-2 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent">
                    <input type="radio" name="login-as" value={value} checked={loginAs === value} aria-label={title}
                      onChange={() => { setLoginAs(value); submit.reset() }} className="sr-only" />
                    <span className="flex items-center gap-2 text-sm font-medium"><Icon className="h-4 w-4 text-accent" aria-hidden="true" />{title}</span>
                    <span className="mt-1 block text-xs text-muted">{hint}</span>
                  </label>
                ))}
              </fieldset>
            )}
            <label className="block space-y-1">
              <span className="text-xs text-muted">Username</span>
              <Input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
            </label>
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <label htmlFor="password" className="text-xs text-muted">Password</label>
                <button type="button" aria-pressed={showPassword} onClick={() => setShowPassword(!showPassword)}
                  className="text-xs text-accent underline-offset-4 hover:underline">{showPassword ? 'Hide' : 'Show'} password</button>
              </div>
              <Input id="password" type={showPassword ? 'text' : 'password'} value={password} onChange={(e) => setPassword(e.target.value)}
                autoComplete={newPassword ? 'new-password' : 'current-password'} minLength={newPassword ? 10 : undefined} required />
            </div>
            {newPassword && <p className="text-xs text-muted">{FIELD_HINT.username} {FIELD_HINT.password}</p>}
            {errorText && <p className="text-sm text-danger" role="alert">{errorText}</p>}
            <Button type="submit" className="w-full" disabled={submit.isPending || setup.isLoading}>
              {needsSetup ? 'Create admin account' : signingUp ? 'Request account' : `Sign in as ${loginAs}`}
            </Button>
            {signingUp && <p className="text-xs text-muted">{signUpNote}</p>}
            {!newPassword && <p className="text-xs text-muted">Forgot your password? Ask your administrator to reset it.</p>}
            {!newPassword && ((sso.data?.enabled && !google) || saml.data?.enabled) && <div className="text-center text-[11px] text-muted">or</div>}
            {!newPassword && sso.data?.enabled && !google && <Button type="button" variant="outline" className="w-full" onClick={() => { window.location.href = '/api/auth/oidc/login' }}>{sso.data.label}</Button>}
            {!newPassword && saml.data?.enabled && <Button type="button" variant="outline" className="w-full" onClick={() => { window.location.href = '/api/auth/saml/login' }}>{saml.data.label}</Button>}
          </form>
          )}
        </CardContent>
      </Card>
      <Link to="/" className="relative rounded-full bg-[#050b18]/85 px-4 py-2 text-sm text-[#b4c1d8] underline underline-offset-4 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-accent">What is TraceGuard?</Link>
    </div>
  )
}
