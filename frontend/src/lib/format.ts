import { usePrefs } from '@/stores/prefs'

export function fmtDate(iso: string | null | undefined, withTime = true): string {
  if (!iso) return '—'
  const tz = usePrefs.getState().displayTz
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: tz, year: 'numeric', month: 'short', day: '2-digit',
    ...(withTime ? { hour: '2-digit', minute: '2-digit', hour12: false } : {}),
  }).format(new Date(iso))
}

/** Amounts arrive as decimal strings; Number is only used for display formatting. */
export function fmtMoney(amount: string | number | null | undefined, currency = 'INR'): string {
  if (amount === null || amount === undefined) return '—'
  try {
    return new Intl.NumberFormat('en-IN', { style: 'currency', currency, maximumFractionDigits: 2 }).format(Number(amount))
  } catch {
    return `${amount} ${currency}`
  }
}

export const fmtNum = (n: number | null | undefined) => (n ?? 0).toLocaleString('en-IN')
export const pct = (n: number | null | undefined) => `${(n ?? 0).toFixed(1)}%`
