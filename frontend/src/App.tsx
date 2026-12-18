import type { ReactNode } from 'react'
import { Route, Routes } from 'react-router'
import { AppLayout } from '@/layouts/AppLayout'
import { AccountsPage } from '@/pages/AccountsPage'
import { AlertsPage } from '@/pages/AlertsPage'
import { DatasetsPage } from '@/pages/DatasetsPage'
import { InvestigationWorkspace, InvestigationsList } from '@/pages/InvestigationsPage'
import { LoginPage } from '@/pages/LoginPage'
import { NetworkPage } from '@/pages/NetworkPage'
import { OverviewPage } from '@/pages/OverviewPage'
import { QualityPage } from '@/pages/QualityPage'
import { ReplayPage } from '@/pages/ReplayPage'
import { ReportsPage } from '@/pages/ReportsPage'
import { ScenarioLabPage } from '@/pages/ScenarioLabPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { TransactionsPage } from '@/pages/TransactionsPage'
import { useAuth } from '@/stores/auth'

const PAGES: Record<string, ReactNode> = {
  datasets: <DatasetsPage />,
  transactions: <TransactionsPage />,
  network: <NetworkPage />,
  alerts: <AlertsPage />,
  investigations: <InvestigationsList />,
  'investigations/:id': <InvestigationWorkspace />,
  accounts: <AccountsPage />,
  replay: <ReplayPage />,
  lab: <ScenarioLabPage />,
  quality: <QualityPage />,
  reports: <ReportsPage />,
  settings: <SettingsPage />,
}

export default function App() {
  const token = useAuth((s) => s.token)
  if (!token) return <LoginPage />

  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<OverviewPage />} />
        {Object.entries(PAGES).map(([path, el]) => <Route key={path} path={path} element={el} />)}
        <Route path="*" element={<p className="text-muted">Page not found.</p>} />
      </Route>
    </Routes>
  )
}
