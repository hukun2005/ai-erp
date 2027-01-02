import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * 智能文档导入全局入口 / 业务中心上下文 / 单据入口（真实后端 + 真实上传解析，不 mock）。
 * - 上传销售订单 CSV / BOM XLSX / 采购订单 CSV，走现有 doc_import 服务（未配置 LLM 时使用本地规则识别）。
 * - 仅用 API 创建重试所需的供应商主数据（验证“失败→补主数据→重试”闭环）。
 * - 权限裁剪通过管理员 access API 设置用户级 deny，结束时恢复，不影响其他 E2E 用例。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/AI_DOCUMENT_GLOBAL_ENTRY')
const BOM_FIXTURE = resolve(HERE, 'fixtures/document-global-bom.xlsx')

const ADMIN = { username: 'admin', password: 'admin123' }
const SALES01 = { username: 'sales01', password: '123456' }
const SALES02 = { username: 'sales02', password: '123456' }
const FINANCE01 = { username: 'fin01', password: '123456' }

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

async function waitTaskStatus(page, taskId, wanted, timeout = 20_000) {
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
    // 内容完全相同的文件再次上传：后端先返回历史任务，界面要求人工确认“仍然导入”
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

async function confirmCommit(page, detail) {
  await detail.getByRole('button', { name: '提交导入' }).click()
  const dialog = page.locator('.el-dialog:visible').filter({ hasText: '确认导入' }).last()
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '确认导入' }).click()
  await expect(dialog).toBeHidden({ timeout: 15_000 })
}

test('管理员全局入口：销售中心预选 → 上传 CSV → 预览/匹配/原文件 → 确认创建销售草稿 → 模板与历史', async ({ page }) => {
  await login(page, ADMIN)
  const entry = page.getByTestId('global-doc-import-entry')
  await expect(entry).toBeVisible({ timeout: 20_000 })
  await page.screenshot({ path: resolve(QA_DIR, '01-global-entry.png') })

  let drawer = await openGlobalDrawer(page)
  await expect(drawer.getByText('把文件拖到这里')).toBeVisible()
  await expect(drawer.getByText('支持 docx / doc / xlsx / xls / csv', { exact: false })).toBeVisible()
  await expect(drawer.getByTestId('document-import-target-module')).toBeVisible()
  await closeGlobalDrawer(page)

  // 销售中心上下文入口：自动预选 sales_order（销售管理）
  await page.goto('/#/sales-center')
  const centerEntry = page.locator('[data-doc-import-source="sales-center"]')
  await expect(centerEntry).toHaveAttribute('data-doc-import-module', 'sales_order')
  await expect(centerEntry).toHaveAttribute('data-doc-import-available', 'true', { timeout: 20_000 })
  await page.screenshot({ path: resolve(QA_DIR, '02-business-center-context.png') })
  await centerEntry.getByTestId('global-doc-import-context-btn').click()
  drawer = globalDrawer(page)
  await expect(drawer).toBeVisible()
  await expect(drawer.getByTestId('document-import-context-banner')).toContainText('销售中心')
  await expect(drawer.getByTestId('document-import-context-preselected')).toBeVisible()
  await expect(drawer.getByTestId('document-import-context-banner')).toContainText('销售管理')
  await expect(drawer.getByTestId('document-import-target-module')).toContainText('销售管理')

  const suffix = Date.now().toString()
  const orderNo = `SO-E2E-${suffix}`
  const fileName = `销售订单-${suffix}.csv`
  const saleCsv = `\ufeff客户,销售单号,订单日期,商品名称,数量,单价\n华东机电有限公司,${orderNo},2026-12-19,A4 复印纸 70g,2,138\n`

  const tasks = await uploadFile(page, drawer, fileName, 'text/csv', Buffer.from(saleCsv, 'utf8'))
  const taskId = tasks[0].id
  await expect(drawer.getByText(fileName).first()).toBeVisible({ timeout: 20_000 })
  const detail = await openTaskRow(page, drawer, fileName)

  // 真实解析 + 人工指定模块 + 匹配到已有客户/商品
  const task = await waitTaskStatus(page, taskId, ['PREVIEW_READY'])
  expect(task.module).toBe('sales_order')
  expect(task.detection_source).toBe('manual')

  await expect(detail.getByRole('tab', { name: '预览数据' })).toBeVisible()
  await expect(detail.getByText('华东机电有限公司').first()).toBeVisible({ timeout: 15_000 })
  await expect(detail.getByText('往来单位：已匹配').first()).toBeVisible()
  await expect(detail.getByText('商品：已匹配').first()).toBeVisible()
  await page.screenshot({ path: resolve(QA_DIR, '03-import-preview.png') })

  // 原文件查看：真实后端 /tasks/{id}/file（归属 + document:view 校验），CSV 可内联预览
  const originalResponse = await page.request.get(`/api/document-import/tasks/${taskId}/file`, {
    headers: await authHeaders(page),
  })
  expect(originalResponse.status()).toBe(200)
  expect(await originalResponse.text()).toBe(saleCsv)

  await detail.getByTestId('document-import-open-original').click()
  const originalDialog = page.getByTestId('document-import-original-dialog')
  await expect(originalDialog).toBeVisible()
  await expect(originalDialog.getByTestId('document-import-original-csv')).toContainText(orderNo)
  await expect(originalDialog.getByTestId('document-import-original-download')).toBeVisible()
  await originalDialog.locator('.el-dialog__headerbtn').click()
  await expect(originalDialog).toBeHidden()

  // 提交导入 → 人工确认（默认不清空/不直接过账）→ 创建销售订单草稿
  await confirmCommit(page, detail)
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({
    timeout: 20_000,
  })
  await expect(detail.locator('.detail-title')).toContainText('已完成', { timeout: 15_000 })

  const committed = await waitTaskStatus(page, taskId, ['COMPLETED'])
  expect(committed.success_count).toBe(1)
  const orders = await apiJson(page, `/sales-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=10`)
  expect(orders.status).toBe(200)
  const created = (orders.body.items || []).find((item) => item.order_no === orderNo)
  expect(created, JSON.stringify(orders.body)).toBeTruthy()
  expect(created.status).toBe('draft')
  expect(Number(created.total_amount || 0)).toBeCloseTo(276, 2)

  // 映射模板：复用后端已学习映射规则（提交后由后端沉淀，不绕过识别校验）
  await detail.getByRole('tab', { name: '映射模板' }).click()
  await expect(detail.getByTestId('document-import-template-table')).toBeVisible()
  await expect(detail.getByText('服务端已学习的字段映射规则（公共模板）')).toBeVisible()
  await expect(detail.getByText('已验证').first()).toBeVisible({ timeout: 15_000 })
  await page.screenshot({ path: resolve(QA_DIR, '04-import-committed-template.png') })

  await closeDetailDrawer(page)
  // 历史：关闭详情后任务列表仍可看到并再次打开该任务（已完成）
  await expect(drawer.locator('.task-table').getByText(fileName)).toBeVisible()
  const row = drawer.locator('.task-table .el-table__row', { hasText: fileName }).first()
  await expect(row).toContainText('已完成')
  await closeGlobalDrawer(page)
})

