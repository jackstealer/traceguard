import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import App from './App'
import { stageMix } from './graph/FlowScene'

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ needs_setup: false, enabled: false }), { headers: { 'Content-Type': 'application/json' } })))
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

test('scroll stages rest at each end and stay in range', () => {
  expect(stageMix(0)).toEqual({ from: 0, to: 1, mix: 0 })
  expect(stageMix(1.5).mix).toBeCloseTo(0.5)
  expect(stageMix(3)).toEqual({ from: 2, to: 3, mix: 1 })
  expect(stageMix(-4).from).toBe(0)
  expect(stageMix(99).to).toBe(3)
})
