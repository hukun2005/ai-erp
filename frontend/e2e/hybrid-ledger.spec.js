import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function apiRequest(page, method, path, body) {
  return page.evaluate(async ({ method, path, body }) => {
    const response = await fetch(`/api${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${localStorage.getItem('erp_token')}`,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const text = await response.text()
    if (!response.ok) throw new Error(`${response.status} ${response.statusText} ${text}`)
    return text ? JSON.parse(text) : null
  }, { method, path, body })
}
const apiGet = (page, path) => apiRequest(page, 'GET', path)

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function pasteText(page, text) {
  await page.evaluate((value) => {
    const data = new DataTransfer()
    data.setData('text/plain', value)
    const root = document.querySelector('.spreadsheet-root')
    root.focus()
    root.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  }, text)
}

async function confirmMessageBox(page) {
  const box = page.locator('.el-message-box__btns')
  await expect(box).toBeVisible()
  await box.locator('.el-button--primary').click()
}

test('财务总账凭证网格：真实科目补全、借贷平衡校验、后端过账 posted 与作废留痕', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  page.on('dialog', async (dialog) => dialog.accept())
  await login(page)
  const accounts = (await apiGet(page, '/ledger/accounts')).filter((account) => account.is_active !== false)
  expect(accounts.length).toBeGreaterThanOrEqual(2)
  const useAccounts = accounts.slice(0, 2)
  const period = new Date().toISOString().slice(0, 7)
  const beforeVouchers = await apiGet(page, `/ledger/vouchers?period=${period}`)

  await page.goto('/#/finance-center?tab=ledger')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('tab', { name: '记账凭证' }).click()
  await expect(page.getByRole('button', { name: '手工凭证' })).toBeVisible()
  await page.getByRole('button', { name: '手工凭证' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
  await page.getByPlaceholder('例如：收到客户货款').fill('E2E 收到客户货款')

  await cell(page, 0, 'account_code').click()
  await pasteText(
    page,
    `${useAccounts[0].code}\tE2E 货款\t1000\t0\tE2E客户\n${useAccounts[1].code}\tE2E 货款\t0\t1000\tE2E客户`,
  )
  await expect(cell(page, 0, 'account_name')).toHaveText(useAccounts[0].name)
  await expect(cell(page, 1, 'account_name')).toHaveText(useAccounts[1].name)
  await expect(cell(page, 0, 'debit')).toHaveText('1000')
  await expect(cell(page, 0, 'credit')).toHaveText('0')
  await expect(cell(page, 1, 'debit')).toHaveText('0')
  await expect(cell(page, 1, 'credit')).toHaveText('1000')
  await expect(page.locator('.summary-row')).toContainText('借方合计 ¥ 1000.00')
  await expect(page.locator('.summary-row')).toContainText('贷方合计 ¥ 1000.00')
  await expect(page.locator('.summary-row')).toContainText('借贷平衡')
  await expect(page.locator('.summary-row')).toContainText('错误 0')

  // 借贷不平衡：前端拦截提示，不创建凭证。
  await cell(page, 1, 'credit').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('800')
  await page.keyboard.press('Enter')
  await expect(cell(page, 1, 'credit')).toHaveText('800')
  await expect(page.locator('.summary-row')).toContainText('差额 ¥ 200.00')
  await page.locator('[data-test="save-voucher"]').click()
  await expect(page.locator('.el-alert--error').filter({ hasText: '借贷不平衡' })).toBeVisible()
  expect((await apiGet(page, `/ledger/vouchers?period=${period}`)).length).toBe(beforeVouchers.length)

  await cell(page, 1, 'credit').dblclick()
  await expect(editor).toBeVisible()
  await editor.fill('1000')
  await page.keyboard.press('Enter')
  await expect(cell(page, 1, 'credit')).toHaveText('1000')
  await expect(page.locator('.summary-row')).toContainText('借贷平衡')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'voucher-filled.png') })

  const createFinished = page.waitForResponse(
    (response) => response.url().endsWith('/api/ledger/vouchers') && response.request().method() === 'POST' && response.ok(),
  )
  await page.locator('[data-test="save-voucher"]').click()
  const response = await createFinished
  const created = await response.json()
  expect(created.status).toBe('posted')
  expect(created.source_type).toBe('manual')
  expect(created.voucher_no).toMatch(/^记-\d{4}-\d{2}-\d{4}$/)
  expect(created.total_debit).toBe(1000)
  expect(created.total_credit).toBe(1000)
  expect(created.created_by).toBe('admin')
  expect(created.summary).toBe('E2E 收到客户货款')
  expect(created.lines.map((line) => [line.account_code, line.debit, line.credit, line.partner_name])).toEqual([
    [useAccounts[0].code, 1000, 0, 'E2E客户'],
    [useAccounts[1].code, 0, 1000, 'E2E客户'],
  ])
  await expect(page.locator('.workspace-no')).toHaveText(created.voucher_no)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已过账')
  const afterCreate = await apiGet(page, `/ledger/vouchers?period=${period}`)
  expect(afterCreate.length).toBe(beforeVouchers.length + 1)
  const persisted = afterCreate.find((voucher) => voucher.id === created.id)
  expect(persisted).toBeTruthy()
  expect(persisted.status).toBe('posted')
  expect(persisted.total_debit).toBe(1000)
  expect(persisted.lines).toHaveLength(2)
  await expect(page.locator('.el-message-box')).toHaveCount(0)
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
  await page.screenshot({ path: resolve(QA_DIR, 'voucher-posted.png') })

  // 作废走既有总账服务，凭证保留留痕且不再计入报表。
  await page.locator('[data-test="void-voucher"]').click()
  await confirmMessageBox(page)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已作废')
  const afterVoid = await apiGet(page, `/ledger/vouchers?period=${period}`)
  expect(afterVoid.length).toBe(afterCreate.length)
  expect(afterVoid.find((voucher) => voucher.id === created.id)?.status).toBe('voided')
  await expect(page.locator('[data-test="void-voucher"]')).toHaveCount(0)
})
