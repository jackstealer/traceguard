import { describe, expect, it } from 'vitest'
import { useTheme } from './theme'

describe('theme store', () => {
  it('defaults to dark and toggles the html class', () => {
    expect(useTheme.getState().theme).toBe('dark')
    useTheme.getState().toggle()
    expect(useTheme.getState().theme).toBe('light')
    expect(document.documentElement.classList.contains('dark')).toBe(false)
    useTheme.getState().toggle()
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })
})
