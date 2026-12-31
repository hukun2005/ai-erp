import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }
const FINANCE = { username: 'fin01', password: '123456' }

async function login(page, account = ADMIN) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function relogin(page, account) {
  await page.evaluate(() => localStorage.clear())
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await login(page, account)
}

async function apiRequest(page, method, path, body) {
  return page.evaluate(
    async ({ method, path, body }) => {
      const response = await fetch(`/api${path}`, {
        method,
        headers: {
          Authorization: `Bearer ${localStorage.getItem('erp_token')}`,
          ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      const text = await response.text()
      const payload = text ? JSON.parse(text) : null
      if (!response.ok) {
        const error = new Error(payload?.detail || `${response.status} ${response.statusText}`)
        error.status = response.status
        error.payload = payload
        throw error
      }
      return payload
    },
    { method, path, body },
  )
}
const apiGet = (page, path) => apiRequest(page, 'GET', path)
const apiPost = (page, path, body) => apiRequest(page, 'POST', path, body)

async function createConfirmedSalesOrder(page, quantity = 2) {
  const customers = await apiGet(page, '/customers/all')
  const products = await apiGet(page, '/products?keyword=SKU-4003&page=1&page_size=20')
  const product = products.items.find((item) => item.sku === 'SKU-4003')
  const created = await apiPost(page, '/sales-orders', {
    customer_id: customers[0].id,
    remark: 'P2 退货原单测试',
    items: [{ product_id: product.id, quantity, unit_price: 10 }],
  })
  await apiPost(page, `/sales-orders/${created.id}/status`, { action: 'submit' })
  await relogin(page, FINANCE)
  await apiPost(page, `/sales-orders/${created.id}/status`, { action: 'approve' })
  await relogin(page, ADMIN)
  return { created, customers, product }
}

async function shipSalesOrder(page, orderId) {
  const outbound = await apiPost(page, '/outbounds', { sales_order_id: orderId })
  await apiPost(page, `/outbounds/${outbound.id}/status`, { action: 'ship' })
  return outbound
}

test('退货原单预选不依赖列表范围：非法原单展示原因，合法原单直接加载可退明细并拦截超额', async ({ page }) => {
  await login(page)
  // 草稿订单不会出现在“可退订单列表”，但仍可通过原单 ID 进入并得到明确原因
  const customers = await apiGet(page, '/customers/all')
  const products = await apiGet(page, '/products?keyword=SKU-4003&page=1&page_size=20')
  const product = products.items.find((item) => item.sku === 'SKU-4003')
  const draft = await apiPost(page, '/sales-orders', {
    customer_id: customers[0].id,
    remark: 'P2 草稿不可退',
    items: [{ product_id: product.id, quantity: 1, unit_price: 10 }],
  })
  await page.goto(`/#/returns?tab=returns&kind=sales&new=1&order_id=${draft.id}`)
  await page.reload({ waitUntil: 'domcontentloaded' })
  const workspace = page.locator('.document-workspace[aria-label="销售退货单"]').last()
  await expect(workspace).toBeVisible()
  await expect(workspace.locator('.el-alert').filter({ hasText: '只有已确认/已完成的销售订单可以退货' })).toBeVisible()

  // 已确认并出库的订单：直接通过原单 ID 加载可退明细并保存草稿
  const { created, product: saleProduct } = await createConfirmedSalesOrder(page, 2)
  await shipSalesOrder(page, created.id)
  await page.goto(`/#/returns?tab=returns&kind=sales&new=1&order_id=${created.id}`)
  await page.reload({ waitUntil: 'domcontentloaded' })
  const workspace2 = page.locator('.document-workspace[aria-label="销售退货单"]').last()
  await expect(workspace2).toBeVisible()
  await expect(workspace2.locator('[data-test="return-order"]')).toContainText(created.order_no)
  await expect(workspace2.locator('.el-alert').filter({ hasText: '可退明细已加载' })).toContainText('可退 2 件')
  await expect(workspace2.locator('[aria-label="销售退货明细网格"]')).toBeVisible()
  await workspace2.getByPlaceholder('例如：质量异常、规格不符、客户退回').fill('P2 质量异常退货')
  const saved = page.waitForResponse(
    (response) => response.url().includes('/api/returns/sales') && response.request().method() === 'POST' && response.ok(),
  )
  await workspace2.locator('[data-test="create-return"]').click()
  const savedReturn = await (await saved).json()
  expect(savedReturn.order_id).toBe(created.id)
  await expect(page.locator('.el-message').filter({ hasText: '已保存为草稿' }).last()).toBeVisible()

  // 服务端最终校验：超额退货必须被真实后端拒绝，不能依赖前端列表或前端校验
  const over = await page.evaluate(
    async ({ orderId, productId }) => {
      const response = await fetch('/api/returns/sales', {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${localStorage.getItem('erp_token')}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          order_id: orderId,
          items: [{ product_id: productId, quantity: 3, unit_price: 10 }],
        }),
      })
      return { status: response.status, body: await response.json() }
    },
    { orderId: created.id, productId: saleProduct.id },
  )
  expect(over.status).toBe(400)
  expect(over.body.detail).toContain('超过可退数量')
  expect(over.body.detail).toContain('可退数量为')
})

test('生产订单工作区与生产协同双向直达且职责说明清晰', async ({ page }) => {
  test.setTimeout(120_000)
  await login(page)
  const warehouses = await apiGet(page, '/warehouses/options')
  const main = warehouses.find((item) => item.is_default) || warehouses[0]
  const parent = await apiPost(page, '/products/quick', {
    name: 'P2 生产协同成品',
    spec: '职责统一测试',
    unit: '件',
    product_type: 'finished_good',
    cost_price: 10,
    sale_price: 30,
  })
  const raw = (await apiGet(page, '/products?keyword=RM-1001&page=1&page_size=20')).items[0]
  const bom = await apiPost(page, '/boms', {
    product_id: parent.id,
    name: 'P2 生产协同成品 BOM',
    version: 'V1.0',
    base_qty: 1,
    items: [{ product_id: raw.id, quantity: 2, loss_rate: 0 }],
  })
  await apiPost(page, `/boms/${bom.id}/audit`, { action: 'submit', comment: '' })
  await apiPost(page, `/boms/${bom.id}/audit`, { action: 'approve', comment: '' })
  const order = await apiPost(page, '/production-orders', {
    product_id: parent.id,
    bom_id: bom.id,
    quantity: 1,
    warehouse_id: main.id,
    remark: 'P2 双向跳转',
  })
  await apiPost(page, `/production-orders/${order.id}/status`, { action: 'release' })

  await page.goto(`/#/production-center?tab=collab&subtab=orders&keyword=${order.order_no}`)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByText('跨流程协同：齐套与缺料预警')).toBeVisible()
  const collabRow = page.locator('.el-table__row').filter({ hasText: order.order_no }).first()
  await expect(collabRow).toBeVisible()
  await page.locator('[data-testid="open-production-orders-workspace"]').click()
  await expect(page).toHaveURL(/tab=orders/)
  const workspace = page.locator('.production-workspace, .workspace-shell, .el-table').first()
  await expect(workspace).toBeVisible()
  const search = page.getByPlaceholder('搜索生产单号 / 成品')
  await search.fill(order.order_no)
  await search.press('Enter')
  const row = page.locator('.el-table__row').filter({ hasText: order.order_no }).first()
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: '详情' }).click()
  const drawer = page.locator('.el-drawer').filter({ hasText: order.order_no })
  await expect(drawer).toBeVisible()
  await drawer.locator('[data-test="production-open-collab"]').click()
  await expect(page).toHaveURL(/tab=collab/)
  await expect(page).toHaveURL(/subtab=orders/)
  await expect(page).toHaveURL(new RegExp(`keyword=${encodeURIComponent(order.order_no)}`))
  await expect(page.locator('.el-table__row').filter({ hasText: order.order_no }).first()).toBeVisible()
})

