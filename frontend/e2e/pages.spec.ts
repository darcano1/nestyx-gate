import { expect, expectSound, seeded, signIn, test } from './support'

/** Every page, in both themes, on the screen of the project (desktop and phone). */
const PAGES = {
  '/': 'Overview',
  '/approvals': 'Approvals',
  '/servers': 'Servers',
  '/servers/groups': 'Servers',
  '/servers/new': 'Add server',
  '/connections': 'Network connections',
  '/connections/new': 'Import VPN',
  '/onboarding': 'Set up',
}

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`${colorScheme} theme`, () => {
    test.use({ colorScheme })

    test('every page loads, fits the screen and is accessible', async ({ page }) => {
      const lab = seeded()
      await signIn(page, lab)
      for (const [path, title] of Object.entries(PAGES)) {
        await test.step(path, async () => {
          await page.goto(lab.dashboard + path)
          await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible()
          await expect(page.getByText('Loading', { exact: true })).toHaveCount(0)
          await expectSound(page)
        })
      }
    })
  })
}

test('the language can be changed and is kept', async ({ page }) => {
  const lab = seeded()
  await signIn(page, lab)
  await page.getByRole('button', { name: /Account menu/ }).click()
  await page.getByRole('menuitemradio', { name: 'Italiano' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Panoramica' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { level: 1, name: 'Panoramica' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'it')
})
