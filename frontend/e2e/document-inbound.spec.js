import { expect, test } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * 智能文档导入：入库单（真实后端 + 真实上传解析，不 mock 业务接口）。
 * - 全局入口选「入库单」上传真实 XLSX（e2e/fixtures/document-inbound.xlsx）→ 预览匹配 → 人工确认草稿。
 * - 上下文预选 module=inbound 上传真实 CSV（单号带时间戳，避免重复）→ 草稿。
 * - 只创建草稿：库存数量不增；重复文件提示、重复入库单号在预览中标错且不可提交。
 * - 权限：销售账号无 inbound:manage（下拉不含入库单，篡改 module 直传 403）；仓管 wh01 无 document:import（不显示入口、直传 403）。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/PERMISSION_AWARE_CREATION')
const INBOUND_FIXTURE = resolve(HERE, 'fixtures/document-inbound.xlsx')
const INBOUND_NO = 'RK-E2E-INB-001'

const ADMIN = { username: 'admin', password: 'admin123' }
const SALES01 = { username: 'sales01', password: '123456' }
const WH01 = { username: 'wh01', password: '123456' }

test.beforeAll(() => {
  mkdirSync(QA_DIR, { recursive: true })
})

async function login(page, account, { fresh = true } = {}) {
  if (fresh) await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function relogin(page, account) {
  await page.evaluate(() => localStorage.clear())
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await login(page, account, { fresh: false })
}

async function authHeaders(page) {
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  return { Authorization: `Bearer ${token}` }
}

async function apiJson(page, path) {
  const headers = await authHeaders(page)
  return page.evaluate(
    async ({ url, headers: requestHeaders }) => {
      const response = await fetch(`/api${url}`, { headers: requestHeaders })
      const text = await response.text()
      let body = null
      try {
        body = text ? JSON.parse(text) : null
      } catch {
        body = text
      }
      return { status: response.status, body }
    },
    { url: path, headers },
  )
}

async function waitTaskStatus(page, taskId, wanted, timeout = 30_000) {
  const deadline = Date.now() + timeout
  let last = null
  while (Date.now() < deadline) {
    const result = await apiJson(page, `/document-import/tasks/${taskId}`)
    last = result.body
    if (result.status === 200 && wanted.includes(last.status)) return last
    await page.waitForTimeout(250)
  }
  throw new Error(`任务 ${taskId} 未进入状态 ${wanted.join('/')}，最后状态：${JSON.stringify(last)}`)
}

const globalDrawer = (page) => page.locator('.global-doc-import-drawer')
const detailDrawer = (page) => page.locator('.detail-drawer')

async function openGlobalDrawer(page) {
  await page.getByTestId('global-doc-import-entry').click()
  const drawer = globalDrawer(page)
  await expect(drawer).toBeVisible()
  await expect(drawer.locator('.page-title')).toContainText('智能文档导入')
  return drawer
}

async function closeGlobalDrawer(page) {
  const drawer = globalDrawer(page)
  if (await drawer.count()) {
    const closeBtn = drawer.getByTestId('global-doc-import-close')
    if (await closeBtn.isVisible().catch(() => false)) {
      await closeBtn.click()
    }
  }
  await expect(drawer).toBeHidden({ timeout: 10_000 })
}

async function uploadFile(page, drawer, name, mimeType, buffer) {
  const input = drawer.locator('.uploader input[type=file]')
  await input.setInputFiles({ name, mimeType, buffer })
  const uploadResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/document-import/upload') &&
      response.request().method() === 'POST',
  )
  await drawer.getByRole('button', { name: /开始识别/ }).click()
  let response = await uploadResponse
  let data = await response.json()
  if ((data.duplicates || []).length) {
    // 内容完全相同的文件再次上传：后端先返回历史任务，界面要求人工确认「仍然导入」
    const box = page.locator('.el-message-box')
    await expect(box).toBeVisible()
    const againResponse = page.waitForResponse(
      (item) =>
        item.url().includes('/api/document-import/upload') && item.request().method() === 'POST',
    )
    await box.getByRole('button', { name: '仍然导入' }).click()
    response = await againResponse
    data = await response.json()
  }
  expect(response.ok()).toBeTruthy()
  expect(data.tasks?.length, JSON.stringify(data)).toBeGreaterThan(0)
  return data.tasks
}