test('七个业务中心上下文入口：按真实 registry 预选 / 禁用原因；BOM 中心上传真实 XLSX 并创建 BOM 草稿', async ({ page }) => {
  await login(page, ADMIN)

  const centers = [
    { key: 'sales', route: '/sales-center', center: '销售中心', module: 'sales_order', label: '销售管理', available: true },
    { key: 'purchase', route: '/purchase-center', center: '采购中心', module: 'purchase_order', label: '采购管理', available: true },
    { key: 'inventory', route: '/inventory-center', center: '库存中心', module: 'inventory', label: '库存管理', available: true },
    { key: 'warehouse', route: '/warehouse-center', center: '仓储中心', module: 'inventory', label: '库存管理', available: true, note: '入库单' },
    { key: 'production', route: '/production-center', center: '生产中心', module: 'bom', label: '生产管理（BOM）', available: true },
    { key: 'bom', route: '/bom-center', center: 'BOM 中心', module: 'bom', label: '生产管理（BOM）', available: true },
    { key: 'finance', route: '/finance-center', center: '财务中心', module: 'receivable', label: '财务管理（应收）', available: false, reason: '应收由已确认订单与收款核销推导' },
  ]

  for (const item of centers) {
    await page.goto(`/#${item.route}`)
    const wrapper = page.locator(`[data-doc-center="${item.key}"]`)
    await expect(wrapper).toBeVisible({ timeout: 20_000 })
    await expect(wrapper).toHaveAttribute('data-doc-import-module', item.module)
    await expect(wrapper).toHaveAttribute('data-doc-import-available', String(item.available), {
      timeout: 20_000,
    })
    if (!item.available) {
      await expect(wrapper.getByTestId('global-doc-import-context-btn')).toBeDisabled()
      await expect(wrapper.getByTestId('global-doc-import-context-reason')).toContainText(item.reason)
      if (item.key === 'finance') {
        // 等上一步的重试完成提示消失，避免遮住禁用原因文案
        await page.waitForTimeout(3500)
        await page.screenshot({ path: resolve(QA_DIR, '05-finance-center-disabled-reason.png') })
      }
      continue
    }
    await wrapper.getByTestId('global-doc-import-context-btn').click()
    const drawer = globalDrawer(page)
    await expect(drawer).toBeVisible()
    await expect(drawer.getByTestId('document-import-context-banner')).toContainText(item.center)
    await expect(drawer.getByTestId('document-import-context-preselected')).toBeVisible()
    await expect(drawer.getByTestId('document-import-target-module')).toContainText(item.label)
    if (item.note) {
      await expect(drawer.getByTestId('document-import-context-note')).toContainText(item.note)
    }
    if (item.key === 'warehouse') {
      await page.screenshot({ path: resolve(QA_DIR, '06-warehouse-context-inbound-note.png') })
    }

    if (item.key === 'bom') {
      // 真实 XLSX：BOM 中心预选 bom → 上传解析 → 预览确认 → 提交导入 BOM 草稿
      const bomBuffer = await import('node:fs').then(({ readFileSync }) => readFileSync(BOM_FIXTURE))
      const tasks = await uploadFile(
        page,
        drawer,
        'document-global-bom.xlsx',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        bomBuffer,
      )
      const taskId = tasks[0].id
      const task = await waitTaskStatus(page, taskId, ['PREVIEW_READY'])
      expect(task.module).toBe('bom')
      expect(task.detection_source).toBe('manual')
      expect(task.supported).toBe(true)

      const detail = await openTaskRow(page, drawer, 'document-global-bom.xlsx')
      await expect(detail.getByText('E2E 演示外壳').first()).toBeVisible({ timeout: 15_000 })
      await expect(detail.getByTestId('document-import-module-unavailable')).toHaveCount(0)
      await page.screenshot({ path: resolve(QA_DIR, '07-bom-xlsx-preview.png') })

      await confirmCommit(page, detail)
      await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({
        timeout: 20_000,
      })
      const committed = await waitTaskStatus(page, taskId, ['COMPLETED'])
      expect(committed.success_count).toBe(2)
      const boms = await apiJson(page, '/boms?keyword=BOM-E2E-GLOBAL-001&page=1&page_size=10')
      expect(boms.status).toBe(200)
      const list = boms.body.items || boms.body.data || boms.body
      const created = Array.isArray(list)
        ? list.find((entry) => entry.bom_no === 'BOM-E2E-GLOBAL-001')
        : null
      expect(created, JSON.stringify(boms.body)).toBeTruthy()
      expect(created.status).toBe('inactive')
      expect(created.audit_status).toBe('draft')

      // 再次上传同一份 BOM（人工确认“仍然导入”）：预览仍是可提交的 warning 行，
      // 但提交时后端按 BOM 编号拦截 → 3 行失败，出现“重试失败行”。
      await closeDetailDrawer(page)
      const secondTasks = await uploadFile(
        page,
        drawer,
        'document-global-bom.xlsx',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        bomBuffer,
      )
      const secondTaskId = secondTasks[0].id
      await waitTaskStatus(page, secondTaskId, ['PREVIEW_READY'])
      const secondDetail = await openTaskRow(page, drawer, 'document-global-bom.xlsx')
      await confirmCommit(page, secondDetail)
      await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({
        timeout: 20_000,
      })
      const failed = await waitTaskStatus(page, secondTaskId, ['FAILED', 'PARTIALLY_COMPLETED'])
      expect(failed.failed_count).toBe(2)
      expect(failed.success_count).toBe(0)
      await expect(secondDetail.getByRole('button', { name: '重试失败行' })).toBeVisible({
        timeout: 20_000,
      })

      // 删除刚才导入的草稿 BOM（真实 DELETE API）后点击“重试失败行”：只重试 failed 行并成功
      const deleted = await page.request.delete(`/api/boms/${created.id}`, {
        headers: await authHeaders(page),
      })
      expect(deleted.ok(), await deleted.text()).toBeTruthy()
      const retryResponse = page.waitForResponse(
        (response) =>
          response.url().includes(`/api/document-import/tasks/${secondTaskId}/retry`) &&
          response.request().method() === 'POST',
      )
      await secondDetail.getByRole('button', { name: '重试失败行' }).click()
      const retry = await retryResponse
      expect(retry.ok()).toBeTruthy()
      await expect(page.locator('.el-message').filter({ hasText: '重试完成' }).last()).toBeVisible({
        timeout: 20_000,
      })
      const retried = await waitTaskStatus(page, secondTaskId, ['COMPLETED'])
      expect(retried.success_count).toBe(2)
      expect(retried.failed_count).toBe(0)
      const bomsAfter = await apiJson(page, '/boms?keyword=BOM-E2E-GLOBAL-001&page=1&page_size=10')
      const listAfter = bomsAfter.body.items || bomsAfter.body.data || bomsAfter.body
      expect(
        Array.isArray(listAfter) && listAfter.some((entry) => entry.bom_no === 'BOM-E2E-GLOBAL-001'),
      ).toBe(true)

      await closeDetailDrawer(page)
    }
    await closeGlobalDrawer(page)
  }
})

