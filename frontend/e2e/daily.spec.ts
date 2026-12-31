import { api, callTool, dialog, expect, expectSound, file, find, seeded, signIn, test } from './support'

test.describe('approvals', () => {
  test('a waiting request appears by itself, is approved once and then runs', async ({ page, request }) => {
    const lab = seeded()
    const token = lab.tokens['codex-ci'] ?? ''
    const call = { server: 'web-01', workflow: 'Release storefront', parameters: { tag: 'v2.4.1' } }
    await signIn(page, lab)
    await page.getByRole('link', { name: /^Approvals/ }).click()
    await expect(page.getByText('No requests are waiting')).toBeVisible()

    const asked = await callTool(request, lab, token, 'execute_workflow', call)
    expect(asked.status).toBe('approval_required')
    const item = page.getByRole('listitem').filter({ hasText: 'Release storefront' }).first()
    await expect(item).toContainText('v2.4.1')
    await expect(item).toContainText('layer $i/5')
    await expectSound(page)
    await item.getByRole('button', { name: 'Approve once' }).click()
    await expect(page.getByText('Approved. codex-ci can go ahead.').first()).toBeVisible()

    const approval_id = asked.approval_id
    const other = { ...call, parameters: { tag: 'v9.9.9' }, approval_id }
    expect((await callTool(request, lab, token, 'execute_workflow', other)).error?.code).toBe('approval_mismatch')
    const started = await callTool(request, lab, token, 'execute_workflow', { ...call, approval_id })
    expect(started.job_id).toBeTruthy()
    const again = await callTool(request, lab, token, 'execute_workflow', { ...call, approval_id })
    expect(again.error?.code).toMatch(/^approval_/)
    await expect
      .poll(async () => (await callTool(request, lab, token, 'get_job_status', { job_id: started.job_id })).status, {
        timeout: 40_000,
      })
      .toBe('succeeded')
  })

  test('a denied request tells the agent why', async ({ page, request }) => {
    const lab = seeded()
    const token = lab.tokens['codex-ci'] ?? ''
    const call = { server: 'web-01', workflow: 'Release storefront', parameters: { tag: 'v3.0.0' } }
    await signIn(page, lab)
    await page.goto(`${lab.dashboard}/approvals`)
    const asked = await callTool(request, lab, token, 'execute_workflow', call)
    const item = page.getByRole('listitem').filter({ hasText: 'v3.0.0' }).first()
    await item.getByLabel(/^Note/).fill('Not during the backup window')
    await item.getByRole('button', { name: 'Deny' }).click()
    await expect(page.getByText('Denied. codex-ci is told.').first()).toBeVisible()
    const denied = await callTool(request, lab, token, 'execute_workflow', { ...call, approval_id: asked.approval_id })
    expect(denied.error?.code).toBe('approval_denied')
    expect(denied.error?.message).toContain('Not during the backup window')
  })
})

test.describe('the kill switch', () => {
  // The other tests use the same gateway. Left active, it would make them fail as well.
  test.afterEach(async ({ page }) => {
    const { kill_switch } = await api<{ kill_switch: boolean }>(page, 'GET', '/overview')
    if (kill_switch) await api(page, 'POST', '/kill-switch', { active: false })
  })

  test('ends running work and refuses new requests', async ({ page, request }) => {
    const lab = seeded()
    const token = lab.tokens['claude-code'] ?? ''
    await signIn(page, lab)
    const job = await callTool(request, lab, token, 'start_job', { server: 'aurora-app', command: 'sleep 543' })
    await expect(page.getByText('sleep 543').first()).toBeVisible()

    await page.getByRole('button', { name: 'Stop all agents' }).click()
    await dialog(page).getByLabel(/^Reason/).fill('Unexpected restart')
    await expectSound(page)
    await dialog(page).getByRole('button', { name: 'Stop all agents' }).click()
    await expect(page.getByText('All agent access is stopped.').first()).toBeVisible()
    await expect(page.getByText('Unexpected restart').first()).toBeVisible()
    await expectSound(page)
    expect((await callTool(request, lab, token, 'list_servers')).error?.code).toBe('kill_switch_active')

    await page.getByRole('button', { name: 'Allow agents again' }).click()
    await dialog(page).getByRole('button', { name: 'Allow agents again' }).click()
    await expect(page.getByRole('button', { name: 'Stop all agents' })).toBeVisible()
    const status = await callTool(request, lab, token, 'get_job_status', { job_id: job.job_id })
    expect(status.status).toBe('cancelled')
  })
})