async function openTaskRow(page, drawer, fileName, { waitStatus = '待确认' } = {}) {
  const table = drawer.locator('.task-table')
  const row = table.locator('.el-table__row', { hasText: fileName }).first()
  await expect(row).toBeVisible({ timeout: 20_000 })
  if (waitStatus) await expect(row).toContainText(waitStatus, { timeout: 25_000 })
  await row.click()
  const detail = detailDrawer(page)
  await expect(detail).toBeVisible()
  await expect(detail.locator('.detail-title')).toContainText(fileName)
  return detail
}

async function closeDetailDrawer(page) {
  const detail = detailDrawer(page)
  if (await detail.isVisible().catch(() => false)) {
    await detail.locator('.detail-head > button').last().click()
    await expect(detail).toBeHidden({ timeout: 10_000 })
  }
}

async function selectTargetModule(page, drawer, label) {
  const select = drawer.getByTestId('document-import-target-module')
  await select.click()
  const dropdown = page.locator('.el-select-dropdown:visible').first()
  await expect(dropdown).toBeVisible()
  await dropdown.locator('.el-select-dropdown__item').filter({ hasText: label }).first().click()
  await expect(select).toContainText(label)
}

async function confirmInboundCommit(page, detail, screenshotName = 'inbound-import-03-confirm-dialog.png') {
  await detail.getByRole('button', { name: '提交导入' }).click()
  const dialog = page.locator('.el-dialog:visible').filter({ hasText: '确认导入' }).last()
  await expect(dialog).toBeVisible()
  const hint = page.getByTestId('document-import-inbound-draft-hint')
  await expect(hint).toBeVisible()
  await expect(hint).toContainText('不确认、不入库、不改库存')
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(QA_DIR, screenshotName) })
  await dialog.getByRole('button', { name: '确认导入' }).click()
  await expect(dialog).toBeHidden({ timeout: 15_000 })
}

async function productStock(page, sku) {
  const result = await apiJson(page, `/products?keyword=${encodeURIComponent(sku)}&page=1&page_size=20`)
  expect(result.status).toBe(200)
  const item = (result.body.items || []).find((product) => product.sku === sku)
  expect(item, `未找到商品 ${sku}：${JSON.stringify(result.body)}`).toBeTruthy()
  return Number(item.stock_qty || 0)
}

async function deleteDraftByNo(page, inboundNo) {
  const headers = await authHeaders(page)
  const listing = await apiJson(page, `/inbounds?keyword=${encodeURIComponent(inboundNo)}&page=1&page_size=50`)
  if (listing.status !== 200) return
  for (const row of listing.body.items || []) {
    if (row.inbound_no === inboundNo && row.status === 'draft') {
      const deleted = await page.request.delete(`/api/inbounds/${row.id}`, { headers })
      expect(deleted.ok(), await deleted.text()).toBeTruthy()
    }
  }
}

