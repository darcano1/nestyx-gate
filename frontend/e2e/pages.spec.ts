import { expect, expectSound, find, seeded, signIn, test } from './support'

/** Every page, in both themes, on the screen of the project (desktop and phone). */
const PAGES = {
  '/': 'Overview',
  '/approvals': 'Approvals',
  '/servers': 'Servers',
  '/servers/groups': 'Servers',
  '/servers/new': 'Add server',
  '/connections': 'Network connections',
  '/connections/new': 'Import VPN',
  '/credentials': 'Credentials',
  '/agents': 'AI agents',
  '/policies': 'Access policies',
  '/policies/new': 'Add policy',
  '/workflows': 'Deployment workflows',
  '/workflows/new': 'Add workflow',
  '/sessions': 'Active sessions',
  '/jobs': 'Jobs',
  '/audit': 'Audit log',
  '/settings': 'Settings',
  '/settings/accounts': 'Settings',
  '/settings/account': 'Settings',
  '/settings/connection': 'Settings',
  '/onboarding': 'Set up',
}
/** The page of one item: its list, and the item. */
const DETAILS = {
  servers: 'web-01',
  connections: 'Milan office',
  agents: 'claude-code',
  policies: 'Service operator',
  workflows: 'Release storefront',
}

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`${colorScheme} theme`, () => {
    test.use({ colorScheme })

    test('every page loads, fits the screen and is accessible', async ({ page }) => {
      test.slow() // 26 pages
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
      for (const [kind, name] of Object.entries(DETAILS)) {
        await test.step(name, async () => {
          const item = await find(page, kind === 'connections' ? 'vpns' : kind, name)
          await page.goto(`${lab.dashboard}/${kind}/${item.id}`)
          await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
          await expect(page.getByText('Loading', { exact: true })).toHaveCount(0)
          await expectSound(page)
        })
      }
    })
  })
}

test('the way to stop all agents stays when the account menu cannot be loaded', async ({ page }) => {
  const menu = /\/assets\/user-menu-/
  await page.route(menu, (route) => route.abort())
  await signIn(page, seeded())
  await expect(page.getByRole('button', { name: 'Stop all agents' })).toBeVisible()
  await page.unroute(menu)
  const loaded = page.waitForResponse(menu)
  await page.getByRole('button', { name: /Account menu/ }).click()
  await loaded
  await page.getByRole('button', { name: /Account menu/ }).click()
  await expect(page.getByRole('menuitem', { name: 'Sign out' })).toBeVisible()
})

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
