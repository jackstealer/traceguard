import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface PrefsState {
  datasetId: number | null
  displayTz: string
  setDataset: (id: number | null) => void
  setDisplayTz: (tz: string) => void
}

/** Active dataset and display timezone. Timestamps are stored in UTC; this only affects display. */
export const usePrefs = create<PrefsState>()(
  persist(
    (set) => ({
      datasetId: null,
      displayTz: 'Asia/Kolkata',
      setDataset: (datasetId) => set({ datasetId }),
      setDisplayTz: (displayTz) => set({ displayTz }),
    }),
    { name: 'tg-prefs' },
  ),
)