test('全局入口选入库单：上传真实 XLSX → 预览匹配 → 人工确认草稿（库存不变）→ 重复文件/单号拦截 → 草稿详情可查', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page, ADMIN)
  await deleteDraftByNo(page, INBOUND_NO)

  const stockBefore = {
    'RM-1001': await productStock(page, 'RM-1001'),
    'RM-2001': await productStock(page, 'RM-2001'),
  }

  const drawer = await openGlobalDrawer(page)
  await selectTargetModule(page, drawer, '入库单')
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-01-global-select-inbound.png') })

  const fixture = readFileSync(INBOUND_FIXTURE)
  const tasks = await uploadFile(
    page,
    drawer,
    'document-inbound.xlsx',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    fixture,
  )
  const taskId = tasks[0].id
  const task = await waitTaskStatus(page, taskId, ['PREVIEW_READY'])
  expect(task.module).toBe('inbound')
  expect(task.module_label).toBe('入库单')
  expect(task.supported).toBe(true)
  expect(task.detection_source).toBe('manual')

  const detail = await openTaskRow(page, drawer, 'document-inbound.xlsx')
  await expect(detail.getByText('供应商：已匹配').first()).toBeVisible({ timeout: 15_000 })
  await expect(detail.getByText('商品：已匹配').first()).toBeVisible()
  await expect(detail.getByText('仓库：已匹配').first()).toBeVisible()
  await expect(detail.getByText(INBOUND_NO).first()).toBeVisible()
  await expect(detail.getByText('鼎力五金制造').first()).toBeVisible()
  await expect(detail.getByText('主仓（上海）').first()).toBeVisible()
  await expect(detail.getByTestId('document-import-module-unavailable')).toHaveCount(0)
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-02-preview.png') })

  await confirmInboundCommit(page, detail)
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({
    timeout: 20_000,
  })
  const committed = await waitTaskStatus(page, taskId, ['COMPLETED'])
  expect(committed.success_count).toBe(2)
  expect(committed.failed_count).toBe(0)
  await expect(detail.locator('.detail-title')).toContainText('已完成', { timeout: 15_000 })
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-04-committed.png') })

  // 草稿真实落库：只创建入库单草稿，状态 draft、未确认、没有过账；金额/明细/表头来源信息正确
  const listed = await apiJson(page, `/inbounds?keyword=${encodeURIComponent(INBOUND_NO)}&page=1&page_size=20`)
  expect(listed.status).toBe(200)
  expect(listed.body.total).toBe(1)
  const draft = listed.body.items.find((row) => row.inbound_no === INBOUND_NO)
  expect(draft, JSON.stringify(listed.body)).toBeTruthy()
  expect(draft.status).toBe('draft')
  expect(draft.confirmed_at).toBeNull()
  expect(draft.supplier_name).toBe('鼎力五金制造')
  expect(draft.warehouse_name).toBe('主仓（上海）')
  expect(draft.created_by).toBe('admin')
  expect(Number(draft.total_amount)).toBeCloseTo(710, 2)

  const orderDetail = await apiJson(page, `/inbounds/${draft.id}`)
  expect(orderDetail.status).toBe(200)
  const order = orderDetail.body
  expect(order.status).toBe('draft')
  expect(order.confirmed_at).toBeNull()
  expect(order.purchase_order_id).toBeNull()
  expect(order.items.length).toBe(2)
  expect(order.items.map((item) => item.product_sku).sort()).toEqual(['RM-1001', 'RM-2001'])
  const steel = order.items.find((item) => item.product_sku === 'RM-1001')
  expect(Number(steel.quantity)).toBe(10)
  expect(Number(steel.unit_price)).toBeCloseTo(42, 2)
  expect(steel.batch_no).toBe('B-E2E-001')
  expect(steel.production_date.slice(0, 10)).toBe('2026-12-01')
  expect(steel.expiry_date.slice(0, 10)).toBe('2027-12-01')
  expect(order.ocr_raw).toContain('入库类型：采购入库')
  expect(order.ocr_raw).toContain('经办人：仓管员张三')

  // 库存未增（未确认入库）
  expect(await productStock(page, 'RM-1001')).toBe(stockBefore['RM-1001'])
  expect(await productStock(page, 'RM-2001')).toBe(stockBefore['RM-2001'])

  // 入库单页面草稿详情可查（列表搜索 → 详情：草稿、明细、确认入库按钮仍在）
  await closeDetailDrawer(page)
  await closeGlobalDrawer(page)
  await page.goto('/#/warehouse-center?tab=inbounds')
  await expect(page.getByRole('button', { name: '新建入库单' })).toBeVisible({ timeout: 20_000 })
  const search = page.getByPlaceholder('搜索单号 / 供应商')
  await search.fill(INBOUND_NO)
  await search.press('Enter')
  const inboundRow = page.locator('.el-table__row', { hasText: INBOUND_NO }).first()
  await expect(inboundRow).toBeVisible({ timeout: 15_000 })
  await expect(inboundRow).toContainText('草稿')
  await inboundRow.getByRole('button', { name: '详情' }).click()
  const inboundDetail = page.locator('.el-drawer:visible').last()
  await expect(inboundDetail).toBeVisible()
  await expect(inboundDetail.getByText(INBOUND_NO).first()).toBeVisible()
  await expect(inboundDetail.getByText('草稿').first()).toBeVisible()
  await expect(inboundDetail.getByText('RM-1001').first()).toBeVisible()
  await expect(inboundDetail.getByText('B-E2E-001').first()).toBeVisible()
  await expect(inboundDetail.getByRole('button', { name: '确认入库' }).first()).toBeVisible()
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-05-draft-detail.png') })
  await page.keyboard.press('Escape')

  // 同一文件再次上传：先出现「发现重复文件」人工确认；仍然导入后预览按已存在入库单号标错，提交按钮禁用
  await page.goto('/#/dashboard')
  await expect(page.getByTestId('global-doc-import-entry')).toBeVisible({ timeout: 20_000 })
  const drawer2 = await openGlobalDrawer(page)
  if (!(await drawer2.getByTestId('document-import-target-module').innerText()).includes('入库单')) {
    await selectTargetModule(page, drawer2, '入库单')
  }
  // 第二次上传同一文件：先由后端返回 duplicates，界面弹「发现重复文件」；这里走「仍然导入」路径。
  const fixture2 = readFileSync(INBOUND_FIXTURE)
  const dupInput = drawer2.locator('.uploader input[type=file]')
  await dupInput.setInputFiles({
    name: 'document-inbound.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: fixture2,
  })
  const dupResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/document-import/upload') && response.request().method() === 'POST',
  )
  await drawer2.getByRole('button', { name: /开始识别/ }).click()
  const dupFirst = await dupResponse
  const dupBody = await dupFirst.json()
  expect(dupFirst.status()).toBe(200)
  expect(dupBody.tasks).toEqual([])
  expect(dupBody.duplicates.length).toBeGreaterThan(0)
  const box = page.locator('.el-message-box')
  await expect(box).toBeVisible()
  await expect(box).toContainText('发现重复文件')
  await page.waitForTimeout(400)
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-06-duplicate-file-dialog.png') })
  const forcedResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/document-import/upload') && response.request().method() === 'POST',
  )
  await box.getByRole('button', { name: '仍然导入' }).click()
  const forced = await forcedResponse
  const forcedBody = await forced.json()
  expect(forced.ok()).toBeTruthy()
  const secondTaskId = forcedBody.tasks[0].id
  const secondTask = await waitTaskStatus(page, secondTaskId, ['PREVIEW_READY'])
  const secondPreview = await apiJson(page, `/document-import/tasks/${secondTaskId}/preview`)
  expect(secondPreview.status).toBe(200)
  // 两行明细都带着同一张入库单号 → 两行都被标记为「入库单号已存在」
  expect(secondPreview.body.counts.error).toBe(2)
  expect(
    secondPreview.body.items[0].issues.some((issue) =>
      String(issue.message || '').includes(`入库单号 ${INBOUND_NO} 已存在`),
    ),
  ).toBe(true)
  expect(secondTask.success_count).toBe(0)
  const secondDetail = await openTaskRow(page, drawer2, 'document-inbound.xlsx')
  await expect(secondDetail.getByText('错误').first()).toBeVisible({ timeout: 15_000 })
  await expect(secondDetail.getByRole('button', { name: '提交导入' })).toBeDisabled()
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-07-duplicate-inbound-blocked.png') })
  // 没有产生第二张草稿
  const listedAfter = await apiJson(page, `/inbounds?keyword=${encodeURIComponent(INBOUND_NO)}&page=1&page_size=20`)
  expect(listedAfter.body.total).toBe(1)
  await closeDetailDrawer(page)
  await closeGlobalDrawer(page)

  // 清理本次草稿，多次运行同一数据目录也不会相互影响
  await deleteDraftByNo(page, INBOUND_NO)
})

