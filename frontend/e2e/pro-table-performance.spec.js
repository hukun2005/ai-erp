import fs from 'node:fs'
import path from 'node:path'
import { expect, test } from '@playwright/test'

const COUNTS = [1000, 5000, 10000, 50000]

test.skip(!process.env.RUN_PROTABLE_BENCH, '仅在显式执行 ProTable 性能基准时运行')
test.setTimeout(600_000)

test('ProTable 1k/5k/10k/50k 真实组件渲染、搜索、排序、筛选与滚动基准', async ({ page }) => {
  await page.goto('/e2e/fixtures/pro-table-benchmark.html')
  await page.waitForFunction(() => window.__proTableBenchReady)

  const results = []
  for (const count of COUNTS) {
    const metrics = await page.evaluate(async (rowCount) => {
      const bench = window.__proTableBench
      const firstRenderMs = await bench.render(rowCount)
      const search = await bench.filter('SKU-00099')
      await bench.render(rowCount)
      const sortMs = await bench.sort('desc')
      await bench.render(rowCount)
      const filter = await bench.filterStatus('normal')
      await bench.render(rowCount)
      const scroll = await bench.scroll()
      const memoryMb = bench.memory()
      return { firstRenderMs, search, sortMs, filter, scroll, memoryMb, virtualized: bench.virtualized() }
    }, count)
    results.push({ rows: count, ...metrics })
    console.log(`ProTable benchmark ${JSON.stringify(results[results.length - 1])}`)
    expect(metrics.firstRenderMs).toBeGreaterThan(0)
    if (count > 2000) await expect(page.locator('.el-table-v2')).toBeVisible()
    else await expect(page.locator('.el-table')).toBeVisible()
  }

  const output = {
    capturedAt: new Date().toISOString(),
    environment: {
      browser: 'Playwright Chromium 1259',
      viewport: page.viewportSize(),
      note: '合成行仅用于表格性能基准，不代表业务数据；超过 2000 行自动启用虚拟滚动。',
    },
    results,
  }
  const target = path.resolve('benchmarks/pro-table-performance.json')
  fs.mkdirSync(path.dirname(target), { recursive: true })
  fs.writeFileSync(target, `${JSON.stringify(output, null, 2)}\n`, 'utf8')
})
