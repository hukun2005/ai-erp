import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const FINANCE = { username: 'fin01', password: '123456' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page, account, { fresh = true } = {}) {
  if (fresh) {
    await page.goto('/#/login')
  }
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function relogin(page, account) {
  await page.evaluate(() => localStorage.clear())
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await login(page, account, { fresh: false })
}

async function apiGet(page, path) {
  return page.evaluate(async (url) => {
    const response = await fetch(`/api${url}`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
    })
    if (!response.ok) throw new Error(`${response.status} ${response.statusText} ${await response.text()}`)
    return response.json()
  }, path)
}

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function openPurchaseOrders(page, { expectCreate = true } = {}) {
  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.document-workspace')).toHaveCount(0)
  await expect(page.locator('.el-table').first()).toBeVisible()
  if (expectCreate) await expect(page.getByRole('button', { name: '新建采购单' })).toBeVisible()
}

async function openNewWorkspace(page) {
  await page.getByRole('button', { name: '新建采购单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('.spreadsheet-table tbody tr').first()).toBeVisible()
}

async function chooseFirstSelectOption(page, testId) {
  const select = page.locator(`[data-test="${testId}"]`)
  await expect(select).toBeVisible()
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).first()
  await expect(option).toBeVisible()
  await option.click()
}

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

function qtyOf(rows, sku) {
  return rows.filter((item) => item.product_sku === sku).reduce((sum, item) => sum + Number(item.quantity || 0), 0)
}

test.describe.serial('混合式电子表格 — 采购订单真实闭环', () => {
  test('采购草稿新建/更新、跨角色审批、确认入库增加库存与流水', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    page.on('dialog', async (dialog) => dialog.accept())
    await login(page, ADMIN)
    await openPurchaseOrders(page)
    const purchaseCountBefore = (await apiGet(page, '/purchase-orders?page=1&page_size=20')).total
    await openNewWorkspace(page)
    await chooseFirstSelectOption(page, 'purchase-supplier')
    await page.getByPlaceholder('例如：交期、合同号').fill('E2E 采购审批入库')
    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const beforeOne = qtyOf(beforeStock, 'RM-1001')
    const beforeTwo = qtyOf(beforeStock, 'RM-2001')

    await cell(page, 0, 'product_sku').click()
    await pasteText(page, 'RM-1001\t4\t42\nRM-2001\t2\t58')
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
    await expect(cell(page, 0, 'product_name')).toContainText('冷轧钢板 Q235')
    await expect(cell(page, 1, 'product_name')).toContainText('原木浆纸张 70g')
    await expect(cell(page, 0, 'amount')).toHaveText('168.00')
    await expect(cell(page, 1, 'amount')).toHaveText('116.00')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 284.00')
    await expect(page.locator('.summary-row')).toContainText('错误 0')

    await page.waitForFunction(() =>
      Object.keys(localStorage).some((key) => key.endsWith(':purchase:new') && localStorage.getItem(key)?.includes('RM-2001')),
    )
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建采购单' })).toBeVisible()
    const listBefore = await apiGet(page, '/purchase-orders?page=1&page_size=20')
    expect(listBefore.total).toBe(purchaseCountBefore)
    await openNewWorkspace(page)
    await expect(page.locator('[data-test="restore-purchase-local"]')).toBeVisible()
    await page.locator('[data-test="restore-purchase-local"]').click()
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
    await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 284.00')

    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'purchase-pasted.png') })

    await page.locator('[data-test="save-purchase"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^PO\d+$/)
    const orderNo = (await page.locator('.workspace-no').textContent()).trim()
    const list = await apiGet(page, `/purchase-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=20`)
    expect(list.total).toBe(1)
    const order = list.items[0]
    expect(order.status).toBe('draft')
    expect(order.supplier_name).toBeTruthy()
    expect(order.remark).toBe('E2E 采购审批入库')
    expect(order.total_amount).toBe(284)
    expect(order.items.map((item) => [item.product_name, item.quantity, item.unit_price])).toEqual([
      ['冷轧钢板 Q235', 4, 42],
      ['原木浆纸张 70g', 2, 58],
    ])

    // 同一草稿 PUT：改数量后仍为同一 id，不产生第二张单。
    await cell(page, 0, 'quantity').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('5')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'quantity')).toHaveText('5')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 326.00')
    const updateFinished = page.waitForResponse(
      (response) => response.url().includes(`/api/purchase-orders/${order.id}`) && response.request().method() === 'PUT' && response.ok(),
    )
    await page.locator('[data-test="save-purchase"]').click()
    await updateFinished
    await expect(page.locator('.el-message--success').last()).toContainText(`采购单 ${orderNo} 已保存为草稿`)
    const afterUpdate = await apiGet(page, `/purchase-orders/${order.id}`)
    expect(afterUpdate.id).toBe(order.id)
    expect(afterUpdate.items.map((item) => item.quantity)).toEqual([5, 2])
    expect(afterUpdate.total_amount).toBe(326)
    const stillOne = await apiGet(page, '/purchase-orders?page=1&page_size=20')
    expect(stillOne.total).toBe(purchaseCountBefore + 1)

    // 制单人提交审批；草稿/待审批阶段库存不变。
    await page.locator('[data-test="submit-purchase"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('待审批')
    const pending = await apiGet(page, `/purchase-orders/${order.id}`)
    expect(pending.status).toBe('pending')
    const beforeApproveStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(beforeApproveStock, 'RM-1001')).toBe(beforeOne)
    expect(qtyOf(beforeApproveStock, 'RM-2001')).toBe(beforeTwo)

    // 财务审批通过（多角色真实账号，不能由申请人自审）。
    await relogin(page, FINANCE)
    await openPurchaseOrders(page, { expectCreate: false })
    const approveRow = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
    await expect(approveRow).toContainText('待审批')
    await approveRow.getByRole('button', { name: '通过' }).click()
    await confirmMessageBox(page)
    await expect.poll(async () => (await apiGet(page, `/purchase-orders/${order.id}`)).status).toBe('ordered')

    // 有 purchase:receive 权限的管理员确认采购入库；后端增加库存并写采购入库流水。
    await relogin(page, ADMIN)
    await openPurchaseOrders(page)
    const receiveRow = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
    await expect(receiveRow).toContainText('已下单')
    await receiveRow.getByRole('button', { name: '入库', exact: true }).click()
    await confirmMessageBox(page)
    await expect.poll(async () => (await apiGet(page, `/purchase-orders/${order.id}`)).status).toBe('received')
    const received = await apiGet(page, `/purchase-orders/${order.id}`)
    expect(received.items.map((item) => item.quantity)).toEqual([5, 2])
    const afterStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterStock, 'RM-1001')).toBe(beforeOne + 5)
    expect(qtyOf(afterStock, 'RM-2001')).toBe(beforeTwo + 2)
    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=50`)
    const inboundLogs = logs.items.filter((item) => item.biz_type === '采购入库' && item.ref_no === orderNo)
    expect(inboundLogs).toHaveLength(2)
    expect(inboundLogs.reduce((sum, item) => sum + Number(item.change_qty || 0), 0)).toBe(7)
    const approvals = await apiGet(page, `/purchase-orders/${order.id}/approvals`)
    const logsText = JSON.stringify(approvals)
    expect(logsText).toContain('submit')
    expect(logsText).toContain('approve')
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'purchase-received.png') })
  })

  test('采购网格：粘贴非法数量即时红色校验、撤销重做与 OCR/新建原料入口', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await login(page, ADMIN)
    await openPurchaseOrders(page)
    await openNewWorkspace(page)
    await chooseFirstSelectOption(page, 'purchase-supplier')
    await expect(page.getByRole('button', { name: /拍照 \/ 上传单据识别/ }).last()).toBeVisible()
    await expect(page.getByRole('button', { name: '新建原料商品' })).toBeVisible()
    await cell(page, 0, 'product_sku').click()
    await pasteText(page, 'RM-1001\t0\t42')
    await expect(cell(page, 0, 'quantity')).toHaveClass(/is-error/)
    await expect(page.locator('.error-list')).toContainText('必须为大于 0 的整数')
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'product_sku')).toHaveText('')
    await page.keyboard.press('Control+y')
    await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
    await expect(cell(page, 0, 'quantity')).toHaveText('0')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'purchase-validation.png') })
  })
})
