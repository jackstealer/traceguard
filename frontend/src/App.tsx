import type { ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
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
import { WelcomePage } from '@/pages/WelcomePage'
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
  const { pathname, hash } = useLocation()
  // Single sign-on returns to /#sso=..., which the sign-in page has to handle.
  if (!token) return pathname === '/' && !hash.startsWith('#sso') ? <WelcomePage /> : <LoginPage />

  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<OverviewPage />} />
        {Object.entries(PAGES).map(([path, el]) => <Route key={path} path={path} element={el} />)}
        <Route path="signin" element={<Navigate to="/" replace />} />
        <Route path="signup" element={<Navigate to="/" replace />} />
        <Route path="*" element={<p className="text-muted">Page not found.</p>} />
      </Route>
    </Routes>
  )
}
