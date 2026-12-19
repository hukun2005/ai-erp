import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')
const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

test('大规模虚拟滚动：5000行只渲染可视窗口+上下占位，滚到底行索引/真实值正确、可直接编辑并回滚到首行', async ({ page }) => {
  await page.goto('/e2e/fixtures/spreadsheet-benchmark.html')
  await page.waitForFunction(() => window.__spreadsheetBenchReady)
  const renderMs = await page.evaluate(() => window.__spreadsheetBench.render(5000))
  expect(renderMs).toBeGreaterThan(0)
  const metrics = await page.evaluate(() => window.__spreadsheetBench.metrics())
  expect(metrics.totalRows).toBe(5000)
  expect(metrics.domCells).toBeLessThan(1000)
  expect(metrics.domCells).toBeLessThan(5000 * 6)
  expect(metrics.domRows).toBeGreaterThan(5)
  expect(metrics.domRows).toBeLessThan(120)
  expect(metrics.spacerRows).toBeGreaterThanOrEqual(1)
  await expect(cell(page, 0, 'sku')).toHaveText('SKU-000001')
  await expect(cell(page, 4999, 'sku')).toHaveCount(0)

  // 滚动到最底部：窗口替换为末行附近，末行真实数据与行号正确。
  await page.evaluate(() => {
    const scroller = document.querySelector('.spreadsheet-scroll')
    scroller.scrollTop = scroller.scrollHeight
  })
  await expect(cell(page, 4999, 'sku')).toBeVisible()
  await expect(cell(page, 4999, 'sku')).toHaveText('SKU-005000')
  await expect(cell(page, 0, 'sku')).toHaveCount(0)
  const bottomMetrics = await page.evaluate(() => window.__spreadsheetBench.metrics())
  expect(bottomMetrics.domCells).toBeLessThan(1000)
  expect(bottomMetrics.spacerRows).toBeGreaterThanOrEqual(1)
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'virtual-scroll-bottom.png') })

  // 底部可见行仍可双击编辑并写回原始模型行（不是副本/错位的索引）。
  await cell(page, 4999, 'quantity').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('777')
  await page.keyboard.press('Enter')
  await expect(cell(page, 4999, 'quantity')).toHaveText('777')

  // 回滚到首行：第一行重新渲染，底部行被窗口回收，行数/滚动高度仍真实存在。
  await page.evaluate(() => {
    const scroller = document.querySelector('.spreadsheet-scroll')
    scroller.scrollTop = 0
  })
  await expect(cell(page, 0, 'sku')).toBeVisible()
  await expect(cell(page, 0, 'sku')).toHaveText('SKU-000001')
  await expect(cell(page, 4999, 'sku')).toHaveCount(0)
  const backTop = await page.evaluate(() => window.__spreadsheetBench.metrics())
  expect(backTop.domCells).toBeLessThan(1000)
  expect(backTop.domRows).toBeLessThan(120)
  const scrollable = await page.evaluate(() => {
    const scroller = document.querySelector('.spreadsheet-scroll')
    return scroller.scrollHeight > scroller.clientHeight
  })
  expect(scrollable).toBe(true)
})