test('上下文预选 module=inbound：仓储中心入口 → 上传真实 CSV → 预览 → 确认入库草稿（库存不变）', async ({ page }) => {
  test.setTimeout(150_000)
  await login(page, ADMIN)

  // 仓储中心上下文按钮仍预选库存管理；inbound 的说明来自后端 status（不再显示「暂不支持」）
  await page.goto('/#/warehouse-center')
  const centerEntry = page.locator('[data-doc-import-source="warehouse-center"]')
  await expect(centerEntry).toHaveAttribute('data-doc-import-available', 'true', { timeout: 20_000 })
  await centerEntry.getByTestId('global-doc-import-context-btn').click()
  let drawer = globalDrawer(page)
  await expect(drawer).toBeVisible()
  await expect(drawer.getByTestId('document-import-context-banner')).toContainText('仓储中心')
  const notes = drawer.getByTestId('document-import-context-note')
  await expect(notes.first()).toContainText('入库单')
  await expect(notes.first()).not.toContainText('暂不支持')
  await closeGlobalDrawer(page)

  // 模拟 GlobalDocumentImportButton module="inbound" 点击：打开同一全局抽屉并预选入库单
  await page.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent('erp:document-import-open', {
        detail: {
          module: 'inbound',
          docType: 'inbound',
          center: '仓储中心',
          label: '入库单',
          source: 'warehouse-inbound',
        },
      }),
    )
  })
  drawer = globalDrawer(page)
  await expect(drawer).toBeVisible()
  await expect(drawer.getByTestId('document-import-context-preselected')).toBeVisible()
  await expect(drawer.getByTestId('document-import-target-module')).toContainText('入库单')

  const stockBefore = await productStock(page, 'RM-1001')
  const suffix = Date.now().toString()
  const inboundNo = `RK-E2E-CSV-${suffix}`
  const csv = `\ufeff${[
    `入库单号：${inboundNo}`,
    '供应商：鼎力五金制造',
    '入库仓库：主仓（上海）',
    '入库日期：2026-12-21',
    '商品编码,商品名称,规格,单位,数量,单价,批次号,生产日期,有效期,备注',
    'RM-1001,冷轧钢板 Q235,原料,张,3,42,B-CSV-001,2026-12-01,2027-12-01,CSV 到货',
  ].join('\n')}\n`
  const fileName = `document-inbound-${suffix}.csv`
  const tasks = await uploadFile(page, drawer, fileName, 'text/csv', Buffer.from(csv, 'utf8'))
  const taskId = tasks[0].id
  const task = await waitTaskStatus(page, taskId, ['PREVIEW_READY'])
  expect(task.module).toBe('inbound')
  expect(task.detection_source).toBe('manual')
  const detail = await openTaskRow(page, drawer, fileName)
  await expect(detail.getByText('供应商：已匹配').first()).toBeVisible({ timeout: 15_000 })
  await expect(detail.getByText('商品：已匹配').first()).toBeVisible()
  await expect(detail.getByText('仓库：已匹配').first()).toBeVisible()
  await expect(detail.getByText(inboundNo).first()).toBeVisible()
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-08-csv-preview.png') })
  await confirmInboundCommit(page, detail, 'inbound-import-08b-csv-confirm-dialog.png')
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({
    timeout: 20_000,
  })
  const committed = await waitTaskStatus(page, taskId, ['COMPLETED'])
  expect(committed.success_count).toBe(1)
  await expect(detail.locator('.detail-title')).toContainText('已完成', { timeout: 15_000 })
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-09-csv-committed.png') })

  const listed = await apiJson(page, `/inbounds?keyword=${encodeURIComponent(inboundNo)}&page=1&page_size=20`)
  expect(listed.status).toBe(200)
  expect(listed.body.total).toBe(1)
  const draft = listed.body.items[0]
  expect(draft.status).toBe('draft')
  expect(draft.confirmed_at).toBeNull()
  const orderDetail = await apiJson(page, `/inbounds/${draft.id}`)
  expect(orderDetail.status).toBe(200)
  expect(orderDetail.body.items.length).toBe(1)
  expect(orderDetail.body.items[0].product_sku).toBe('RM-1001')
  expect(Number(orderDetail.body.items[0].quantity)).toBe(3)
  expect(Number(orderDetail.body.total_amount)).toBeCloseTo(126, 2)
  expect(await productStock(page, 'RM-1001')).toBe(stockBefore)

  await closeDetailDrawer(page)
  await closeGlobalDrawer(page)
  // 清理本用例自动单号的入库草稿，避免影响共享 E2E 数据库中依赖空入库列表的既有用例。
  await deleteDraftByNo(page, inboundNo)
})

