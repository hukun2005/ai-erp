import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const FINANCE = { username: 'fin01', password: '123456' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page, account, { fresh = true } = {}) {
  if (fresh) await page.goto('/#/login')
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

async function openSalesOrders(page) {
  await page.goto('/#/sales-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.document-workspace')).toHaveCount(0)
  await expect(page.locator('.el-table').first()).toBeVisible()
}

async function openNewWorkspace(page) {
  await page.getByRole('button', { name: '新建销售订单' }).click()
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

test.describe.serial('混合式电子表格 — 销售订单真实闭环', () => {
  test('销售草稿新建/更新、优惠与税率、跨角色财务审批、确认订单并完成', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    page.on('dialog', async (dialog) => dialog.accept())
    await login(page, ADMIN)
    await openSalesOrders(page)
    const salesCountBefore = (await apiGet(page, '/sales-orders?page=1&page_size=20')).total
    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const beforeOne = qtyOf(beforeStock, 'SKU-1001')
    const beforeTwo = qtyOf(beforeStock, 'SKU-1002')
    await openNewWorkspace(page)
    await chooseFirstSelectOption(page, 'sales-customer')
    const discountInput = page.locator('[data-test="sales-discount"] input')
    await discountInput.fill('15')
    await discountInput.press('Tab')
    await page.getByPlaceholder('例如：交期、合同号').fill('E2E 销售审批完成')

    await cell(page, 0, 'product_sku').click()
    await pasteText(page, 'SKU-1001\t3\t89\nSKU-1002\t2\t39')
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
    await expect(cell(page, 1, 'product_name')).toContainText('不锈钢扳手 12寸')
    await expect(cell(page, 0, 'amount')).toHaveText('267.00')
    await expect(cell(page, 1, 'amount')).toHaveText('78.00')
    await expect(page.locator('.summary-row')).toContainText('货品金额 ¥ 345.00')
    await expect(page.locator('.summary-row')).toContainText('优惠 ¥ 15.00')
    await expect(page.locator('.summary-row')).toContainText('订单合计 ¥ 330.00')
    await expect(page.locator('.summary-row')).toContainText('错误 0')

    await page.waitForFunction(() =>
      Object.keys(localStorage).some((key) => key.endsWith(':sales:new') && localStorage.getItem(key)?.includes('SKU-1002')),
    )
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建销售订单' })).toBeVisible()
    const listBefore = await apiGet(page, '/sales-orders?page=1&page_size=20')
    expect(listBefore.total).toBe(salesCountBefore)
    await openNewWorkspace(page)
    await expect(page.locator('[data-test="restore-sales-local"]')).toBeVisible()
    await page.locator('[data-test="restore-sales-local"]').click()
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
    await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
    await expect(page.locator('.summary-row')).toContainText('订单合计 ¥ 330.00')

    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'sales-pasted.png') })

    await page.locator('[data-test="save-sales"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^SO\d+$/)
    const orderNo = (await page.locator('.workspace-no').textContent()).trim()
    const list = await apiGet(page, `/sales-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=20`)
    expect(list.total).toBe(1)
    const order = list.items[0]
    expect(order.status).toBe('draft')
    expect(order.remark).toBe('E2E 销售审批完成')
    expect(order.discount_amount).toBe(15)
    expect(order.total_amount).toBe(330)
    expect(order.items.map((item) => [item.product_name, item.quantity, item.unit_price])).toEqual([
      ['工业级螺丝刀套装', 3, 89],
      ['不锈钢扳手 12寸', 2, 39],
    ])

    // 同一草稿 PUT：改数量 + 优惠后仍为同一 id。
    await cell(page, 0, 'quantity').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('4')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'quantity')).toHaveText('4')
    await discountInput.fill('20')
    await discountInput.press('Tab')
    await expect(page.locator('.summary-row')).toContainText('货品金额 ¥ 434.00')
    await expect(page.locator('.summary-row')).toContainText('订单合计 ¥ 414.00')
    const updateFinished = page.waitForResponse(
      (response) => response.url().includes(`/api/sales-orders/${order.id}`) && response.request().method() === 'PUT' && response.ok(),
    )
    await page.locator('[data-test="save-sales"]').click()
    await updateFinished
    await expect(page.locator('.el-message--success').last()).toContainText(`销售单 ${orderNo} 已保存为草稿`)
    const afterUpdate = await apiGet(page, `/sales-orders/${order.id}`)
    expect(afterUpdate.id).toBe(order.id)
    expect(afterUpdate.items.map((item) => item.quantity)).toEqual([4, 2])
    expect(afterUpdate.discount_amount).toBe(20)
    expect(afterUpdate.total_amount).toBe(414)
    const stillOne = await apiGet(page, '/sales-orders?page=1&page_size=20')
    expect(stillOne.total).toBe(salesCountBefore + 1)

    // 提交审批；待审批/确认前库存未占用；财务跨角色通过后默认出库模式只确认+占用，不直接扣数量。
    await page.locator('[data-test="submit-sales"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('待审批')
    expect((await apiGet(page, `/sales-orders/${order.id}`)).status).toBe('pending')

    await relogin(page, FINANCE)
    await openSalesOrders(page)
    const approveRow = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
    await expect(approveRow).toContainText('待审批')
    await approveRow.getByRole('button', { name: '审批通过' }).click()
    await confirmMessageBox(page)
    await expect.poll(async () => (await apiGet(page, `/sales-orders/${order.id}`)).status).toBe('confirmed')
    const confirmed = await apiGet(page, `/sales-orders/${order.id}`)
    expect(confirmed.shipping_mode).toBe('outbound')
    expect(confirmed.outbounds).toEqual([])

    // 制单管理员完成订单（sales:manage），完成不扣库存（库存扣减仍由真实出库单负责）。
    await relogin(page, ADMIN)
    await openSalesOrders(page)
    const afterApproveStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterApproveStock, 'SKU-1001')).toBe(beforeOne)
    expect(qtyOf(afterApproveStock, 'SKU-1002')).toBe(beforeTwo)
    const logsAfterApprove = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=50`)
    expect(logsAfterApprove.items.filter((item) => item.biz_type === '销售出库' && item.ref_no === orderNo)).toHaveLength(0)
    const completeRow = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
    await expect(completeRow).toContainText('已确认')
    await completeRow.getByRole('button', { name: '完成订单' }).click()
    await confirmMessageBox(page)
    await expect.poll(async () => (await apiGet(page, `/sales-orders/${order.id}`)).status).toBe('completed')
    const completed = await apiGet(page, `/sales-orders/${order.id}`)
    expect(completed.items.map((item) => item.quantity)).toEqual([4, 2])
    expect(completed.discount_amount).toBe(20)
    expect(completed.total_amount).toBe(414)
    const approvals = await apiGet(page, `/sales-orders/${order.id}/approvals`)
    const text = JSON.stringify(approvals)
    expect(text).toContain('submit')
    expect(text).toContain('approve')
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'sales-completed.png') })
  })

  test('销售网格：非法数量/超额优惠即时校验、撤销重做、OCR 与成品新建入口', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await login(page, ADMIN)
    await openSalesOrders(page)
    await openNewWorkspace(page)
    await chooseFirstSelectOption(page, 'sales-customer')
    await expect(page.getByRole('button', { name: /拍照 \/ 上传单据识别/ }).last()).toBeVisible()
    await expect(page.getByRole('button', { name: '新建成品商品' })).toBeVisible()
    await cell(page, 0, 'product_sku').click()
    await pasteText(page, 'SKU-1001\t0\t89')
    await expect(cell(page, 0, 'quantity')).toHaveClass(/is-error/)
    await expect(page.locator('.error-list')).toContainText('必须为大于 0 的整数')
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'product_sku')).toHaveText('')
    await page.keyboard.press('Control+y')
    await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
    await expect(cell(page, 0, 'quantity')).toHaveText('0')
    // 优惠超过商品金额：保存前头信息校验拦截。
    await cell(page, 0, 'quantity').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('1')
    await page.keyboard.press('Enter')
    const discountInput = page.locator('[data-test="sales-discount"] input')
    await discountInput.fill('1000')
    await discountInput.press('Tab')
    await page.locator('[data-test="save-sales"]').click()
    await expect(page.locator('.el-alert--error').filter({ hasText: '优惠金额不能超过商品金额' })).toBeVisible()
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'sales-validation.png') })
  })
})
