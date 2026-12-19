import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const RUN = `${Date.now().toString(36).slice(-6)}`
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/BOM_EXCEL_CUSTOM_FIELDS')

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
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

async function chooseSelect(page, testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await expect(select).toBeVisible()
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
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

async function scrollGridTo(page, position) {
  await page.evaluate((where) => {
    const scroller = document.querySelector('.spreadsheet-scroll')
    scroller.scrollTop = where === 'bottom' ? scroller.scrollHeight : 0
  }, position)
}

test('BOM 网格 5000 行：列设置后仍保持虚拟滚动，底部行与行号/真实值不错位', async ({ page, context }) => {
  test.setTimeout(150_000)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  mkdirSync(QA_DIR, { recursive: true })
  await login(page, ADMIN)
  // 清理/停用遗留的 E2E 自定义字段，避免必填校验干扰大表虚拟滚动性能断言
  const existingFields = await apiGet(page, '/bom-custom/fields?include_disabled=1')
  for (const field of existingFields.items) {
    if (field.status === 'active' && String(field.code).startsWith('e2e_')) {
      await apiRequest(page, 'PUT', `/bom-custom/fields/${field.id}`, { status: 'disabled' })
    }
  }
  const parent = await apiRequest(page, 'POST', '/products/quick', {
    name: `E2E 大表成品 ${RUN}`, spec: '', unit: '件', product_type: 'finished_good', cost_price: 10, sale_price: 20,
  })
  const raw = await apiRequest(page, 'POST', '/products/quick', {
    name: `E2E 大表原料 ${RUN}`, spec: '', unit: '个', product_type: 'raw_material', cost_price: 1, sale_price: 2,
  })

  await page.goto('/#/bom-center?tab=list')
  await expect(page.getByRole('button', { name: '新建 BOM' })).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: '新建 BOM' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('[data-test="bom-product"]')).toHaveAttribute('data-products-ready', '1')
  await chooseSelect(page, 'bom-product', parent.sku)

  // 粘贴 5000 行真实原料 + 合法用量（走真实前端粘贴模型，不使用 mock）
  const total = 5000
  const text = Array.from({ length: total }, () => `${raw.sku}\t1`).join('\n')
  const startedAt = Date.now()
  await page.locator('.spreadsheet-cell[data-row="0"][data-col="product_sku"]').click()
  await pasteText(page, text)
  await expect(page.locator('.summary-row')).toContainText(`子件 ${total} 行`, { timeout: 60_000 })
  const pasteMs = Date.now() - startedAt
  expect(pasteMs).toBeLessThan(60_000)

  const metricsOf = () => page.evaluate(() => ({
    domCells: document.querySelectorAll('.spreadsheet-cell').length,
    domRows: document.querySelectorAll('.spreadsheet-table tbody tr[role="row"]').length,
    spacerRows: document.querySelectorAll('.virtual-spacer').length,
    ariaRowcount: Number(document.querySelector('.spreadsheet-root')?.getAttribute('aria-rowcount') || 0),
    scrollHeight: document.querySelector('.spreadsheet-scroll')?.scrollHeight || 0,
    clientHeight: document.querySelector('.spreadsheet-scroll')?.clientHeight || 0,
  }))
  const before = await metricsOf()
  expect(before.ariaRowcount).toBe(total + 1)
  expect(before.domCells).toBeLessThan(1000)
  expect(before.domRows).toBeLessThan(120)
  expect(before.spacerRows).toBeGreaterThanOrEqual(1)
  expect(before.scrollHeight).toBeGreaterThan(before.clientHeight)
  await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="product_sku"]')).toHaveText(raw.sku)
  await expect(page.locator('.spreadsheet-cell[data-row="4999"][data-col="product_sku"]')).toHaveCount(0)

  // 列设置：隐藏备注、上移工序、固定物料名称
  await page.locator('[data-test="bom-column-settings"]').click()
  const panel = page.locator('[data-test="column-settings-panel"]')
  await expect(panel).toBeVisible()
  await panel.locator('[data-test="column-visible-remark"]').click()
  await panel.locator('[data-test="column-up-process_name"]').click()
  await panel.locator('[data-test="column-fixed-product_name"]').click()
  await page.locator('.el-drawer__close-btn:visible').click()
  await expect(panel).toBeHidden()
  await expect(page.locator('.spreadsheet-table thead th[data-col="remark"]')).toHaveCount(0)
  const headers = await page.locator('.spreadsheet-table thead th').allTextContents()
  expect(headers.findIndex((value) => value.includes('工序'))).toBeLessThan(headers.findIndex((value) => value.includes('损耗率')))
  await expect(page.locator('.spreadsheet-table thead th').filter({ hasText: '物料名称' }).first()).toHaveClass(/is-left-fixed/)

  const after = await metricsOf()
  expect(after.ariaRowcount).toBe(total + 1)
  expect(after.domCells).toBeLessThan(1000)
  expect(after.domRows).toBeLessThan(120)
  expect(after.spacerRows).toBeGreaterThanOrEqual(1)

  // 滚到底部：第 5000 行仍渲染真实值且索引正确
  await scrollGridTo(page, 'bottom')
  await expect(page.locator('.spreadsheet-cell[data-row="4999"][data-col="product_sku"]')).toBeVisible()
  await expect(page.locator('.spreadsheet-cell[data-row="4999"][data-col="product_sku"]')).toHaveText(raw.sku)
  await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="product_sku"]')).toHaveCount(0)
  const bottom = await metricsOf()
  expect(bottom.domCells).toBeLessThan(1000)
  expect(bottom.spacerRows).toBeGreaterThanOrEqual(1)
  await page.screenshot({ path: resolve(QA_DIR, 'bom-virtual-scroll.png') })

  // 回到顶部：首行仍为同一条真实原料，虚拟窗口回收底部行
  await scrollGridTo(page, 'top')
  await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="product_sku"]')).toHaveText(raw.sku)
  await expect(page.locator('.spreadsheet-cell[data-row="4999"][data-col="product_sku"]')).toHaveCount(0)
  expect((await metricsOf()).domCells).toBeLessThan(1000)
})
