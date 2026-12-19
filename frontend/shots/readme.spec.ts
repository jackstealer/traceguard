import { expect, test } from '@playwright/test'

const out = (name: string) => `../docs/assets/screenshots/${name}.png`

test('README screenshots', async ({ page }) => {
  test.setTimeout(400_000)
  await page.goto('/signin')
  await page.getByLabel('Username').fill('demo_admin')
  await page.locator('input[type=password]').fill('demo-admin-password')
  await page.getByRole('button', { name: /Create admin account|Sign in/ }).click()
  await expect(page.getByText('Overview').first()).toBeVisible()
  if (!(await page.locator('html').getAttribute('class'))?.includes('dark')) await page.getByRole('button', { name: 'Toggle theme' }).click()

  await page.goto('/lab')
  await page.getByRole('button', { name: 'Generate dataset' }).click()
  await expect(page.getByText(/created and selected/)).toBeVisible({ timeout: 120_000 })
  await page.getByRole('button', { name: 'Run detection + evaluate' }).first().click()
  await expect(page.getByText('Confusion matrix (accounts, combined alerts)')).toBeVisible({ timeout: 120_000 })
  await page.waitForTimeout(1500)
  await page.screenshot({ path: out('scenario-lab') })

  await page.goto('/')
  await page.waitForTimeout(2500)
  await page.screenshot({ path: out('overview') })

  await page.goto('/alerts')
  // The detail panel sits beside the list only at the 2xl breakpoint (>= 1536 px wide).
  await page.setViewportSize({ width: 1920, height: 1080 })
  await page.locator('tbody tr').first().click()
  const why = page.getByText('Why was this flagged?')
  await expect(why).toBeVisible()
  await why.evaluate((el) => el.scrollIntoView({ block: 'start' }))
  await page.mouse.wheel(0, -90)
  await page.waitForTimeout(1500)
  await page.screenshot({ path: out('alert-explained') })
  await page.setViewportSize({ width: 1440, height: 900 })

  await page.goto('/network')
  await expect(page.locator('canvas').first()).toBeVisible()
  await page.waitForTimeout(4000)
  await page.screenshot({ path: out('network') })

  await page.goto('/alerts')
  await page.locator('tbody tr input[type=checkbox]').first().check()
  await page.getByRole('button', { name: /Create investigation from 1/ }).click()
  await expect(page.getByText('Investigation Copilot')).toBeVisible()
  await page.getByRole('button', { name: 'Which transactions triggered this alert?' }).click()
  await expect(page.getByText('mode: retrieval')).toBeVisible()
  await page.waitForTimeout(1000)
  await page.screenshot({ path: out('investigation') })

  await page.getByRole('link', { name: 'Replay', exact: true }).click()
  await page.getByRole('button', { name: 'Play', exact: true }).click()
  await page.waitForTimeout(4000)
  await page.screenshot({ path: out('replay') })
})
