import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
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

async function openInbounds(page) {
  await login(page, ADMIN)
  await page.goto('/#/warehouse-center?tab=inbounds')
  await expect(page.getByRole('button', { name: '新建入库单' })).toBeVisible()
  await expect(page.locator('.document-workspace')).toHaveCount(0)
}

async function openNewWorkspace(page) {
  await page.getByRole('button', { name: '新建入库单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('.spreadsheet-table tbody tr').first()).toBeVisible()
}

async function chooseSelect(page, testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await expect(select).toBeVisible()
  await select.click()
  const input = select.locator('input').first()
  const popperId = await input.getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

async function chooseFirstSelectOption(page, testId) {
  const select = page.locator(`[data-test="${testId}"]`)
  await expect(select).toBeVisible()
  if (testId === 'inbound-supplier') {
    await expect(select).toHaveAttribute('data-options-ready', '1')
  }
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

function quantityOf(rows, sku, locationCode) {
  return Number(rows.find((item) => item.product_sku === sku && item.location_code === locationCode)?.quantity || 0)
}

test.describe.serial('混合式电子表格 — 入库单真实闭环', () => {
  test('新建入库、粘贴多列、本地草稿恢复、新建/更新服务器草稿、确认入库与库存流水', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    page.on('dialog', async (dialog) => dialog.accept())
    await openInbounds(page)
    await openNewWorkspace(page)
    await chooseFirstSelectOption(page, 'inbound-supplier')
    await chooseSelect(page, 'inbound-warehouse', '华东分仓（苏州）')
    await chooseSelect(page, 'inbound-location', 'E-01')
    await page.getByPlaceholder('例如：随货同行单编号').fill('E2E 入库闭环 / 钢板与纸张')

    const warehouses = await apiGet(page, '/warehouses/options')
    const east = warehouses.find((item) => item.code === 'EAST')
    expect(east).toBeTruthy()
    const skus = ['RM-1001', 'RM-2001', 'RM-3001']
    const quantities = [5, 3, 2]
    const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${east.id}`)

    const tsv = [
      'RM-1001\t5\t42.5\t\t13\t2026-12-01\t2027-12-01\t钢板入库',
      'RM-2001\t3\t58\t\t13\t2026-12-02\t2027-12-02\t纸张入库',
      'RM-3001\t2\t26\t\t0\t\t\t橡胶入库',
    ].join('\n')
    await cell(page, 0, 'product_sku').click()
    await pasteText(page, tsv)
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(3)
    await expect(cell(page, 0, 'product_name')).toContainText('冷轧钢板 Q235')
    await expect(cell(page, 1, 'product_name')).toContainText('原木浆纸张 70g')
    await expect(cell(page, 2, 'product_name')).toContainText('丁腈橡胶原料')
    await expect(cell(page, 0, 'amount')).toHaveText('212.50')
    await expect(cell(page, 1, 'amount')).toHaveText('174.00')
    await expect(cell(page, 2, 'amount')).toHaveText('52.00')
    await expect(cell(page, 0, 'tax_rate')).toHaveText('13')
    await expect(cell(page, 0, 'production_date')).toHaveText('2026-12-01')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 438.50')
    await expect(page.locator('.summary-row')).toContainText('错误 0')

    // 本地草稿只属于新建中的表单，刷新后不会自动进入服务器。
    await page.waitForFunction(() =>
      Object.keys(localStorage).some((key) => key.endsWith(':inbound:new') && localStorage.getItem(key)?.includes('RM-3001')),
    )
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建入库单' })).toBeVisible()
    let listBefore = await apiGet(page, '/inbounds?page=1&page_size=20')
    expect(listBefore.total).toBe(0)
    await openNewWorkspace(page)
    await expect(page.locator('[data-test="restore-inbound-local"]')).toBeVisible()
    await page.locator('[data-test="restore-inbound-local"]').click()
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(3)
    await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
    await expect(cell(page, 2, 'product_sku')).toHaveText('RM-3001')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 438.50')
    await expect(page.locator('[data-test="inbound-warehouse"]')).toContainText('华东分仓')

    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'inbound-pasted.png') })

    await page.locator('[data-test="save-inbound"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^RK\d+$/)
    const inboundNo = (await page.locator('.workspace-no').textContent()).trim()
    const list = await apiGet(page, `/inbounds?keyword=${encodeURIComponent(inboundNo)}&page=1&page_size=20`)
    expect(list.total).toBe(1)
    const savedOrder = list.items[0]
    expect(savedOrder.status).toBe('draft')
    expect(savedOrder.warehouse_name).toContain('华东分仓')
    expect(savedOrder.location_code).toBe('E-01')
    expect(savedOrder.total_amount).toBe(438.5)
    expect(savedOrder.remark).toBe('E2E 入库闭环 / 钢板与纸张')
    expect(savedOrder.ocr_status).toBe('manual')
    const savedDetail = await apiGet(page, `/inbounds/${savedOrder.id}`)
    expect(savedDetail.items.map((item) => item.product_sku)).toEqual(skus)
    expect(savedDetail.items.map((item) => item.quantity)).toEqual(quantities)
    expect(savedDetail.items.map((item) => item.unit_price)).toEqual([42.5, 58, 26])
    expect(savedDetail.items.map((item) => item.tax_rate)).toEqual([13, 13, 0])
    expect(savedDetail.items.map((item) => String(item.production_date || '').slice(0, 10))).toEqual(['2026-12-01', '2026-12-02', ''])
    await expect(page.locator('[data-test="confirm-inbound"]')).toBeVisible()

    // 服务器草稿 PUT：刷新后从列表“编辑”重新打开，改数量后保存，不新建第二张单。
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建入库单' })).toBeVisible()
    await page.getByRole('button', { name: '编辑' }).first().click()
    await expect(page.locator('.document-workspace')).toBeVisible()
    await expect(page.locator('.workspace-no')).toHaveText(inboundNo)
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(3)
    await cell(page, 0, 'quantity').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('6')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'quantity')).toHaveText('6')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 481.00')
    await page.locator('[data-test="save-inbound"]').click()
    await expect(page.locator('.el-message--success').last()).toContainText(`入库单 ${inboundNo} 已保存为草稿`)
    const afterUpdate = await apiGet(page, `/inbounds/${savedOrder.id}`)
    expect(afterUpdate.id).toBe(savedOrder.id)
    expect(afterUpdate.items.map((item) => item.quantity)).toEqual([6, 3, 2])
    expect(afterUpdate.total_amount).toBe(481)
    const stillOne = await apiGet(page, '/inbounds?page=1&page_size=20')
    expect(stillOne.total).toBe(1)

    // 确认入库：后端增加库存、写流水；草稿阶段库存不变。
    const stockBeforeConfirm = await apiGet(page, `/transfers/source-stock?warehouse_id=${east.id}`)
    for (const sku of skus) {
      expect(quantityOf(stockBeforeConfirm, sku, 'E-01')).toBe(quantityOf(beforeStock, sku, 'E-01'))
    }
    await page.locator('[data-test="confirm-inbound"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已入库')
    const confirmedDetail = await apiGet(page, `/inbounds/${savedOrder.id}`)
    expect(confirmedDetail.status).toBe('confirmed')
    expect(confirmedDetail.confirmed_at).toBeTruthy()
    expect(confirmedDetail.items.map((item) => item.quantity)).toEqual([6, 3, 2])
    const stockAfter = await apiGet(page, `/transfers/source-stock?warehouse_id=${east.id}`)
    for (const [index, sku] of skus.entries()) {
      expect(quantityOf(stockAfter, sku, 'E-01')).toBe(quantityOf(beforeStock, sku, 'E-01') + quantities[index] + (index === 0 ? 1 : 0))
    }
    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(inboundNo)}&page=1&page_size=50`)
    const inboundLogs = logs.items.filter((item) => item.biz_type === '入库单' && item.ref_no === inboundNo)
    expect(inboundLogs).toHaveLength(3)
    expect(inboundLogs.map((item) => item.product_sku).sort()).toEqual([...skus].sort())
    expect(inboundLogs.reduce((sum, item) => sum + Number(item.change_qty || 0), 0)).toBe(11)
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'inbound-confirmed.png') })
  })

  test('入库网格：扫码批量录入、非法数量即时校验、撤销重做与 OCR 入口保留', async ({ page }) => {
    await openInbounds(page)
    await openNewWorkspace(page)
    await chooseFirstSelectOption(page, 'inbound-supplier')
    await expect(page.getByRole('button', { name: /拍照 \/ 上传单据识别/ }).last()).toBeVisible()
    await expect(page.getByRole('button', { name: '新建原料商品' })).toBeVisible()

    const scanInput = page.getByPlaceholder('连续扫码：扫完点「应用到明细」')
    await scanInput.fill('RM-1001')
    await scanInput.press('Enter')
    await expect(page.locator('.scan-batch')).toContainText('冷轧钢板 Q235 × 1')
    await page.getByRole('button', { name: '应用到明细' }).click()
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
    await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
    await expect(cell(page, 0, 'unit_price')).toHaveText('42')
    await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 42.00')

    // 非法数量即时拦截；本地 Ctrl+Z / Ctrl+Y 撤销重做。
    await cell(page, 0, 'quantity').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('0')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'quantity')).toHaveClass(/is-error/)
    await expect(page.locator('.error-list')).toContainText('必须为大于 0 的整数')
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'quantity')).toHaveText('1')
    await expect(cell(page, 0, 'quantity')).not.toHaveClass(/is-error/)
    await page.keyboard.press('Control+y')
    await expect(cell(page, 0, 'quantity')).toHaveText('0')
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'quantity')).toHaveText('1')

    // 日期格式同样即时校验（不改后端规则）。
    await cell(page, 0, 'production_date').dblclick()
    await expect(editor).toBeVisible()
    await editor.fill('2026/12/01')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'production_date')).toHaveClass(/is-error/)
    await expect(page.locator('.error-list')).toContainText('YYYY-MM-DD')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'inbound-validation.png') })
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'production_date')).toHaveText('')
    await expect(cell(page, 0, 'production_date')).not.toHaveClass(/is-error/)
  })
})