test('工作台跨中心相同待办使用稳定标识并保留关联来源，不同任务保持独立', async ({ page }) => {
  await login(page)
  await page.goto('/#/purchase-center')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const purchaseTask = page.locator('[data-task-key="purchase-ordered"]')
  await expect(purchaseTask).toBeVisible()
  await expect(purchaseTask).toHaveAttribute('data-task-identity', 'purchase:ordered:receive')
  await expect(purchaseTask).toHaveAttribute('data-task-sources', /采购中心.*库存中心/)
  const identities = await page.locator('.task-item').evaluateAll((items) =>
    items.map((item) => item.getAttribute('data-task-identity')),
  )
  expect(new Set(identities).size).toBe(identities.length)

  await page.goto('/#/inventory-center')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const inventoryTask = page.locator('[data-task-key="inventory-pending-in"]')
  await expect(inventoryTask).toBeVisible()
  await expect(inventoryTask).toHaveAttribute('data-task-identity', 'purchase:ordered:receive')
  await expect(inventoryTask).toHaveAttribute('data-task-sources', /采购中心.*库存中心/)
  await expect(inventoryTask).toContainText('关联来源：采购中心 / 库存中心')
})

test('ProTable 选择性升级：询价与报价列表支持搜索、筛选芯片与分页', async ({ page }) => {
  test.setTimeout(120_000)
  await login(page)
  const products = await apiGet(page, '/products?keyword=SKU-4003&page=1&page_size=20')
  const product = products.items.find((item) => item.sku === 'SKU-4003')
  // 使用独立商品创建 21 条询价单，避免历史数据干扰总数断言并覆盖一页以上分页
  const inquiryProduct = await apiPost(page, '/products/quick', {
    name: `P2 ProTable 询价商品 ${Date.now()}`,
    spec: '分页验证',
    unit: '件',
    product_type: 'finished_good',
    cost_price: 5,
    sale_price: 10,
  })
  for (let i = 0; i < 21; i += 1) {
    await apiPost(page, '/purchase-inquiries', {
      product_id: inquiryProduct.id,
      quantity: 1,
      deadline: '2026-12-31',
      remark: `P2 ProTable ${i}`,
    })
  }
  await page.goto('/#/purchase-center?tab=inquiries')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const search = page.getByPlaceholder('搜索询价单号 / 商品')
  await expect(search).toBeVisible()
  await search.fill(inquiryProduct.name)
  await search.press('Enter')
  await expect(page.locator('.el-table__row').first()).toBeVisible()
  await page.locator('[data-test="protable-toolbar-advanced"]').click()
  const filterPanel = page.locator('.filter-panel[aria-label="高级筛选"]')
  await expect(filterPanel).toBeVisible()
  await filterPanel.locator('.el-select').click()
  await page.locator('.el-select-dropdown__item').filter({ hasText: '草稿' }).last().click()
  await filterPanel.getByRole('button', { name: '应用筛选' }).click()
  await expect(page.locator('.filter-chips')).toContainText('关键词：')
  await expect(page.locator('.filter-chips')).toContainText('状态：草稿')
  const page2 = page.waitForResponse(
    (response) => response.url().includes('/purchase-inquiries') && response.url().includes('page=2'),
  )
  await page.locator('.pro-table .el-pagination .btn-next').click()
  await page2
  await expect(page.locator('.pro-table .el-pagination')).toContainText('21')

  const customers = await apiGet(page, '/customers/all')
  const quote = await apiPost(page, '/quotations', {
    customer_id: customers[0].id,
    valid_until: '2026-12-31',
    discount_amount: 0,
    remark: 'P2 ProTable 报价',
    items: [{ product_id: product.id, quantity: 1, unit_price: 10 }],
  })
  await page.goto('/#/sales-center?tab=quotes')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const quoteSearch = page.getByPlaceholder('搜索报价单号 / 客户')
  await quoteSearch.fill(quote.quote_no)
  await quoteSearch.press('Enter')
  await expect(page.locator('.el-table__row').filter({ hasText: quote.quote_no }).first()).toBeVisible()
  await expect(page.locator('[data-test="protable-toolbar-advanced"]')).toBeVisible()
})