test('权限：销售账号目标下拉无入库单且 module 篡改上传 403；仓管 wh01 无 document:import 不显示入口且直传 403', async ({ page }) => {
  test.setTimeout(120_000)

  // sales01：有 document:import，没有 inbound:manage
  await login(page, SALES01)
  await expect(page.getByTestId('global-doc-import-entry')).toBeVisible({ timeout: 20_000 })
  const salesStatus = await apiJson(page, '/document-import/status')
  const modules = Object.fromEntries((salesStatus.body.modules || []).map((item) => [item.key, item]))
  expect(modules.inbound.supported).toBe(true)
  expect(modules.inbound.allowed).toBe(false)
  const drawer = await openGlobalDrawer(page)
  await drawer.getByTestId('document-import-target-module').click()
  const dropdown = page.locator('.el-select-dropdown:visible').first()
  await expect(dropdown).toBeVisible()
  const options = await dropdown.locator('.el-select-dropdown__item').allTextContents()
  expect(options.length).toBeGreaterThan(0)
  expect(options.some((text) => text.includes('入库单'))).toBe(false)
  await page.waitForTimeout(300)
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-10-sales-no-inbound-option.png') })
  await page.keyboard.press('Escape')
  await closeGlobalDrawer(page)

  const salesUpload = await page.evaluate(async () => {
    const form = new FormData()
    form.append('module', 'inbound')
    form.append(
      'files',
      new File(
        ['入库单号：RK-E2E-PERM-DENY\n供应商：鼎力五金制造\n入库仓库：主仓（上海）\n商品编码,商品名称,规格,单位,数量,单价,批次号\nRM-1001,冷轧钢板 Q235,原料,张,1,42,B-1\n'],
        'sales-inbound-denied.csv',
        { type: 'text/csv' },
      ),
    )
    const response = await fetch('/api/document-import/upload', {
      method: 'POST',
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
      body: form,
    })
    return { status: response.status, body: await response.json() }
  })
  expect(salesUpload.status).toBe(403)
  expect(String(salesUpload.body.detail || '')).toContain('inbound:manage')
  expect(String(salesUpload.body.detail || '')).toContain('入库单')

  // wh01：角色模板有 inbound:manage，但没有 document:import → 全局入口隐藏、事件也无法打开抽屉
  await relogin(page, WH01)
  await page.waitForTimeout(600)
  await expect(page.getByTestId('global-doc-import-entry')).toHaveCount(0)
  await page.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent('erp:document-import-open', {
        detail: { module: 'inbound', docType: 'inbound', center: '仓储中心', source: 'wh01-check' },
      }),
    )
  })
  await page.waitForTimeout(400)
  await expect(globalDrawer(page)).toBeHidden()
  const whStatus = await apiJson(page, '/document-import/status')
  expect(whStatus.status).toBe(200)
  const whModules = Object.fromEntries((whStatus.body.modules || []).map((item) => [item.key, item]))
  expect(whModules.inbound.allowed).toBe(true) // 模块权限本身满足
  const whUpload = await page.evaluate(async () => {
    const form = new FormData()
    form.append('module', 'inbound')
    form.append(
      'files',
      new File(
        ['入库单号：RK-E2E-PERM-WH01\n供应商：鼎力五金制造\n入库仓库：主仓（上海）\n商品编码,商品名称,规格,单位,数量,单价,批次号\nRM-1001,冷轧钢板 Q235,原料,张,1,42,B-1\n'],
        'wh01-inbound-denied.csv',
        { type: 'text/csv' },
      ),
    )
    const response = await fetch('/api/document-import/upload', {
      method: 'POST',
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
      body: form,
    })
    return { status: response.status, body: await response.json() }
  })
  expect(whUpload.status).toBe(403)
  expect(String(whUpload.body.detail || '')).toContain('document:import')
  await page.screenshot({ path: resolve(QA_DIR, 'inbound-import-11-wh01-entry-hidden.png') })
})