test('单据入口上下文：采购订单录入工作区预选 purchase_order；采购订单 CSV 匹配后提交为草稿', async ({ page }) => {
  await login(page, ADMIN)

  // 采购订单录入工作区（新建）中带上下文入口，DocRecognize 仍保留
  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '新建采购单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.purchase-tools .doc-recognize')).toBeVisible()
  const entryButton = page.locator('[data-doc-import-source="purchase-order-entry"]')
  await expect(entryButton).toHaveAttribute('data-doc-import-module', 'purchase_order')
  await expect(entryButton).toHaveAttribute('data-doc-import-available', 'true', { timeout: 20_000 })
  await entryButton.getByTestId('global-doc-import-context-btn').click()
  let drawer = globalDrawer(page)
  await expect(drawer).toBeVisible()
  await expect(drawer.getByTestId('document-import-context-banner')).toContainText('采购订单录入')
  await expect(drawer.getByTestId('document-import-context-preselected')).toBeVisible()
  await expect(drawer.getByTestId('document-import-target-module')).toContainText('采购管理')
  await page.screenshot({ path: resolve(QA_DIR, '08-purchase-entry-context.png') })
  await closeGlobalDrawer(page)
  // 采购中心默认页签已是「采购订单」：返回列表关闭录入工作区，避免遮挡中心级导入入口
  const orderEntry = page.getByRole('dialog', { name: '采购订单' })
  await orderEntry.getByRole('button', { name: '返回列表' }).click()
  await expect(orderEntry).toBeHidden({ timeout: 10_000 })

  // 采购中心入口上传采购订单 CSV：供应商/原料均存在 → 预览可确认 → 提交为采购草稿
  await page.goto('/#/purchase-center')
  const centerEntry = page.locator('[data-doc-import-source="purchase-center"]')
  await expect(centerEntry).toHaveAttribute('data-doc-import-available', 'true', { timeout: 20_000 })
  await centerEntry.getByTestId('global-doc-import-context-btn').click()
  drawer = globalDrawer(page)
  await expect(drawer).toBeVisible()
  await expect(drawer.getByTestId('document-import-context-preselected')).toBeVisible()

  const suffix = Date.now().toString()
  const orderNo = `PO-E2E-${suffix}`
  const fileName = `采购订单-${suffix}.csv`
  const csv = `供应商,采购单号,订单日期,商品名称,数量,单价\n鼎力五金制造,${orderNo},2026-12-19,冷轧钢板 Q235,5,42\n`
  const tasks = await uploadFile(page, drawer, fileName, 'text/csv', Buffer.from(csv, 'utf8'))
  const taskId = tasks[0].id
  await waitTaskStatus(page, taskId, ['PREVIEW_READY'])
  const detail = await openTaskRow(page, drawer, fileName)
  await expect(detail.getByText('往来单位：已匹配').first()).toBeVisible()
  await expect(detail.getByText('商品：已匹配').first()).toBeVisible()
  await confirmCommit(page, detail)
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({
    timeout: 20_000,
  })
  const completed = await waitTaskStatus(page, taskId, ['COMPLETED'])
  expect(completed.success_count).toBe(1)
  expect(completed.failed_count).toBe(0)

  const orders = await apiJson(page, `/purchase-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=10`)
  expect(orders.status).toBe(200)
  const created = (orders.body.items || []).find((item) => item.order_no === orderNo)
  expect(created, JSON.stringify(orders.body)).toBeTruthy()
  expect(created.status).toBe('draft')

  await closeDetailDrawer(page)
  await expect(drawer.locator('.task-table').getByText(fileName)).toBeVisible()
  await closeGlobalDrawer(page)
})

