import { expect, test } from '@playwright/test'

// 真实演示数据：admin/admin123；BOM 查询、子件库存、需求缺料与生产领料预览
const ADMIN = { username: 'admin', password: 'admin123' }

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function createApprovedBom(request, headers, suffix) {
  const finished = await request.get('/api/products?page_size=5&product_type=finished_good', { headers })
  const materials = await request.get('/api/products?page_size=5&product_type=raw_material', { headers })
  expect(finished.ok()).toBeTruthy()
  expect(materials.ok()).toBeTruthy()
  const product = (await finished.json()).items[0]
  const material = (await materials.json()).items[0]
  expect(product && material).toBeTruthy()

  const created = await request.post('/api/boms', {
    headers,
    data: {
      product_id: product.id,
      name: `E2E 库存联动 BOM ${suffix}`,
      items: [{ product_id: material.id, quantity: 2, loss_rate: 0.05 }],
    },
  })
  expect(created.ok()).toBeTruthy()
  const bom = await created.json()
  await request.post(`/api/boms/${bom.id}/audit`, { headers, data: { action: 'submit' } })
  const approved = await request.post(`/api/boms/${bom.id}/audit`, { headers, data: { action: 'approve' } })
  expect(approved.ok()).toBeTruthy()
  const detail = await request.get(`/api/boms/${bom.id}`, { headers })
  expect(detail.ok()).toBeTruthy()
  return { bom: await detail.json(), product, material }
}

test('BOM 详情显示成品与子件实时库存，并可查看需求缺料与逐层库存', async ({ page, request }) => {
  await login(page)
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  const headers = { Authorization: `Bearer ${token}` }
  const { bom } = await createApprovedBom(request, headers, Date.now())

  await page.goto('/#/boms')
  await expect(page.getByText('BOM 主从管理')).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: '使用经典视图' }).click()
  await page.getByPlaceholder('搜索 BOM 编号 / 成品').fill(bom.bom_no)
  await page.getByRole('button', { name: '查询' }).click()
  await expect(page.getByText(bom.bom_no)).toBeVisible({ timeout: 20_000 })
  await page.getByRole('button', { name: '详情' }).first().click()

  await expect(page.getByText('实时库存')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('成品实际')).toBeVisible()
  await expect(page.getByText('可用', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('仓库分布').first()).toBeVisible()
  await expect(page.getByText('BOM 用量').first()).toBeVisible()
  await expect(page.getByText('理论需求').first()).toBeVisible()

  // 点击库存数字下钻批次 / 库位明细
  await page.locator('.el-drawer').getByRole('button', { name: /^\d+$/ }).first().click()
  await expect(page.getByText('库存明细（批次 / 库位 / 流水）')).toBeVisible({ timeout: 20_000 })
  await page.keyboard.press('Escape')

  // 生产需求与缺料清单
  await page.getByRole('button', { name: '需求与缺料' }).click()
  await expect(page.getByText('生产需求与缺料清单')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('建议采购').first()).toBeVisible()
  await expect(page.getByRole('button', { name: '导出缺料清单' })).toBeVisible()
  await page.keyboard.press('Escape')

  // 多级 BOM 逐层展开：不同层级不合并
  await page.getByRole('button', { name: '多级库存展开' }).click()
  await expect(page.getByText('多级 BOM 逐层库存展开')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('逐层汇总（不同层级不合并）')).toBeVisible()
  await expect(page.getByText('本层需求').first()).toBeVisible()
})

test('生产工单领料预览返回 BOM 需求、可用库存与批次库位', async ({ page, request }) => {
  await login(page)
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  const headers = { Authorization: `Bearer ${token}` }
  const { product } = await createApprovedBom(request, headers, `生产-${Date.now()}`)
  const warehouses = await request.get('/api/warehouses/options', { headers })
  expect(warehouses.ok()).toBeTruthy()
  const warehouse = (await warehouses.json())[0]

  const created = await request.post('/api/production-orders', {
    headers,
    data: { product_id: product.id, quantity: 10, warehouse_id: warehouse.id },
  })
  expect(created.ok()).toBeTruthy()
  const order = await created.json()
  const released = await request.post(`/api/production-orders/${order.id}/status`, {
    headers,
    data: { action: 'release' },
  })
  expect(released.ok()).toBeTruthy()

  const preview = await request.get(`/api/production-orders/${order.id}/issue-preview`, { headers })
  expect(preview.ok()).toBeTruthy()
  const data = await preview.json()
  expect(data.order_no).toBe(order.order_no)
  expect(data.materials.length).toBeGreaterThan(0)
  const row = data.materials[0]
  expect(row).toHaveProperty('required_qty')
  expect(row).toHaveProperty('remaining_qty')
  expect(row).toHaveProperty('available_qty')
  expect(row).toHaveProperty('shortage_qty')
  expect(Array.isArray(row.batches)).toBeTruthy()
})

test('BOM 库存接口拒绝未登录访问', async ({ request }) => {
  const response = await request.get('/api/boms/1/stock')
  expect([401, 403]).toContain(response.status())
})
