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
    if (count <= 100) expect(metrics.domCells).toBe(count * 6)
    else {
      expect(metrics.domCells).toBeLessThan(count * 6)
      expect(metrics.domCells).toBeLessThanOrEqual(500)
      expect(metrics.domRows).toBeLessThan(count)
      expect(metrics.totalRows).toBe(count)
      expect(metrics.spacerRows).toBeGreaterThanOrEqual(1)
    }
    await expect(page.locator('.spreadsheet-table')).toBeVisible()
    // 虚拟滚动后先回到顶部，再核对首行仍保持真实模型值（行索引未错位）。
    await page.evaluate(() => {
      const scroller = document.querySelector('.spreadsheet-scroll')
      if (scroller) scroller.scrollTop = 0
    })
    // 撤销的是最近一次批量粘贴；之前单格编辑的 999 仍在，说明历史按操作回退。
    await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="quantity"]')).toHaveText('999')
    await expect(page.locator('.spreadsheet-cell[data-row="0"][data-col="sku"]')).toHaveText('SKU-000001')
  }

  const output = {
    capturedAt: new Date().toISOString(),
    environment: {
      browser: 'Playwright Chromium 1259',
      viewport: page.viewportSize(),
      note: '合成行仅用于网格性能基准，不代表业务数据；超过 120 行启用窗口化渲染（DOM 只保留可视行+上下占位），编辑/粘贴/撤销仍走真实模型行。',
    },
    results,
  }
  const target = path.resolve('benchmarks/spreadsheet-performance.json')
  fs.mkdirSync(path.dirname(target), { recursive: true })
  fs.writeFileSync(target, `${JSON.stringify(output, null, 2)}\n`, 'utf8')
})
