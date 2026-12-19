import { expect, test, type Page } from '@playwright/test'

const USER = 'e2e_admin'
const PASS = 'e2e-admin-password'

// Signing in once and reusing the session keeps the suite under the API's sign-in rate limit.
let session: string | null = null

async function signIn(page: Page) {
  await page.goto('/signin')
  if (session) {
    await page.evaluate((v) => localStorage.setItem('tg-auth', v), session)
    await page.goto('/')
    await expect(page.getByText('Overview').first()).toBeVisible()
    return
  }
  await page.getByLabel('Username').fill(USER)
  await page.locator('input[type=password]').fill(PASS)
  await page.locator('button[type=submit]').click()
  await expect(page.getByText('Overview').first()).toBeVisible()
  session = await page.evaluate(() => localStorage.getItem('tg-auth'))
}

test.describe.serial('TraceGuard end-to-end', () => {
  test('first run shows setup, then empty state', async ({ page }) => {
    await page.goto('/signin')
    await expect(page.getByText('becomes the administrator')).toBeVisible()
    await signIn(page)
    await expect(page.getByText('No datasets imported yet')).toBeVisible()
  })

  test('a new user asks for an account and signs in once an admin approves', async ({ page }) => {
    const form = page.locator('form')
    const fill = async () => {
      await form.getByLabel('Username').fill('new.person')
      await form.locator('#password').fill('new-person-password')
      await form.locator('button[type=submit]').click()
    }
    await page.goto('/signup')
    await fill()
    await expect(page.getByRole('heading', { name: 'Request sent' })).toBeVisible()
    await page.getByRole('button', { name: 'Back to sign in' }).click()
    await fill()
    await expect(page.getByRole('alert')).toContainText('waiting for an administrator')
    await signIn(page)
    await page.goto('/settings')
    await page.getByRole('row', { name: /new\.person/ }).getByRole('button', { name: 'Approve' }).click()
    await expect(page.getByRole('row', { name: /new\.person/ }).getByText('active')).toBeVisible()
    await page.evaluate(() => localStorage.clear())
    await page.goto('/signin')
    await page.getByText('Admin', { exact: true }).click()
    await fill()
    await expect(page.getByRole('alert')).toContainText('not an admin')
    await page.getByText('User', { exact: true }).click()
    await form.locator('button[type=submit]').click()
    await expect(page.getByText('Overview').first()).toBeVisible()
  })

  test('scenario 4: malformed upload is validated and reported', async ({ page }) => {
    await signIn(page)
    await page.goto('/datasets')
    await page.getByPlaceholder('New dataset name').fill('Malformed upload')
    await page.getByRole('button', { name: 'Create & import' }).click()
    const csv = 'txn_id,sender,receiver,timestamp,amount\nT1,A,B,2024-01-01 10:00,100\nT2,A,,2024-01-01 10:00,100\nT3,A,B,not-a-date,100\n'
    await page.locator('input[type=file]').setInputFiles({ name: 'bad.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) })
    await page.getByRole('button', { name: 'Validate' }).click()
    await expect(page.getByText('missing_account_reference: 1')).toBeVisible()
    await expect(page.getByText('invalid_timestamp: 1')).toBeVisible()
    await page.getByRole('button', { name: /Confirm import of 1 rows/ }).click()
    await expect(page.getByText('Import complete.')).toBeVisible()
  })

  test('scenarios 2, 6, 7: generate, detect, explain, feedback, evaluate', async ({ page }) => {
    await signIn(page)
    await page.goto('/lab')
    await page.getByRole('button', { name: 'Generate dataset' }).click()
    await expect(page.getByText(/created and selected/)).toBeVisible({ timeout: 90_000 })
    await page.getByRole('button', { name: 'Run detection + evaluate' }).first().click()
    await expect(page.getByText(/Evaluation — experiment/)).toBeVisible({ timeout: 90_000 })
    await expect(page.getByText('Confusion matrix (accounts, combined alerts)')).toBeVisible()

    await page.goto('/alerts')
    await page.locator('tbody tr').first().click()
    await expect(page.getByText('Why was this flagged?')).toBeVisible()
    await expect(page.getByText('What information is missing')).toBeVisible()
    await page.getByLabel('Feedback').selectOption('false_positive')
    await page.getByPlaceholder('Explanation (required for false positive)').fill('Known family rent collection pattern.')
    await page.getByRole('button', { name: 'Submit feedback' }).click()
    await expect(page.getByText('Known family rent collection pattern.')).toBeVisible()
  })

  test('scenario 5: investigation, replay and report', async ({ page }) => {
    await signIn(page)
    await page.goto('/alerts')
    await page.locator('tbody tr input[type=checkbox]').first().check()
    await page.getByRole('button', { name: /Create investigation from 1/ }).click()
    await expect(page.getByText('Investigation Copilot')).toBeVisible()
    await page.getByRole('button', { name: 'Which transactions triggered this alert?' }).click()
    await expect(page.getByText('mode: retrieval')).toBeVisible()
    await page.getByRole('button', { name: /Analyst notes/ }).click()
    await page.getByPlaceholder('Add a note or observation').fill('Reviewed timeline; funds moved within hours.')
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    await expect(page.getByText('Reviewed timeline; funds moved within hours.')).toBeVisible()

    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'PDF' }).click()
    expect((await download).suggestedFilename()).toMatch(/investigation-\d+-v1\.pdf/)

    await page.getByRole('link', { name: 'Replay', exact: true }).click()
    await expect(page.getByText(/Press play to replay \d+ transactions/)).toBeVisible()
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await expect(page.getByText('Moved so far')).toBeVisible()
    await page.locator('[data-seq="0"]').click()
    await expect(page.getByText('Source record')).toBeVisible()
  })

  test('network graph renders and theme toggles', async ({ page }) => {
    await signIn(page)
    await page.goto('/network')
    await expect(page.getByText('Network structure (whole dataset)')).toBeVisible()
    await expect(page.locator('canvas').first()).toBeVisible()
    const html = page.locator('html')
    const before = await html.getAttribute('class')
    await page.getByRole('button', { name: 'Toggle theme' }).click()
    expect(await html.getAttribute('class')).not.toBe(before)
  })

  test('hardening: watchlist screening, background detection, bulk triage, account panel', async ({ page }) => {
    await signIn(page)
    // Pick an account from the transactions page to put on a watchlist.
    await page.goto('/transactions')
    const account = (await page.locator('tbody tr').first().locator('td.font-mono').nth(1).innerText()).trim()
    await page.goto('/settings')
    await expect(page.getByText('My account')).toBeVisible()
    await page.getByPlaceholder('account identifier').fill(account)
    await page.getByPlaceholder('reason (optional)').fill('e2e screening entry')
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    await expect(page.getByText('e2e screening entry')).toBeVisible()

    await page.goto('/alerts')
    await page.getByRole('button', { name: 'Run detection' }).click()
    await expect(page.getByText(/watchlist match\(es\)/)).toBeVisible({ timeout: 90_000 })
    await page.getByLabel('Select all on this page').check()
    await page.getByLabel('Bulk status').selectOption('under_review')
    await page.getByRole('button', { name: 'Apply' }).click()
    await page.getByLabel('Bulk status').waitFor({ state: 'detached' })
    await expect(page.locator('tbody tr').first()).toContainText('Under review')
  })

  test('enterprise: teams, filing drafts, entity resolution', async ({ page }) => {
    await signIn(page)
    await page.goto('/settings')
    await expect(page.getByText('Teams & data access')).toBeVisible()
    await page.getByPlaceholder('new team name').fill('Fraud Ops')
    await page.getByRole('button', { name: 'Add team' }).click()
    await expect(page.getByText('Fraud Ops', { exact: true })).toBeVisible()
    await expect(page.getByText('API keys (real-time scoring and SCIM provisioning)')).toBeVisible()
    await expect(page.getByLabel('Key use')).toContainText('SCIM provisioning')

    await page.goto('/investigations/1')
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'STR draft (FIU-IND)' }).click()
    expect((await download).suggestedFilename()).toMatch(/investigation-1-str-draft-v\d+\.json/)
    await page.getByRole('button', { name: 'E-file' }).click()
    await expect(page.getByText('File with the regulator')).toBeVisible()
    await page.getByRole('button', { name: 'Validate and download' }).click()
    await expect(page.getByText(/item\(s\) to complete before the file can be produced/)).toBeVisible()
    await page.getByLabel('Filing regime').selectOption('fiu_ind_str')
    await expect(page.getByLabel(/^Source of funds/)).toBeVisible()

    await page.goto('/accounts')
    await page.locator('button.border-b').first().click()
    await expect(page.getByText('Same party elsewhere (entity resolution)')).toBeVisible()
  })

  test('phone layout: drawer navigation, no sideways scroll, page size', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await signIn(page)
    await page.getByRole('button', { name: 'Open menu' }).click()
    await page.getByRole('link', { name: 'Alert Center' }).click()
    await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible()
    await page.getByLabel('Alerts per page').selectOption('25')
    expect(await page.evaluate(() => localStorage.getItem('tg.alerts.pageSize'))).toBe('25')
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow).toBeLessThanOrEqual(0)
  })
})
