import fs from 'node:fs'
import path from 'node:path'
import { expect, test } from '@playwright/test'

const COUNTS = [100, 500, 1000, 5000]

test.skip(!process.env.RUN_SPREADSHEET_BENCH, '仅在显式执行电子表格性能基准时运行')
test.setTimeout(600_000)

test('EnterpriseSpreadsheetGrid 100/500/1000/5000 行渲染、编辑、粘贴、撤销与滚动基准', async ({ page }) => {
  await page.goto('/e2e/fixtures/spreadsheet-benchmark.html')
  await page.waitForFunction(() => window.__spreadsheetBenchReady)

  const results = []
  for (const count of COUNTS) {
    const firstRenderMs = await page.evaluate((rows) => window.__spreadsheetBench.render(rows), count)
    const singleCellUpdateMs = await page.evaluate(() => window.__spreadsheetBench.edit(0, 999))
    const paste = await page.evaluate((rows) => window.__spreadsheetBench.paste(rows), count)
    const undoMs = await page.evaluate(() => window.__spreadsheetBench.undo())
    const scroll = await page.evaluate(() => window.__spreadsheetBench.scroll())
    const metrics = await page.evaluate(() => window.__spreadsheetBench.metrics())
    const result = { rows: count, firstRenderMs, singleCellUpdateMs, paste, undoMs, scroll, ...metrics }
    results.push(result)
    console.log(`Spreadsheet benchmark ${JSON.stringify(result)}`)
    expect(firstRenderMs).toBeGreaterThan(0)
    expect(paste.changedRows).toBe(count)
    expect(metrics.domCells).toBe(count * 6)
    await expect(page.locator('.spreadsheet-table')).toBeVisible()
    // 撤销的是最近一次批量粘贴；之前单格编辑的 999 仍在，说明历史按操作回退。
    await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="quantity"]')).toHaveText('999')
    await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="sku"]')).toHaveText('SKU-000001')
  }

  const output = {
    capturedAt: new Date().toISOString(),
    environment: {
      browser: 'Playwright Chromium 1259',
      viewport: page.viewportSize(),
      note: '合成行仅用于网格性能基准，不代表业务数据；当前不做行虚拟化，实测 5000 行以内编辑/粘贴表现后决定。',
    },
    results,
  }
  const target = path.resolve('benchmarks/spreadsheet-performance.json')
  fs.mkdirSync(path.dirname(target), { recursive: true })
  fs.writeFileSync(target, `${JSON.stringify(output, null, 2)}\n`, 'utf8')
})
