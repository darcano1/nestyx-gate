import AxeBuilder from '@axe-core/playwright'
import { expect, test as base, type APIRequestContext, type Page } from '@playwright/test'
import { existsSync, readFileSync } from 'node:fs'

/** Written by lab/lab.py. All values are synthetic. */
export interface Lab {
  dashboard: string
  mcp: string
  admin: { username: string; password: string }
  setup_token: string | null
  tokens: Record<string, string>
  network: string
  home: string
  users: Record<'a' | 'b' | 'd', string>
  server_password: string
  vpn_login: { username: string; password: string; key_passphrase: string }
  files: Record<'site-a.conf' | 'site-b.ovpn' | 'id_ed25519', string>
}

function read(variable: string): Lab {
  const path = process.env[variable]
  if (!path || !existsSync(path)) throw new Error(`Set ${variable} to the lab.json of a running lab, see lab/e2e.sh.`)
  return JSON.parse(readFileSync(path, 'utf8')) as Lab
}

/** The gateway with content, and the one nobody has set up. */
export const seeded = () => read('NESTYX_GATE_LAB')
export const empty = () => read('NESTYX_GATE_EMPTY_LAB')

export const file = (lab: Lab, name: keyof Lab['files']) => ({
  name,
  mimeType: 'text/plain',
  buffer: Buffer.from(lab.files[name]),
})

type Result = Record<string, unknown> & { error?: { code: string; message: string } }

/** Calls an MCP tool as an agent would. */
export async function callTool(
  request: APIRequestContext,
  lab: Lab,
  token: string,
  name: string,
  args: object = {},
): Promise<Result> {
  const response = await request.post(`${lab.mcp}/mcp`, {
    headers: {
      Accept: 'application/json, text/event-stream',
      Authorization: `Bearer ${token}`,
      'MCP-Protocol-Version': '2025-06-18',
    },
    data: { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } },
    timeout: 80_000,
  })
  const body = (await response.json()) as { error?: Result['error']; result?: { structuredContent: Result } }
  return body.result?.structuredContent ?? { error: body.error }
}

/** The dashboard API with the session of the page: to prepare and clean up, not to test. */
export async function api<T>(page: Page, method: string, path: string, body?: unknown): Promise<T> {
  const answer = await page.evaluate(
    async ([method, path, body]) => {
      const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
      const response = await fetch(`/api${path}`, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      return { ok: response.ok, status: response.status, text: await response.text() }
    },
    [method, path, body] as const,
  )
  if (!answer.ok) throw new Error(`${method} ${path}: ${answer.status} ${answer.text}`)
  return JSON.parse(answer.text) as T
}

/** One item of a list of the API by its name or alias. */
export async function find(page: Page, kind: string, name: string) {
  const items = await api<{ id: string; name: string; alias?: string }[]>(page, 'GET', `/${kind}`)
  const item = items.find((x) => x.name === name || x.alias === name)
  if (!item) throw new Error(`no ${name} in ${kind}`)
  return item
}

export async function signIn(page: Page, lab: Lab, user = lab.admin) {
  await page.goto(`${lab.dashboard}/login`)
  await page.getByLabel('User name').fill(user.username)
  await page.getByLabel('Password', { exact: true }).fill(user.password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Overview' })).toBeVisible()
}

/** Problems a person or a screen reader would run into on the current page. */
export async function expectSound(page: Page) {
  // Contrast is measured as drawn: text that is still fading in would count as too pale.
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const { violations } = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  await page.emulateMedia({ reducedMotion: null })
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(' | ')}`)).toEqual([])
  const [content, screen] = await page.evaluate(() => [
    document.documentElement.scrollWidth,
    document.documentElement.clientWidth,
  ])
  expect(content, 'the page scrolls sideways').toBeLessThanOrEqual(screen)
}

export const dialog = (page: Page) => page.getByRole('dialog').or(page.getByRole('alertdialog'))

/** Every test fails on script errors, blocked content (CSP) and server errors, whatever it checks. */
export const test = base.extend<{ problems: string[] }>({
  problems: [
    async ({ page }, use) => {
      const problems: string[] = []
      // Firefox and Safari hand over errors as objects without their text.
      await page.addInitScript(() => {
        const report = console.error
        console.error = (...values: unknown[]) =>
          report(...values.map((value) => (value instanceof Error ? `${value.name}: ${value.message}` : value)))
      })
      page.on('pageerror', (error) => problems.push(`script: ${error.message}`))
      page.on('console', (message) => {
        // Chrome reports refused requests here as well; the tests check those themselves.
        const refused = message.text().startsWith('Failed to load resource')
        // Firefox reports a font as failed when the page is left before it arrived (NS_BINDING_ABORTED).
        const aborted = /downloadable font: download failed .* status=2152398850 /.test(message.text())
        if (message.type() === 'error' && !refused && !aborted) {
          problems.push(`console: ${message.text()}`)
        }
      })
      page.on('response', (response) => {
        if (response.status() >= 500 && response.url().startsWith('https://localhost')) {
          problems.push(`${response.status()} from ${response.url()}`)
        }
      })
      await use(problems)
      expect(problems).toEqual([])
    },
    { auto: true },
  ],
})

export { expect }
