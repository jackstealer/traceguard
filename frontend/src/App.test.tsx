import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import App from './App'
import { stageMix } from './graph/FlowScene'

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ needs_setup: false, signup: true, enabled: false }), { headers: { 'Content-Type': 'application/json' } })))
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const open = (path: string) => render(
  <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
  </QueryClientProvider>,
)

test('signed-out visitors get the welcome page only at the root', async () => {
  open('/')
  expect(await screen.findByRole('heading', { level: 1, name: 'See where the money really goes' })).toBeInTheDocument()
  expect(screen.queryByLabelText('Password')).toBeNull()
})

test.each(['/signin', '/alerts', '/#sso=one-time', '/#sso_error=denied'])('%s goes straight to the sign-in form', async (path) => {
  open(path)
  expect(await screen.findByLabelText('Password')).toBeInTheDocument()
})

test('new users can ask for an account and are told to wait for approval', async () => {
  open('/signup')
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'new.person' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'long-enough-pw' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Request account' }))
  expect(await screen.findByRole('heading', { name: 'Request sent' })).toBeInTheDocument()
  expect(fetch).toHaveBeenCalledWith('/api/auth/signup', expect.objectContaining({ method: 'POST' }))
  fireEvent.click(screen.getByRole('button', { name: 'Back to sign in' }))
  expect(await screen.findByRole('heading', { name: 'Welcome back' })).toBeInTheDocument()
})

test('the sign-in form sends whether the visitor chose admin or user', async () => {
  open('/signin')
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'boss' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'long-enough-pw' } })
  fireEvent.click(await screen.findByRole('radio', { name: 'Admin' }))
  fireEvent.click(screen.getByRole('button', { name: 'Sign in as admin' }))
  await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/auth/login', expect.objectContaining({ body: expect.stringContaining('"login_as":"admin"') })))
})

test('scroll stages rest at each end and stay in range', () => {
  expect(stageMix(0)).toEqual({ from: 0, to: 1, mix: 0 })
  expect(stageMix(1.5).mix).toBeCloseTo(0.5)
  expect(stageMix(3)).toEqual({ from: 2, to: 3, mix: 1 })
  expect(stageMix(-4).from).toBe(0)
  expect(stageMix(99).to).toBe(3)
})