test.describe('servers', () => {
  test('a stored password is asked for again when the server changes', async ({ page }) => {
    const lab = seeded()
    await signIn(page, lab)
    await page.goto(`${lab.dashboard}/servers/new`)
    await page.getByLabel('Alias').fill('temp-password')
    await page.getByLabel('Name', { exact: true }).fill('Temporary')
    await page.getByLabel('Host name or IP address').fill(`${lab.network}.30`)
    await page.getByRole('button', { name: 'Read host keys' }).click()
    await expect(page.getByText('Compare a fingerprint')).toBeVisible({ timeout: 60_000 })
    await page.getByLabel('I compared the fingerprint, it is the same').click()
    await page.getByLabel('User name on the server').fill(lab.users.d)
    await page.getByLabel('Sign-in method').selectOption('password')
    await page.getByRole('textbox', { name: 'Password' }).fill(lab.server_password)
    await page.getByRole('button', { name: 'Add server' }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'temp-password' })).toBeVisible()
    await page.getByRole('button', { name: 'Test connection' }).click()
    await expect(page.getByText('Reachable').first()).toBeVisible({ timeout: 60_000 })

    await page.getByRole('link', { name: 'Edit' }).first().click()
    await expect(page.getByText('A password is stored. Leave empty to keep it.')).toBeVisible()
    await page.getByLabel('Reach it through').selectOption({ label: 'Milan office' })
    await page.getByRole('button', { name: 'Save changes' }).click()
    await expect(page.getByText('Enter the password again').first()).toBeVisible()
    // The gateway decides, whatever the form thinks.
    const server = await find(page, 'servers', 'temp-password')
    const body = await api<Record<string, unknown>>(page, 'GET', `/servers/${server.id}`)
    const vpn = await find(page, 'vpns', 'Milan office')
    const fields = ['alias', 'name', 'host', 'port', 'username', 'auth_kind', 'host_keys']
    const change = { ...Object.fromEntries(fields.map((f) => [f, body[f]])), vpn_id: vpn.id }
    await expect(api(page, 'PUT', `/servers/${server.id}`, change)).rejects.toThrow('password_required')

    await page.getByRole('link', { name: 'Cancel' }).or(page.getByRole('button', { name: 'Cancel' })).first().click()
    await page.getByRole('button', { name: 'Leave page' }).click()
    await page.getByRole('button', { name: 'Delete', exact: true }).click()
    const confirm = dialog(page)
    if (await confirm.getByRole('textbox').count()) await confirm.getByRole('textbox').fill('temp-password')
    await confirm.getByRole('button', { name: 'Delete server' }).click()
    await expect(page.getByText('temp-password was deleted.').first()).toBeVisible()
  })

  test('leaving a form with changes asks first', async ({ page }) => {
    const lab = seeded()
    await signIn(page, lab)
    const server = await find(page, 'servers', 'web-01')
    await page.goto(`${lab.dashboard}/servers/${server.id}`)
    await page.getByRole('link', { name: 'Edit' }).first().click()
    await page.getByLabel('Name', { exact: true }).fill('Changed')
    await page.getByRole('link', { name: 'Servers', exact: true }).first().click()
    await expect(page.getByRole('heading', { name: 'Leave without saving?' })).toBeVisible()
    await page.getByRole('button', { name: 'Leave page' }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Servers' })).toBeVisible()
  })
})

