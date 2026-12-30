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
      if (!response.ok) throw new Error(`${response.status} ${response.statusText} ${text}`)
      return text ? JSON.parse(text) : null
    },
    { method, path, body },
  )
}
const apiGet = (page, path) => apiRequest(page, 'GET', path)
const apiPost = (page, path, body) => apiRequest(page, 'POST', path, body)

async function confirmMessageBox(page) {
  const box = page.locator('.el-message-box__btns')
  await expect(box).toBeVisible()
  await box.locator('.el-button--primary').click()
}

async function createConfirmedSalesOrder(page) {
  const customers = await apiGet(page, '/customers/all')
  const warehouses = await apiGet(page, '/warehouses/options')
  const product = await apiPost(page, '/products/quick', {
    name: 'E2E 9.0 销售出库成品',
    spec: '关联出库测试',
    unit: '件',
    product_type: 'finished_good',
    cost_price: 5,
    sale_price: 10,
  })
  // 通过正式库存调整单（盘盈过账）建立可用库存，避免依赖其它用例的库存状态
  const adjustment = await apiPost(page, '/stock-adjustments', {
    adjust_type: 'gain',
    warehouse_id: warehouses[0].id,
    reason: 'E2E 9.0 关联出库备货',
    items: [{ product_id: product.id, quantity: 5, unit_cost: 5 }],
  })
  await apiPost(page, `/stock-adjustments/${adjustment.id}/status`, { action: 'post' })
  const created = await apiPost(page, '/sales-orders', {
    customer_id: customers[0].id,
    remark: 'E2E 9.0 关联出库',
    items: [{ product_id: product.id, quantity: 1, unit_price: 10 }],
  })
  await apiPost(page, `/sales-orders/${created.id}/status`, { action: 'submit' })
  // 审批人与申请人必须分离，使用财务角色完成真实审批后再切回管理员操作业务
  await relogin(page, FINANCE)
  const approved = await apiPost(page, `/sales-orders/${created.id}/status`, { action: 'approve' })
  expect(approved.status).toBe('confirmed')
  await relogin(page, ADMIN)
  return approved
}

test('销售订单列表筛选刷新后恢复，详情生成出库单可直接进入关联出库列表', async ({ page }) => {
  await login(page)
  const order = await createConfirmedSalesOrder(page)
  await page.goto('/#/sales-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const search = page.getByPlaceholder('搜索订单号 / 客户')
  await expect(search).toBeVisible()
  await search.fill(order.order_no)
  await search.press('Enter')
  const row = page.locator('.el-table__row').filter({ hasText: order.order_no }).first()
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: '详情' }).click()
  const drawer = page.locator('.el-drawer').filter({ hasText: order.order_no })
  await expect(drawer).toBeVisible()
  await drawer.getByRole('button', { name: '生成出库单' }).click()
  const tip = drawer.locator('[data-test="sales-created-outbound-tip"]')
  await expect(tip).toBeVisible()
  const outboundNo = (await tip.locator('b').textContent()).trim()
  expect(outboundNo).toMatch(/^OB/)
  await tip.getByRole('button', { name: '前往销售出库处理' }).click()
  await expect(page).toHaveURL(/tab=outbounds/)
  await expect(page).toHaveURL(new RegExp(`keyword=${encodeURIComponent(outboundNo)}`))
  await expect(page.locator('.el-table__row').filter({ hasText: outboundNo }).first()).toBeVisible()

  // 刷新后重新挂载列表页，验证搜索条件从当前账号会话状态恢复
  await page.goto('/#/dashboard')
  await page.waitForTimeout(450)
  await page.goto('/#/sales-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByPlaceholder('搜索订单号 / 客户')).toHaveValue(order.order_no)
  await expect(page.locator('.el-table__row').filter({ hasText: order.order_no }).first()).toBeVisible()
})

test('销售订单批量操作区分成功与失败，并保留失败记录选中', async ({ page }) => {
  await login(page)
  const customers = await apiGet(page, '/customers/all')
  const products = await apiGet(page, '/products?page=1&page_size=100&product_type=finished_good')
  const product =
    products.items.find((item) => Number(item.stock_qty) > 0) ||
    products.items.find((item) => item.sku === 'FG-1001') ||
    products.items[0]
  const createDraft = () =>
    apiPost(page, '/sales-orders', {
      customer_id: customers[0].id,
      remark: 'E2E 9.0 批量部分失败',
      items: [{ product_id: product.id, quantity: 1, unit_price: 10 }],
    })
  const first = await createDraft()
  const second = await createDraft()

  await page.goto('/#/sales-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  for (const orderNo of [first.order_no, second.order_no]) {
    const row = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
    await expect(row).toBeVisible()
    await row.locator('.el-checkbox').click()
  }
  await expect(page.locator('[data-test="sales-batch-bar"]')).toContainText('已选 2 张草稿订单')
  // 其中一张先被其他流程提交，制造真实的后端状态冲突
  await apiPost(page, `/sales-orders/${second.id}/status`, { action: 'submit' })
  await page.locator('[data-test="sales-batch-bar"]').getByRole('button', { name: '批量提交审批' }).click()
  await confirmMessageBox(page)
  const alertBox = page.locator('.el-message-box').filter({ hasText: '部分订单提交审批失败' })
  await expect(alertBox).toBeVisible()
  await expect(alertBox).toContainText(second.order_no)
  await alertBox.locator('.el-button--primary').click()
  await expect(page.locator('[data-test="sales-batch-bar"]')).toContainText('已选 1 张草稿订单')
  const failedRow = page.locator('.el-table__row').filter({ hasText: second.order_no }).first()
  await expect(failedRow.locator('.el-checkbox')).toHaveClass(/is-checked/)
})

