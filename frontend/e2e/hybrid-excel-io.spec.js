import { expect, test } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/HYBRID_ERP')
const FIXTURE = resolve(HERE, 'fixtures/purchase-items-import.xlsx')

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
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

async function chooseMapping(page, targetLabel, sourceLabel) {
  const row = page.locator('.mapping-row').filter({ hasText: targetLabel }).first()
  const select = row.locator('.el-select')
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: sourceLabel }).first()
  await expect(option).toBeVisible()
  await option.click()
}

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

test('真实 XLSX 文件导入导出：上传自定义表头→字段映射→真实商品自动补全进采购网格→后端保存；导出当前列 XLSX 可被后端重新解析', async ({ page }) => {
  await login(page)
  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '新建采购单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await chooseFirstSelectOption(page, 'purchase-supplier')

  const chooserPromise = page.waitForEvent('filechooser')
  await page.locator('[data-test="excel-import"]').click()
  const chooser = await chooserPromise
  await chooser.setFiles(FIXTURE)
  const dialog = page.locator('.el-dialog').filter({ hasText: 'Excel 导入字段映射' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('purchase-items-import.xlsx')
  await expect(dialog).toContainText('2 行数据')
  await expect(dialog).toContainText('4 列')
  await expect(dialog.locator('.mapping-row')).toHaveCount(3)

  // 自定义表头不会自动匹配，显式映射到真实网格列。
  await chooseMapping(page, '物料编码', '物料编号（第 1 列）')
  await chooseMapping(page, '数量', '订购数量（第 2 列）')
  await chooseMapping(page, '单价', '含税单价（第 3 列）')
  await expect(page.locator('[data-test="apply-excel-import"]')).toBeEnabled()
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'excel-import-mapping.png') })

  await page.locator('[data-test="apply-excel-import"]').click()
  await expect(dialog).toBeHidden()
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
  await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
  await expect(cell(page, 1, 'product_sku')).toHaveText('RM-2001')
  await expect(cell(page, 0, 'product_name')).toContainText('冷轧钢板 Q235')
  await expect(cell(page, 1, 'product_name')).toContainText('原木浆纸张 70g')
  await expect(cell(page, 0, 'quantity')).toHaveText('4')
  await expect(cell(page, 1, 'quantity')).toHaveText('2')
  await expect(cell(page, 0, 'unit_price')).toHaveText('42')
  await expect(cell(page, 1, 'unit_price')).toHaveText('58')
  await expect(cell(page, 0, 'amount')).toHaveText('168.00')
  await expect(cell(page, 1, 'amount')).toHaveText('116.00')
  await expect(page.locator('.summary-row')).toContainText('金额合计 ¥ 284.00')
  await expect(page.locator('.summary-row')).toContainText('错误 0')
  await page.screenshot({ path: resolve(QA_DIR, 'excel-import-applied.png') })

  // 导出真实 .xlsx，并保存为 QA 证据；再用后端解析下载文件验证是可读的真实 XLSX。
  const downloadPromise = page.waitForEvent('download')
  await page.locator('[data-test="excel-export"]').click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toMatch(/^purchase-order-items-\d{14}\.xlsx$/)
  const savedXlsx = resolve(QA_DIR, 'purchase-order-items.xlsx')
  await download.saveAs(savedXlsx)
  const base64 = readFileSync(savedXlsx).toString('base64')
  const roundtrip = await page.evaluate(async ({ base64, name }) => {
    const binary = atob(base64)
    const bytes = new Uint8Array(binary.length)
    for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
    const form = new FormData()
    form.append('file', new File([bytes], name, { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }))
    const response = await fetch('/api/spreadsheet-io/parse', {
      method: 'POST',
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
      body: form,
    })
    return { status: response.status, data: await response.json() }
  }, { base64, name: download.suggestedFilename() })
  expect(roundtrip.status).toBe(200)
  expect(roundtrip.data.sheet_name).toBe('采购订单明细')
  expect(roundtrip.data.row_count).toBe(2)
  expect(roundtrip.data.headers).toEqual(['物料编码', '物料名称', '单位', '数量', '单价', '金额', '识别置信度'])
  const skuIndex = roundtrip.data.headers.indexOf('物料编码')
  const quantityIndex = roundtrip.data.headers.indexOf('数量')
  const priceIndex = roundtrip.data.headers.indexOf('单价')
  expect(skuIndex).toBeGreaterThanOrEqual(0)
  expect(roundtrip.data.rows.map((row) => [row[skuIndex], Number(row[quantityIndex]), Number(row[priceIndex])])).toEqual([
    ['RM-1001', 4, 42],
    ['RM-2001', 2, 58],
  ])

  const createdResponse = page.waitForResponse(
    (response) => response.url().endsWith('/api/purchase-orders') && response.request().method() === 'POST' && response.ok(),
  )
  await page.locator('[data-test="save-purchase"]').click()
  const created = await (await createdResponse).json()
  expect(created.status).toBe('draft')
  expect(created.items.map((item) => [item.product_name, item.quantity, item.unit_price])).toEqual([
    ['冷轧钢板 Q235', 4, 42],
    ['原木浆纸张 70g', 2, 58],
  ])
  expect(created.total_amount).toBe(284)
  await expect(page.locator('.workspace-no')).toHaveText(created.order_no)
})
