export interface Dataset {
  id: number
  name: string
  description: string
  source_type: 'upload' | 'synthetic' | 'amlsim'
  status: string
  version: number
  transaction_count: number
  account_count: number
  first_transaction: string | null
  last_transaction: string | null
  retention_days: number | null
  created_at: string
  simulation_experiment_id: number | null
}

export interface Tx {
  id: number
  transaction_id: string
  dataset_id: number
  source_record_id: string | null
  from_account_id: number
  from_account: string
  to_account_id: number
  to_account: string
  timestamp: string
  source_timezone: string | null
  amount: string
  currency: string
  transaction_type: string | null
  channel: string | null
  status: string
  reference: string | null
}

export interface Page<T> { total: number; page: number; page_size: number; items: T[] }
