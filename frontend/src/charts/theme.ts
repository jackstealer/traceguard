import { useTheme } from '@/stores/theme'

/** Chart colours from the active theme; a hook so charts re-render when the theme changes. */
export function useChartTheme() {
  const dark = useTheme((s) => s.theme === 'dark')
  return {
    grid: dark ? '#1f2e4a' : '#e2e8f0',
    tick: { fill: dark ? '#8796b0' : '#5b6b82', fontSize: 11 },
    tooltip: { background: dark ? '#0f1a2d' : '#ffffff', border: `1px solid ${dark ? '#1f2e4a' : '#dde3ec'}`, fontSize: 12, color: dark ? '#e3e9f3' : '#0f1a2d' },
    series: dark ? ['#4f8ff7', '#f59e0b', '#34d399', '#a78bfa', '#f87171', '#22d3ee'] : ['#2563eb', '#d97706', '#059669', '#7c3aed', '#dc2626', '#0891b2'],
  }
}
