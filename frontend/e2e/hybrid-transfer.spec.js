import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const WAREHOUSE = { username: 'wh01', password: '123456' }
const SALES = { username: 'sales01', password: '123456' }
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

async function openTransferWorkspace(page) {
  await login(page, ADMIN)
  await page.goto('/#/warehouse-center?tab=transfers')
  await expect(page.getByRole('button', { name: '新建调拨单' })).toBeVisible()
  await page.getByRole('button', { name: '新建调拨单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
}

async function chooseOption(page, testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await select.click()
  // 使用当前 select 的 aria-controls 精确定位自己的 popper，避免关闭动画中的旧 popper 干扰。
  const input = select.locator('input').first()
  const popperId = await input.getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

async function fillTransferHeader(page) {
  await chooseOption(page, 'from-warehouse', '主仓（上海）')
  await expect(page.locator('.source-summary')).not.toContainText('加载中')
  await chooseOption(page, 'to-warehouse', '华东分仓（苏州）')
  await expect(page.locator('.source-summary')).toContainText('调出仓可用库存行')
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

function qty(rows, sku, locationCode) {
  return Number(rows.find((item) => item.product_sku === sku && item.location_code === locationCode)?.quantity || 0)
}

test.describe.serial('混合式电子表格 — 库存调拨真实闭环', () => {
  test('粘贴多行多列、恢复本地草稿、保存服务器草稿并完成真实调拨库存闭环', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const dialogs = []
    page.on('dialog', async (dialog) => {
      dialogs.push(dialog.message())
      await dialog.accept()
    })
    await openTransferWorkspace(page)

    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const east = warehouses.find((item) => item.code === 'EAST')
    expect(main).toBeTruthy()
    expect(east).toBeTruthy()
    const skus = ['SKU-1001', 'SKU-1002', 'SKU-1003']
    const quantities = [2, 3, 1]
    const mainBefore = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const eastBefore = await apiGet(page, `/transfers/source-stock?warehouse_id=${east.id}`)
    const before = Object.fromEntries(
      skus.map((sku) => [
        sku,
        {
          source: qty(mainBefore, sku, 'A-01'),
          target: qty(eastBefore, sku, 'E-01'),
        },
      ]),
    )
    for (const sku of skus) {
      expect(before[sku].source).toBeGreaterThan(quantities[skus.indexOf(sku)])
    }

    await fillTransferHeader(page)
    await cell(page, 0, 'product_sku').click()
    await expect(cell(page, 0, 'product_sku')).toHaveAttribute('data-active', 'true')
    await pasteText(
      page,
      [
        'SKU-1001\tA-01\t2\tE-01',
        'SKU-1002\tA-01\t3\tE-01',
        'SKU-1003\tA-01\t1\tE-01',
      ].join('\n'),
    )
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(3)
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
    await expect(cell(page, 1, 'product_name')).toContainText('不锈钢扳手 12寸')
    await expect(cell(page, 2, 'product_name')).toContainText('电动螺丝批')
    await expect(cell(page, 0, 'from_location_code')).toHaveText('A-01')
    await expect(cell(page, 2, 'to_location_code')).toHaveText('E-01')
    await expect(page.locator('.summary-row')).toContainText('错误 0')
    await expect(page.locator('.summary-row')).toContainText('调拨数量合计 6')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'transfer-grid-pasted.png') })

    // 自动保存的是本地恢复草稿，不是服务器单据。
    await page.waitForFunction(() =>
      Object.keys(localStorage).some((key) => key.startsWith('ai-erp:spreadsheet-draft:') && localStorage.getItem(key)?.includes('SKU-1003')),
    )
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建调拨单' })).toBeVisible()
    let transfers = await apiGet(page, '/transfers?page=1&page_size=1')
    expect(transfers.total).toBe(0)
    await page.getByRole('button', { name: '新建调拨单' }).click()
    await expect(page.locator('[data-test="restore-local-draft"]')).toBeVisible()
    await page.locator('[data-test="restore-local-draft"]').click()
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(3)
    await expect(cell(page, 1, 'product_name')).toContainText('不锈钢扳手 12寸')
    await expect(cell(page, 2, 'quantity')).toHaveText('1')

    await page.locator('[data-test="save-transfer-draft"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^TR\d+$/)
    const transferNo = (await page.locator('.workspace-no').textContent()).trim()
    transfers = await apiGet(page, `/transfers?keyword=${encodeURIComponent(transferNo)}&page=1&page_size=10`)
    expect(transfers.total).toBe(1)
    const order = transfers.items[0]
    expect(order.status).toBe('draft')
    expect(order.items).toHaveLength(3)
    expect(order.items.map((item) => [item.product_sku, item.quantity, item.from_location_code, item.to_location_code])).toEqual([
      ['SKU-1001', 2, 'A-01', 'E-01'],
      ['SKU-1002', 3, 'A-01', 'E-01'],
      ['SKU-1003', 1, 'A-01', 'E-01'],
    ])
    await expect(page.locator('[data-test="send-transfer"]')).toBeVisible()
    await page.locator('[data-test="send-transfer"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('在途')
    await expect(page.locator('[data-test="complete-transfer"]')).toBeVisible()

    const mainAfterSend = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const eastAfterSend = await apiGet(page, `/transfers/source-stock?warehouse_id=${east.id}`)
    for (const [index, sku] of skus.entries()) {
      expect(qty(mainAfterSend, sku, 'A-01')).toBe(before[sku].source - quantities[index])
      expect(qty(eastAfterSend, sku, 'E-01')).toBe(before[sku].target)
    }

    await page.locator('[data-test="complete-transfer"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已完成')
    await page.screenshot({ path: resolve(QA_DIR, 'transfer-completed.png') })
    const mainAfterComplete = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const eastAfterComplete = await apiGet(page, `/transfers/source-stock?warehouse_id=${east.id}`)
    for (const [index, sku] of skus.entries()) {
      expect(qty(mainAfterComplete, sku, 'A-01')).toBe(before[sku].source - quantities[index])
      expect(qty(eastAfterComplete, sku, 'E-01')).toBe(before[sku].target + quantities[index])
    }
    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(transferNo)}&page=1&page_size=50`)
    expect(logs.items.filter((item) => item.biz_type === '调拨出库' && item.ref_no === transferNo)).toHaveLength(3)
    expect(logs.items.filter((item) => item.biz_type === '调拨入库' && item.ref_no === transferNo)).toHaveLength(3)
    const detail = await apiGet(page, `/transfers/${order.id}`)
    expect(detail.status).toBe('completed')
    expect(detail.total_qty).toBe(6)
    expect(dialogs.length).toBeGreaterThanOrEqual(0)
  })

  test('键盘导航、自动补全、单元格校验、撤销重做、复制与多单元格删除可用', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await openTransferWorkspace(page)
    await fillTransferHeader(page)

    // 双击进入编辑，输入真实物料编码，从候选中显式选择唯一匹配。
    const productCell = cell(page, 0, 'product_sku')
    await productCell.dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('SKU-1001')
    await expect(page.locator('.spreadsheet-suggestion')).toHaveCount(1)
    await page.locator('.spreadsheet-suggestion').click()
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
    await expect(page.locator('.spreadsheet-root')).toBeFocused()

    // Tab 移动到只读列，方向键继续移动到源库位。
    await page.keyboard.press('Tab')
    await expect(page.locator('.spreadsheet-cell.is-active')).toHaveAttribute('data-col', 'product_name')
    await page.keyboard.press('ArrowRight')
    await expect(page.locator('.spreadsheet-cell.is-active')).toHaveAttribute('data-col', 'unit')
    await page.keyboard.press('ArrowRight')
    await expect(page.locator('.spreadsheet-cell.is-active')).toHaveAttribute('data-col', 'from_location_code')
    await page.keyboard.press('Enter')
    await expect(editor).toBeVisible()
    await editor.fill('A-01')
    await expect(page.locator('.spreadsheet-suggestion')).toHaveCount(1)
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'from_location_code')).toHaveText('A-01')
    const available = Number((await cell(page, 0, 'available').textContent()).trim())
    expect(available).toBeGreaterThan(1)

    // 移到数量列，输入超过可用库存的数量，错误必须定位到该单元格。
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('ArrowRight')
    await expect(page.locator('.spreadsheet-cell.is-active')).toHaveAttribute('data-col', 'quantity')
    await page.keyboard.press('Enter')
    await editor.fill(String(available + 1))
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'quantity')).toHaveClass(/is-error/)
    await expect(page.locator('.error-list')).toContainText('不能超过')
    await expect(page.locator('.error-list')).toContainText('第 1 行')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'transfer-validation-error.png') })

    // 直接键入覆盖为合法数量，再验证撤销/重做只在本地编辑历史内。
    await page.keyboard.type('2')
    await expect(editor).toBeVisible()
    await expect(editor).toHaveValue('2')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'quantity')).toHaveText('2')
    await expect(cell(page, 0, 'quantity')).not.toHaveClass(/is-error/)
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'quantity')).toHaveText(String(available + 1))
    await expect(cell(page, 0, 'quantity')).toHaveClass(/is-error/)
    await page.keyboard.press('Control+y')
    await expect(cell(page, 0, 'quantity')).toHaveText('2')
    await expect(cell(page, 0, 'quantity')).not.toHaveClass(/is-error/)

    // 选择从物料编码到数量的连续多列，Ctrl+C 复制为 TSV。
    await cell(page, 0, 'product_sku').click()
    await cell(page, 0, 'quantity').click({ modifiers: ['Shift'] })
    await expect(page.locator('.spreadsheet-cell.is-selected')).toHaveCount(6)
    await page.keyboard.press('Control+c')
    const copied = await page.evaluate(() => navigator.clipboard.readText())
    expect(copied).toContain('SKU-1001\t工业级螺丝刀套装\t套\tA-01\t')
    expect(copied.trimEnd().endsWith('\t2')).toBeTruthy()
    await page.locator('.spreadsheet-root').focus()

    // Delete 清空选区内的可编辑单元格；依赖字段随物料编码清空补丁一起失效；撤销恢复全部。
    await page.keyboard.press('Delete')
    await expect(cell(page, 0, 'product_sku')).toHaveText('')
    await expect(cell(page, 0, 'from_location_code')).toHaveText('')
    await expect(cell(page, 0, 'quantity')).toHaveText('')
    await expect(page.locator('.summary-row')).not.toContainText('错误 0')
    await page.keyboard.press('Control+z')
    await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
    await expect(cell(page, 0, 'from_location_code')).toHaveText('A-01')
    await expect(cell(page, 0, 'quantity')).toHaveText('2')

    // 只读单元格本身不能被 Delete 编辑。
    await cell(page, 0, 'product_name').click()
    await page.keyboard.press('Delete')
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')

    // 只剩 1 行时仍然符合必填/数量规则；最终任意错误阻止后端保存（此处只检查校验状态）。
    await expect(page.locator('.summary-row')).toContainText('错误 0')
  })

  test('无调拨管理权限的销售账号不显示新建入口，真实仓管账号可以打开工作空间', async ({ page, context }) => {
    await login(page, SALES)
    await page.goto('/#/warehouse-center?tab=transfers')
    await page.waitForTimeout(600)
    await expect(page.locator('.document-workspace')).toHaveCount(0)
    expect(await page.getByRole('button', { name: '新建调拨单' }).count()).toBe(0)

    await context.clearCookies()
    await page.evaluate(() => localStorage.clear())
    await login(page, WAREHOUSE)
    await page.goto('/#/warehouse-center?tab=transfers')
    await expect(page.getByRole('button', { name: '新建调拨单' })).toBeVisible()
    await page.getByRole('button', { name: '新建调拨单' }).click()
    await expect(page.locator('.document-workspace')).toBeVisible()

    // 复用现有扫码枪输入组件：条码/SKU 查询真实商品，命中后直接回填当前网格行。
    await chooseOption(page, 'from-warehouse', '华东分仓（苏州）')
    await expect(page.locator('.source-summary')).not.toContainText('加载中')
    await chooseOption(page, 'to-warehouse', '主仓（上海）')
    const scanInput = page.getByPlaceholder('扫码/输入物料条码回车添加，或在网格直接录入')
    await scanInput.fill('SKU-1001')
    await scanInput.press('Enter')
    await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
    await expect(cell(page, 0, 'from_location_code')).toHaveText('E-01')
    await expect(page.locator('.summary-row')).toContainText('明细 1 / 50 行')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'transfer-scan-filled.png') })
  })
})
