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

async function apiPost(page, path, body = {}) {
  return page.evaluate(async ({ url, data }) => {
    const response = await fetch(`/api${url}`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${localStorage.getItem('erp_token')}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(data),
    })
    if (!response.ok) throw new Error(`${response.status} ${response.statusText} ${await response.text()}`)
    return response.json()
  }, { url: path, data: body })
}

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function openStocktakes(page) {
  await login(page, ADMIN)
  await page.goto('/#/warehouse-center?tab=stocktakes')
  await expect(page.getByRole('button', { name: '新建盘点单' })).toBeVisible()
  await expect(page.locator('.document-workspace')).toHaveCount(0)
}

async function chooseDialogWarehouse(page, text) {
  const dialog = page.locator('.el-dialog:visible')
  const select = dialog.locator('.el-select').first()
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

async function createStocktakeFromUi(page) {
  await page.getByRole('button', { name: '新建盘点单' }).click()
  const dialog = page.locator('.el-dialog:visible')
  await expect(dialog).toContainText('新建盘点单')
  await chooseDialogWarehouse(page, '主仓（上海）')
  await dialog.getByRole('button', { name: '生成盘点单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText(/^ST\d+$/)
  await expect(page.locator('.spreadsheet-table tbody tr').first()).toBeVisible()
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

async function openFirstDraft(page) {
  const link = page.getByRole('button', { name: '录入盘点' }).first()
  await expect(link).toBeVisible()
  await link.click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.spreadsheet-table tbody tr').first()).toBeVisible()
}

function stockQty(rows, sku, locationCode) {
  return Number(rows.find((item) => item.product_sku === sku && item.location_code === locationCode)?.quantity || 0)
}

test.describe.serial('混合式电子表格 — 库存盘点真实闭环', () => {
  test('从新建盘点单到粘贴实盘、本地草稿恢复、服务器草稿编辑、待审批、通过差异与库存调整', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    page.on('dialog', async (dialog) => dialog.accept())
    await openStocktakes(page)
    await createStocktakeFromUi(page)
    const stocktakeNo = (await page.locator('.workspace-no').textContent()).trim()
    expect(stocktakeNo).toMatch(/^ST\d+$/)

    const summaries = await apiGet(page, '/stocktakes?page=1&page_size=20')
    const stocktake = summaries.items.find((item) => item.stocktake_no === stocktakeNo)
    expect(stocktake).toBeTruthy()
    const detailBefore = await apiGet(page, `/stocktakes/${stocktake.id}?all_items=1`)
    expect(detailBefore.items.length).toBeGreaterThanOrEqual(4)
    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const stockBefore = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)

    const observed = []
    for (let index = 0; index < 3; index += 1) {
      const book = Number((await cell(page, index, 'book_qty').textContent()).trim())
      observed.push({
        sku: (await cell(page, index, 'product_sku').textContent()).trim(),
        name: (await cell(page, index, 'product_name').textContent()).trim(),
        location: (await cell(page, index, 'location_code').textContent()).trim(),
        book,
      })
    }
    expect(observed[1].book).toBeGreaterThanOrEqual(1)
    const firstCounts = [observed[0].book + 2, observed[1].book - 1, observed[2].book]

    // 在 Excel 中复制实盘数量一列，点击“实盘数量”首格后粘贴；三行保留为本地草稿。
    await cell(page, 0, 'actual_qty').click()
    await expect(cell(page, 0, 'actual_qty')).toHaveAttribute('data-active', 'true')
    await pasteText(page, firstCounts.join('\n'))
    await expect(cell(page, 0, 'actual_qty')).toHaveText(String(firstCounts[0]))
    await expect(cell(page, 1, 'actual_qty')).toHaveText(String(firstCounts[1]))
    await expect(cell(page, 2, 'diff_qty')).toHaveText('0')
    await expect(cell(page, 0, 'diff_qty')).toHaveText('+2')
    await expect(page.locator('.summary-row')).toContainText('差异 2 项 / 3 件')
    await expect(page.locator('.summary-row')).toContainText('已录入 3 /')
    await page.waitForFunction(() =>
      Object.keys(localStorage).some((key) => key.includes(':stocktake:') && localStorage.getItem(key)?.includes('items')),
    )

    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建盘点单' })).toBeVisible()
    await openFirstDraft(page)
    await expect(page.locator('[data-test="restore-stocktake-local"]')).toBeVisible()
    await page.locator('[data-test="restore-stocktake-local"]').click()
    await expect(cell(page, 0, 'actual_qty')).toHaveText(String(firstCounts[0]))
    await expect(cell(page, 1, 'actual_qty')).toHaveText(String(firstCounts[1]))
    await expect(page.locator('.summary-row')).toContainText('差异 2 项 / 3 件')

    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'stocktake-pasted.png') })

    // 保存真实服务器草稿，API 回读确认实盘数量和差异已持久化。
    await page.locator('[data-test="save-stocktake"]').click()
    await expect(page.locator('.el-message--success').last()).toContainText('已保存 3 项实盘数量到服务器草稿')
    let savedDetail = await apiGet(page, `/stocktakes/${stocktake.id}?all_items=1`)
    expect(savedDetail.status).toBe('draft')
    expect(savedDetail.items.slice(0, 3).map((item) => item.actual_qty)).toEqual(firstCounts)
    expect(savedDetail.items.slice(0, 3).map((item) => item.diff_qty)).toEqual([2, -1, 0])

    // 后端已有草稿更新 API：刷新后重新打开并在服务器草稿上继续编辑、再次保存。
    await page.reload({ waitUntil: 'domcontentloaded' })
    await openFirstDraft(page)
    await expect(cell(page, 0, 'actual_qty')).toHaveText(String(firstCounts[0]))
    const secondCounts = [observed[0].book + 1, observed[1].book - 1, observed[2].book]
    await cell(page, 0, 'actual_qty').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill(String(secondCounts[0]))
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'actual_qty')).toHaveText(String(secondCounts[0]))
    await expect(page.locator('.summary-row')).toContainText('差异 2 项 / 2 件')
    await page.locator('[data-test="save-stocktake"]').click()
    await expect(page.locator('.el-message--success').last()).toContainText('已保存 3 项实盘数量到服务器草稿')
    savedDetail = await apiGet(page, `/stocktakes/${stocktake.id}?all_items=1`)
    expect(savedDetail.items.slice(0, 3).map((item) => item.actual_qty)).toEqual(secondCounts)
    expect(savedDetail.items.slice(0, 3).map((item) => item.diff_qty)).toEqual([1, -1, 0])

    // 完成盘点：有差异且默认开启差异审批 -> pending，库存尚未变动。
    await page.locator('[data-test="complete-stocktake"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('待审批')
    await expect(page.locator('[data-test="approve-stocktake"]')).toBeVisible()
    let pendingDetail = await apiGet(page, `/stocktakes/${stocktake.id}?all_items=1`)
    expect(pendingDetail.status).toBe('pending')
    expect(pendingDetail.completed_at).toBeFalsy()
    expect((await apiGet(page, `/stocktakes/${stocktake.id}?all_items=1`)).adjustments || []).toHaveLength(0)
    let stockPending = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(stockQty(stockPending, observed[0].sku, observed[0].location)).toBe(observed[0].book)
    expect(stockQty(stockPending, observed[1].sku, observed[1].location)).toBe(observed[1].book)
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'stocktake-pending.png') })

    // 通过差异：后端写库存调整、生成调整单，库存变为实盘数量。
    await page.locator('[data-test="approve-stocktake"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已完成')
    await expect(page.locator('.adjust-list')).toBeVisible()
    const completedDetail = await apiGet(page, `/stocktakes/${stocktake.id}?all_items=1`)
    expect(completedDetail.status).toBe('completed')
    expect(completedDetail.completed_at).toBeTruthy()
    expect(completedDetail.adjustments.length).toBeGreaterThan(0)
    expect(completedDetail.items.slice(0, 3).map((item) => item.diff_qty)).toEqual([1, -1, 0])
    const stockAfter = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(stockQty(stockAfter, observed[0].sku, observed[0].location)).toBe(secondCounts[0])
    expect(stockQty(stockAfter, observed[1].sku, observed[1].location)).toBe(secondCounts[1])
    expect(stockQty(stockAfter, observed[2].sku, observed[2].location)).toBe(secondCounts[2])

    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(stocktakeNo)}&page=1&page_size=50`)
    expect(logs.items.filter((item) => item.biz_type === '盘点调整' && item.ref_no === stocktakeNo)).toHaveLength(2)
    expect(stockQty(stockBefore, observed[0].sku, observed[0].location)).toBe(observed[0].book)
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'stocktake-completed.png') })
  })

  test('盘点网格：自动补全定位、扫码 +1、非法实盘即时校验与本地撤销重做', async ({ page }) => {
    await openStocktakes(page)
    const warehouses = await apiGet(page, '/warehouses/options')
    const east = warehouses.find((item) => item.code === 'EAST')
    expect(east).toBeTruthy()
    // 使用后端真实创建接口建立华东分仓盘点草稿，列表刷新后从真实“录入盘点”入口进入。
    const draft = await apiPost(page, '/stocktakes', { warehouse_id: east.id, remark: 'E2E 扫码与校验用盘点' })
    expect(draft.stocktake_no).toMatch(/^ST\d+$/)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建盘点单' })).toBeVisible()
    await openFirstDraft(page)

    const skuRows = page.locator('.spreadsheet-cell[data-col="product_sku"]')
    const texts = await skuRows.allTextContents()
    const rowIndex = texts.findIndex((text) => text.trim() === 'SKU-1001')
    expect(rowIndex).toBeGreaterThanOrEqual(0)
    const book = Number((await cell(page, rowIndex, 'book_qty').textContent()).trim())
    expect(book).toBeGreaterThan(1)

    // 本地商品/库位自动补全：输入 SKU 后选中候选，自动定位到该行实盘数量单元格。
    const locate = page.getByPlaceholder('快速定位：SKU / 商品名 / 库位')
    await locate.fill('SKU-1001')
    const suggestion = page.locator('.el-autocomplete-suggestion li').filter({ hasText: 'SKU-1001' }).first()
    await expect(suggestion).toBeVisible()
    await suggestion.click()
    await expect(page.locator('.spreadsheet-cell.is-active')).toHaveAttribute('data-row', String(rowIndex))
    await expect(page.locator('.spreadsheet-cell.is-active')).toHaveAttribute('data-col', 'actual_qty')

    // 扫码枪/SKU 查询：该仓 SKU-1001 仅 E-01 一个库位，扫码后实盘 +1。
    const scanInput = page.getByPlaceholder('扫码盘点：每扫一次实盘 +1')
    await scanInput.fill('SKU-1001')
    await scanInput.press('Enter')
    await expect(cell(page, rowIndex, 'actual_qty')).toHaveText('1')
    await expect(page.locator('.scan-summary')).toContainText('本次扫码：1 种 / 1 件')

    // 非法实盘数量：整数规则即时拦截，错误面板可定位；Ctrl+Z 撤销回合法值。
    await cell(page, rowIndex, 'actual_qty').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('1.5')
    await page.keyboard.press('Enter')
    await expect(cell(page, rowIndex, 'actual_qty')).toHaveClass(/is-error/)
    await expect(page.locator('.error-list')).toContainText('必须为大于等于 0 的整数')
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('Control+z')
    await expect(cell(page, rowIndex, 'actual_qty')).toHaveText('1')
    await expect(cell(page, rowIndex, 'actual_qty')).not.toHaveClass(/is-error/)
    await page.keyboard.press('Control+y')
    await expect(cell(page, rowIndex, 'actual_qty')).toHaveText('1.5')
    await page.keyboard.press('Control+z')
    await expect(cell(page, rowIndex, 'actual_qty')).toHaveText('1')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'stocktake-scan-validation.png') })
  })
})
