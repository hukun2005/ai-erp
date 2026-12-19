import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')
const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function apiGet(page, path) {
  return page.evaluate(async (path) => {
    const response = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` } })
    if (!response.ok) throw new Error(`${response.status} ${path}`)
    return response.json()
  }, path)
}

test('AI 识别置信度进网格：后端 confidence 合同由真实页面消费，高置信行正常、低置信行黄色警告且不阻止保存', async ({ page }) => {
  await login(page)
  const suppliers = await apiGet(page, '/suppliers/all')
  const products = await apiGet(page, '/products?keyword=RM-&page=1&page_size=100')
  const rawOne = products.items.find((item) => item.sku === 'RM-1001')
  const rawTwo = products.items.find((item) => item.sku === 'RM-2001')
  expect(rawOne && rawTwo).toBeTruthy()

  // 真实视觉模型需要外部 Key；用 Playwright 拦截 /api/vision/recognize 返回符合后端 confidence 合同的响应，
  // 页面其余商品查询/校验/保存全部走真实后端。
  const recognized = {
    doc_type: 'purchase_order',
    doc_label: '采购订单',
    partner: { kind: 'supplier', id: suppliers[0].id, name: suppliers[0].name, raw_name: suppliers[0].name, candidates: [] },
    supplier_id: suppliers[0].id,
    supplier_name: suppliers[0].name,
    doc_no: 'MOCK-SCAN-001',
    receipt_date: '2026-12-19',
    total_amount: 284,
    total_check: { document_total: 284, items_total: 284, diff: 0, ok: true },
    items: [
      {
        line_no: 1,
        product_id: rawOne.id,
        product_name: rawOne.name,
        product_sku: rawOne.sku,
        raw_name: rawOne.name,
        raw_sku: rawOne.sku,
        raw_spec: '',
        raw_unit: rawOne.unit,
        quantity: 4,
        unit_price: 42,
        amount: 168,
        match_status: 'matched',
        candidates: [{ product_id: rawOne.id, score: 95, name: rawOne.name, sku: rawOne.sku }],
        confidence: { product_match: 95, fields: { name: 95, quantity: 95, unit_price: 95 }, overall: 95, uncertain_fields: [], basis: 'heuristic_v1' },
        remark: '',
      },
      {
        line_no: 2,
        product_id: rawTwo.id,
        product_name: rawTwo.name,
        product_sku: rawTwo.sku,
        raw_name: rawTwo.name,
        raw_sku: rawTwo.sku,
        raw_spec: '',
        raw_unit: rawTwo.unit,
        quantity: 2,
        unit_price: 58,
        amount: 116,
        match_status: 'matched',
        candidates: [{ product_id: rawTwo.id, score: 92, name: rawTwo.name, sku: rawTwo.sku }],
        confidence: { product_match: 92, fields: { name: 95, quantity: 44, unit_price: 95 }, overall: 55, uncertain_fields: ['quantity'], basis: 'heuristic_v1' },
        remark: '',
      },
    ],
    warnings: ['这些字段字迹不清晰：items[1].quantity（数量，请核对）'],
    confidence_basis: 'heuristic_v1：候选评分 + 模型 uncertain 标记的启发式估算，不是校准概率',
    ocr_status: 'recognized',
  }
  let recognizeRequestCount = 0
  await page.route('**/api/vision/recognize', async (route) => {
    recognizeRequestCount += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(recognized) })
  })

  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '新建采购单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  const fileInput = page.locator('.doc-recognize input[type="file"]')
  await fileInput.setInputFiles({ name: 'mock-purchase-note.png', mimeType: 'image/png', buffer: Buffer.from('not-a-real-image-e2e-mock') })
  await page.getByRole('button', { name: '识别 1 页' }).click()
  await expect.poll(() => recognizeRequestCount).toBe(1)

  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
  await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
  await expect(cell(page, 1, 'product_sku')).toHaveText('RM-2001')
  await expect(cell(page, 0, 'recognition_confidence')).toHaveText('综合 95% · 匹配 95%')
  await expect(cell(page, 1, 'recognition_confidence')).toHaveText('综合 55% · 匹配 92%')
  await expect(cell(page, 0, 'recognition_confidence')).not.toHaveClass(/is-warning/)
  await expect(cell(page, 1, 'recognition_confidence')).toHaveClass(/is-warning/)
  await expect(page.locator('.error-list')).toContainText('识别置信度 55%（低于60）')
  await expect(page.locator('.error-list')).toContainText('请核对 数量')
  await expect(page.locator('.error-list')).toContainText('警告不阻止保存')
  await expect(page.locator('.summary-row')).toContainText('错误 0')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'ai-confidence-grid.png') })

  // 警告不阻止真实后端保存草稿。
  const saveFinished = page.waitForResponse(
    (response) => response.url().endsWith('/api/purchase-orders') && response.request().method() === 'POST' && response.ok(),
  )
  await page.locator('[data-test="save-purchase"]').click()
  const created = await (await saveFinished).json()
  expect(created.status).toBe('draft')
  expect(created.total_amount).toBe(284)
  expect(created.items.map((item) => [item.quantity, item.unit_price])).toEqual([[4, 42], [2, 58]])
  await expect(page.locator('.workspace-no')).toHaveText(created.order_no)
})