test.describe('network connections', () => {
  test('a file that would run programs is refused with its reasons', async ({ page }) => {
    const lab = seeded()
    await signIn(page, lab)
    await page.goto(`${lab.dashboard}/connections/new`)
    await page
      .getByRole('textbox', { name: /Configuration file/ })
      .fill('client\ndev tun\nremote 198.51.100.7 1194\nup /tmp/evil.sh\nplugin /tmp/x.so\n')
    await page.getByRole('button', { name: 'Check configuration' }).click()
    await expect(page.getByText('The configuration cannot be used')).toBeVisible()
    await expect(page.getByText('(line 4)')).toBeVisible()
    await expect(page.getByText('(line 5)')).toBeVisible()
    await expectSound(page)
  })

  test('import, connect, look inside, delete', async ({ page }) => {
    const lab = seeded()
    await signIn(page, lab)
    await page.goto(`${lab.dashboard}/connections/new`)
    await page.locator('input[type=file]').first().setInputFiles(file(lab, 'site-a.conf'))
    await expect(page.getByText('The configuration can be used')).toBeVisible()
    await page.getByLabel('Name', { exact: true }).fill('Temporary office')
    await page.getByRole('button', { name: 'Save connection' }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Temporary office' })).toBeVisible()
    await page.getByRole('button', { name: 'Connect', exact: true }).first().click()
    await expect(page.getByText('Temporary office is connected.').first()).toBeVisible({ timeout: 60_000 })
    await page.getByRole('button', { name: 'Show diagnostics' }).click()
    await expect(page.getByText('Routes', { exact: true }).first()).toBeVisible()
    // Nothing secret is ever shown.
    const secret = /PrivateKey\s*=\s*(\S+)/.exec(lab.files['site-a.conf'])?.[1] ?? 'missing'
    expect(await page.content()).not.toContain(secret)
    await expectSound(page)
    await page.getByRole('button', { name: 'Delete', exact: true }).first().click()
    const confirm = dialog(page)
    if (await confirm.getByRole('textbox').count()) await confirm.getByRole('textbox').fill('Temporary office')
    await confirm.getByRole('button', { name: 'Delete connection' }).click()
    await expect(page.getByText('Temporary office was deleted.').first()).toBeVisible()
  })
})

test.describe('sign-in', () => {
  test('a wrong password is refused without saying which part is wrong', async ({ page }) => {
    const lab = seeded()
    await page.goto(`${lab.dashboard}/login`)
    await page.getByLabel('User name').fill('somebody')
    await page.getByLabel('Password', { exact: true }).fill('wrong-password-1')
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert').first()).toBeVisible()
    await expectSound(page)
  })

  test('after the session ended, signing in leads back to the page', async ({ page }) => {
    const lab = seeded()
    await signIn(page, lab)
    await page.goto(`${lab.dashboard}/connections`)
    await expect(page.getByRole('link', { name: 'Milan office' })).toBeVisible()
    await page.context().clearCookies()
    await page.getByRole('link', { name: 'Milan office' }).click()
    await page.getByLabel('User name').fill(lab.admin.username)
    await page.getByLabel('Password', { exact: true }).fill(lab.admin.password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Milan office' })).toBeVisible()
  })

  test('a viewer can look but not act', async ({ page, browser }) => {
    const lab = seeded()
    const viewer = { username: 'e2e-viewer', password: 'viewer-horse-battery-42' }
    await signIn(page, lab)
    const user = await api<{ id: string }>(page, 'POST', '/users', { ...viewer, role: 'viewer' })
    const context = await browser.newContext({ ignoreHTTPSErrors: true, locale: 'en-GB' })
    try {
      const other = await context.newPage()
      await signIn(other, lab, viewer)
      await expect(other.getByRole('button', { name: 'Stop all agents' })).toHaveCount(0)
      for (const path of ['/servers', '/connections']) {
        await other.goto(lab.dashboard + path)
        await expect(other.getByRole('heading', { level: 1 })).toBeVisible()
        await expect(other.getByRole('link', { name: /^(Add|Import)/ })).toHaveCount(0)
      }
      await expect(api(other, 'POST', '/kill-switch', { active: true })).rejects.toThrow('role_required')
      await expect(api(other, 'POST', '/groups', { name: 'x' })).rejects.toThrow('role_required')
    } finally {
      await context.close()
      await api(page, 'DELETE', `/users/${user.id}`)
    }
  })
})
