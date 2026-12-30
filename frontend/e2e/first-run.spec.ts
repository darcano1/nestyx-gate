import { callTool, dialog, empty, expect, expectSound, file, signIn, test } from './support'

/** The way a new administrator goes: from an empty gateway to an agent that works on a server. */
test('from the setup token to the first call of an agent', async ({ page, request }) => {
  test.setTimeout(240_000)
  const lab = empty()
  test.skip(lab.setup_token === null, 'this gateway is already set up')

  await test.step('create the administrator', async () => {
    await page.goto(lab.dashboard)
    await expect(page.getByRole('heading', { name: 'Set up the gateway' })).toBeVisible()
    await page.getByLabel('Setup token').fill('wrong')
    await page.getByLabel('Password', { exact: true }).fill(lab.admin.password)
    await page.getByLabel('Repeat the password').fill('different')
    await page.getByRole('button', { name: 'Create administrator' }).click()
    await expect(page.getByText('The two passwords are different.')).toBeVisible()
    await page.getByLabel('Repeat the password').fill(lab.admin.password)
    await page.getByRole('button', { name: 'Create administrator' }).click()
    await expect(page.getByText(/setup token is wrong/)).toBeVisible()
    await expectSound(page)
    await page.getByLabel('Setup token').fill(lab.setup_token ?? '')
    await page.getByRole('button', { name: 'Create administrator' }).click()
  })

  await test.step('import the VPN', async () => {
    await expect(page.getByRole('heading', { name: 'Is your server in a private network?' })).toBeVisible()
    await page.locator('input[type=file]').setInputFiles(file(lab, 'site-b.ovpn'))
    await expect(page.getByText('The configuration can be used')).toBeVisible()
    await page.getByLabel('Name', { exact: true }).fill('Customer site')
    await page.getByLabel('VPN user name').fill(lab.vpn_login.username)
    await page.getByLabel('VPN password').fill(lab.vpn_login.password)
    await page.getByLabel('Passphrase of the client key').fill(lab.vpn_login.key_passphrase)
    await expectSound(page)
    await page.getByRole('button', { name: 'Save connection' }).click()
  })

  await test.step('add the server and confirm its host key', async () => {
    await expect(page.getByRole('heading', { name: 'Add a server' })).toBeVisible()
    await page.getByRole('button', { name: 'Add server' }).click()
    await expect(page.getByText('Read the host keys and confirm the fingerprint.')).toBeVisible()
    await page.getByLabel('Alias').fill('site-app')
    await page.getByLabel('Name', { exact: true }).fill('Site application')
    await page.getByLabel('Host name or IP address').fill('10.0.0.10')
    await page.getByRole('button', { name: 'Read host keys' }).click()
    await expect(page.getByText('Compare a fingerprint')).toBeVisible({ timeout: 60_000 })
    await page.getByLabel('I compared the fingerprint, it is the same').click()
    await page.getByLabel('User name on the server').fill(lab.users.b)
    await page.getByRole('button', { name: 'Import a key' }).click()
    await dialog(page).getByLabel('Name', { exact: true }).fill('Site key')
    await dialog(page).locator('input[type=file]').setInputFiles(file(lab, 'id_ed25519'))
    await expectSound(page)
    await dialog(page).getByRole('button', { name: 'Import key' }).click()
    await expect(page.getByText('Add this line to')).toBeVisible()
    await page.getByRole('button', { name: 'Add server' }).click()
  })

  await test.step('test the connection through the VPN', async () => {
    await expect(page.getByRole('heading', { name: 'Test the connection' })).toBeVisible()
    await page.getByRole('button', { name: 'Test connection' }).click()
    await expect(page.getByText('Reachable')).toBeVisible({ timeout: 60_000 })
    await page.getByRole('button', { name: 'Continue' }).click()
  })

  await test.step('decide what the agent may do', async () => {
    await page.getByLabel('Name of the agent').fill('claude-code')
    await page.getByLabel('Access policy').selectOption({ label: 'New policy: only commands I list' })
    await page.getByLabel('Allowed commands').fill('uptime\nid; rm -rf /')
    await page.getByRole('button', { name: 'Grant access and create token' }).click()
    await expect(page.getByText(/commands run without a shell/)).toBeVisible()
    await page.getByLabel('Allowed commands').fill('uptime\nsystemctl status {word}')
    // The safe choice is the default.
    await expect(page.getByLabel('Ask me before each command')).toBeChecked()
    await page.getByRole('button', { name: 'Grant access and create token' }).click()
  })

  await test.step('connect the agent', async () => {
    await expect(page.getByRole('heading', { name: 'Connect the agent' })).toBeVisible()
    await page.getByRole('tab', { name: 'Token only' }).click()
    const token = (await page.getByRole('tabpanel').first().locator('pre').innerText()).trim()
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Download CA certificate' }).click()
    expect((await download).suggestedFilename()).toMatch(/\.crt$/)
    await page.getByRole('button', { name: 'Continue' }).click()
    await expect(page.getByText('Waiting for the first call')).toBeVisible()
    await callTool(request, lab, token, 'list_servers')
    await expect(page.getByText('claude-code is working through the gateway')).toBeVisible()
    await expectSound(page)
    const command = { server: 'site-app', command: 'uptime' }
    const asked = await callTool(request, lab, token, 'execute_command', command)
    expect(asked.status).toBe('approval_required')
    await page.getByRole('link', { name: /^Approvals/ }).click()
    await page.getByRole('button', { name: 'Approve once' }).click()
    await expect(page.getByText('Approved. claude-code can go ahead.').first()).toBeVisible()
    const { approval_id } = asked
    const run = await callTool(request, lab, token, 'execute_command', { ...command, approval_id })
    expect(run.stdout).toContain('load average')
    const refused = await callTool(request, lab, token, 'execute_command', { server: 'site-app', command: 'id' })
    expect(refused.error?.code).toBe('command_not_allowed')
  })

  await test.step('the setup page is closed for good', async () => {
    await page.context().clearCookies()
    await page.goto(`${lab.dashboard}/setup`)
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible()
    await signIn(page, lab)
    await expect(page.getByText('uptime')).toBeVisible()
  })
})