test('权限：最终有效权限决定全局入口可见性与业务中心禁用原因；裁剪账号无法调用受限模块上传', async ({ page, request }) => {
  // 普通销售（有 document:import + 销售/客户/报价模块权限）可见入口
  await login(page, SALES01)
  await expect(page.getByTestId('global-doc-import-entry')).toBeVisible({ timeout: 20_000 })

  // 财务角色有 document:import 但后端没有任何“支持导入”的财务模块 → 全局入口隐藏
  await relogin(page, FINANCE01)
  const financeStatus = page.waitForResponse(
    (response) => response.url().includes('/api/document-import/status'),
    { timeout: 15_000 },
  ).catch(() => null)
  await financeStatus
  await expect(page.getByTestId('global-doc-import-entry')).toHaveCount(0)
  await page.goto('/#/finance-center')
  const financeEntry = page.locator('[data-doc-import-source="finance-center"]')
  await expect(financeEntry).toHaveAttribute('data-doc-import-available', 'false', { timeout: 20_000 })
  await expect(financeEntry.getByTestId('global-doc-import-context-reason')).toContainText('应收')

  // 管理员把 sales02 的 document:import 用户级回收
  await relogin(page, ADMIN)
  const adminHeaders = await authHeaders(page)
  const usersResponse = await request.get('/api/users?page=1&page_size=200', { headers: adminHeaders })
  expect(usersResponse.ok()).toBeTruthy()
  const users = await usersResponse.json()
  const sales02 = (users.items || []).find((item) => item.username === 'sales02')
  expect(sales02, JSON.stringify(users)).toBeTruthy()
  const grantsUrl = `/api/access/users/${sales02.id}/grants`
  const setGrants = async (grants) => {
    const response = await request.put(grantsUrl, {
      headers: adminHeaders,
      data: { grants },
    })
    expect(response.ok(), await response.text()).toBeTruthy()
  }

  try {
    await setGrants([{ permission: 'document:import', effect: 'deny', reason: 'e2e 入口可见性测试' }])
    await relogin(page, SALES02)
    await page.waitForTimeout(800)
    await expect(page.getByTestId('global-doc-import-entry')).toHaveCount(0)
    const deniedUpload = await page.evaluate(async () => {
      const form = new FormData()
      form.append(
        'files',
        new File(['客户名称,联系人\n权限裁剪客户,E2E\n'], 'permission-denied.csv', { type: 'text/csv' }),
      )
      const response = await fetch('/api/document-import/upload', {
        method: 'POST',
        headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
        body: form,
      })
      return { status: response.status, body: await response.json() }
    })
    expect(deniedUpload.status).toBe(403)

    // 只回收 sales:manage：仍有可用模块（客户/报价）→ 全局入口可见，但销售中心入口禁用并显示真实原因
    await setGrants([{ permission: 'sales:manage', effect: 'deny', reason: 'e2e 模块权限测试' }])
    await relogin(page, SALES02)
    await expect(page.getByTestId('global-doc-import-entry')).toBeVisible({ timeout: 20_000 })
    await page.goto('/#/sales-center')
    const salesEntry = page.locator('[data-doc-import-source="sales-center"]')
    await expect(salesEntry).toHaveAttribute('data-doc-import-available', 'false', { timeout: 20_000 })
    await expect(salesEntry.getByTestId('global-doc-import-context-reason')).toContainText('sales:manage')
    await page.screenshot({ path: resolve(QA_DIR, '09-trimmed-account-disabled-context.png') })

    const status = await apiJson(page, '/document-import/status')
    expect(status.status).toBe(200)
    const moduleMap = Object.fromEntries(status.body.modules.map((item) => [item.key, item]))
    expect(moduleMap.sales_order.allowed).toBe(false)
    expect(moduleMap.quotation.allowed).toBe(true)
    expect(moduleMap.customer.allowed).toBe(true)

    // 直接在请求里指定被回收的 sales_order：后端 registry 权限校验必须 403
    const deniedModuleUpload = await page.evaluate(async () => {
      const form = new FormData()
      form.append('module', 'sales_order')
      form.append(
        'files',
        new File(
          ['客户,商品名称,数量,单价\n华东机电有限公司,A4 复印纸 70g,1,138\n'],
          'permission-module-denied.csv',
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
    expect(deniedModuleUpload.status).toBe(403)
    expect(String(deniedModuleUpload.body.detail || '')).toContain('sales:manage')
  } finally {
    await setGrants([])
  }
})