test('采购订单到货进度可直达关联入库单，并按入库单号定位', async ({ page }) => {
  await login(page)
  const suppliers = await apiGet(page, '/suppliers/all')
  const products = await apiGet(page, '/products?page=1&page_size=50&product_type=raw_material')
  const warehouses = await apiGet(page, '/warehouses/options')
  const supplier = suppliers[0]
  const product = products.items[0]
  const warehouse = warehouses[0]
  const order = await apiPost(page, '/purchase-orders', {
    supplier_id: supplier.id,
    remark: 'E2E 9.0 到货进度',
    items: [{ product_id: product.id, quantity: 2, unit_price: 5 }],
  })
  await apiPost(page, `/purchase-orders/${order.id}/status`, { action: 'submit' })
  await relogin(page, FINANCE)
  await apiPost(page, `/purchase-orders/${order.id}/status`, { action: 'approve' })
  await relogin(page, ADMIN)
  const inbound = await apiPost(page, '/inbounds', {
    supplier_id: supplier.id,
    warehouse_id: warehouse.id,
    purchase_order_id: order.id,
    items: [{ product_id: product.id, quantity: 1, unit_price: 5 }],
  })

  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const search = page.getByPlaceholder('搜索采购单号 / 供应商')
  await search.fill(order.order_no)
  await search.press('Enter')
  const row = page.locator('.el-table__row').filter({ hasText: order.order_no }).first()
  await expect(row).toBeVisible()
  await row.locator('[data-test="purchase-row-more"]').click()
  await page.locator('[data-test="purchase-row-more-receipts"]').click()
  const dialog = page.locator('.el-dialog').filter({ hasText: '到货进度' })
  await expect(dialog).toBeVisible()
  const inboundRow = dialog.locator('.el-table__row').filter({ hasText: inbound.inbound_no }).first()
  await expect(inboundRow).toBeVisible()
  await inboundRow.getByRole('button', { name: '查看入库单' }).click()
  await expect(page).toHaveURL(/warehouse-center/)
  await expect(page).toHaveURL(/tab=inbounds/)
  await expect(page).toHaveURL(new RegExp(`keyword=${encodeURIComponent(inbound.inbound_no)}`))
  await expect(page.locator('.el-table__row').filter({ hasText: inbound.inbound_no }).first()).toBeVisible()
})

test('生产工单详情显示待领数量并可直达批次追溯', async ({ page }) => {
  await login(page)
  const warehouses = await apiGet(page, '/warehouses/options')
  const main = warehouses.find((item) => item.is_default) || warehouses[0]
  const parent = await apiPost(page, '/products/quick', {
    name: 'E2E 9.0 效率成品',
    spec: '生产效率测试',
    unit: '件',
    product_type: 'finished_good',
    cost_price: 10,
    sale_price: 30,
  })
  const raw = (await apiGet(page, '/products?keyword=RM-1001&page=1&page_size=20')).items[0]
  expect(raw).toBeTruthy()
  const bom = await apiPost(page, '/boms', {
    product_id: parent.id,
    name: 'E2E 9.0 效率成品 BOM',
    version: 'V1.0',
    base_qty: 1,
    items: [{ product_id: raw.id, quantity: 2, loss_rate: 0 }],
  })
  await apiPost(page, `/boms/${bom.id}/audit`, { action: 'submit', comment: '' })
  await apiPost(page, `/boms/${bom.id}/audit`, { action: 'approve', comment: '' })
  const created = await apiPost(page, '/production-orders', {
    product_id: parent.id,
    bom_id: bom.id,
    quantity: 1,
    warehouse_id: main.id,
    remark: 'E2E 9.0 效率工单',
  })
  await apiPost(page, `/production-orders/${created.id}/status`, { action: 'release' })

  await page.goto('/#/production-center?tab=collab&subtab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const search = page.getByPlaceholder('工单号 / 产品')
  await search.fill(created.order_no)
  await search.press('Enter')
  const row = page.locator('.el-table__row').filter({ hasText: created.order_no }).first()
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: '详情' }).click()
  const drawer = page.locator('.el-drawer').filter({ hasText: created.order_no })
  await expect(drawer).toBeVisible()
  await expect(drawer.locator('th').filter({ hasText: '待领数量' })).toBeVisible()
  await expect(drawer.locator('.shortage-qty').first()).toHaveText('2')
  await drawer.getByRole('button', { name: '查看批次追溯' }).click()
  await expect(page).toHaveURL(/tab=collab/)
  await expect(page).toHaveURL(/subtab=trace/)
  await expect(page.getByPlaceholder('批次号 / 供应商批次')).toHaveValue(created.order_no)
})
