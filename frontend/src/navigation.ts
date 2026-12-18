import {
  Activity, Bell, Boxes, FlaskConical, FileText, FolderSearch, Gauge, LayoutDashboard,
  ListOrdered, Network, PlayCircle, Settings, UserSearch, type LucideIcon,
} from 'lucide-react'

export interface NavItem {
  path: string
  label: string
  icon: LucideIcon
  /** Development phase that delivers this screen (see docs/development-plan.md). */
  phase: number
  summary: string
}

export const NAV: NavItem[] = [
  { path: '/', label: 'Overview', icon: LayoutDashboard, phase: 2, summary: 'Totals, trends and data-quality status computed from stored data.' },
  { path: '/datasets', label: 'Datasets', icon: Boxes, phase: 2, summary: 'Upload CSV/Parquet, map columns, validate and import transaction data.' },
  { path: '/transactions', label: 'Transaction Explorer', icon: ListOrdered, phase: 2, summary: 'Search, filter and inspect individual normalized transactions.' },
  { path: '/network', label: 'Network Intelligence', icon: Network, phase: 5, summary: 'Interactive transaction graph with filters, neighborhoods and paths.' },
  { path: '/alerts', label: 'Alert Center', icon: Bell, phase: 8, summary: 'Review explainable alerts, their evidence and provide feedback.' },
  { path: '/investigations', label: 'Investigations', icon: FolderSearch, phase: 8, summary: 'Group alerts into cases, take notes and record conclusions.' },
  { path: '/accounts', label: 'Account Intelligence', icon: UserSearch, phase: 12, summary: 'Account profiles with historical behaviour comparison.' },
  { path: '/replay', label: 'Transaction Replay', icon: PlayCircle, phase: 9, summary: 'Replay money movement chronologically across connected accounts.' },
  { path: '/lab', label: 'Scenario Lab', icon: FlaskConical, phase: 10, summary: 'Generate synthetic scenarios and benchmark detection against ground truth.' },
  { path: '/quality', label: 'Detection Quality', icon: Gauge, phase: 12, summary: 'Alert volumes, false-positive feedback rates and data drift.' },
  { path: '/reports', label: 'Reports', icon: FileText, phase: 12, summary: 'Export investigations as PDF, CSV or JSON.' },
  { path: '/settings', label: 'Settings', icon: Settings, phase: 6, summary: 'Detection rules, scoring weights, users and retention.' },
]

export const StatusIcon = Activity
