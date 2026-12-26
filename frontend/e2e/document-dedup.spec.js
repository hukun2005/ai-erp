import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

/**
 * 智能重复单据识别 7.0：真实后端 + 真实上传解析，验证前端重复提示、候选对比与人工确认流程。
 * - 同一文件再次上传：提示原始上传人/时间/状态/是否已生成正式单据；允许重复导入但提交被阻止。
 * - 同客户同商品同金额、不同单号：展示疑似重复差异，员工确认/标记为不同单据后才导入。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/AI_DOCUMENT_DEDUP_7')
const ADMIN = { username: 'admin', password: 'admin123' }

test.beforeAll(() => {
  mkdirSync(QA_DIR, { recursive: true })
})

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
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

async function waitTaskStatus(page, taskId, wanted, timeout = 25_000) {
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
  return drawer
}

async function closeGlobalDrawer(page) {
  const drawer = globalDrawer(page)
  if (await drawer.count()) {
    const closeBtn = drawer.getByTestId('global-doc-import-close')
    if (await closeBtn.isVisible().catch(() => false)) await closeBtn.click()
  }
  await expect(drawer).toBeHidden({ timeout: 10_000 })
}

async function closeDetailDrawer(page) {
  const detail = detailDrawer(page)
  if (await detail.isVisible().catch(() => false)) {
    await detail.locator('.detail-head > button').last().click()
    await expect(detail).toBeHidden({ timeout: 10_000 })
  }
}

async function openTaskRow(page, drawer, fileName) {
  const table = drawer.locator('.task-table')
  const row = table.locator('.el-table__row', { hasText: fileName }).first()
  await expect(row).toBeVisible({ timeout: 20_000 })
  await expect(row).toContainText('待确认', { timeout: 25_000 })
  await row.click()
  const detail = detailDrawer(page)
  await expect(detail).toBeVisible()
  await expect(detail.locator('.detail-title')).toContainText(fileName)
  return detail
}

async function uploadFile(page, drawer, name, buffer, { expectDuplicateDialog = false } = {}) {
  const input = drawer.locator('.uploader input[type=file]')
  await input.setInputFiles({ name, mimeType: 'text/csv', buffer })
  const uploadResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/document-import/upload') &&
      response.request().method() === 'POST',
  )
  await drawer.getByRole('button', { name: /开始识别/ }).click()
  let response = await uploadResponse
  let data = await response.json()
  if ((data.duplicates || []).length) {
    const box = page.locator('.el-message-box')
    await expect(box).toBeVisible()
    if (expectDuplicateDialog) {
      await expect(box).toContainText('发现重复文件')
      await expect(box).toContainText('当前文件')
      await expect(box).toContainText('重复类型')
      await expect(box).toContainText('历史任务')
      await expect(box).toContainText('原始上传人')
      await expect(box).toContainText('已生成正式业务单据')
    }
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

async function confirmCommit(page, detail) {
  const submit = detail.getByRole('button', { name: '提交导入' })
  await expect(submit).toBeEnabled({ timeout: 20_000 })
  await submit.click()
  const dialog = page.locator('.el-dialog:visible').filter({ hasText: '确认导入' }).last()
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '确认导入' }).click()
  return dialog
}

test('重复文件提示与对比：确定重复阻止正式入账，疑似重复展示差异并交由员工确认', async ({ page }) => {
  await login(page)
  const drawer = await openGlobalDrawer(page)
  const suffix = Date.now().toString()
  const orderNo = `SO-DEDUP-${suffix}`
  // 每轮用不同单价，避免本地复用开发库时与历史 E2E 订单产生“疑似重复”干扰
  const price = Number((138 + Number(suffix.slice(-2)) / 100).toFixed(2))
  const csv = `\ufeff客户,销售单号,订单日期,商品名称,数量,单价\n华东机电有限公司,${orderNo},2026-12-19,A4 复印纸 70g,2,${price}\n`
  const buffer = Buffer.from(csv, 'utf8')

  // 1) 首次上传并成功提交为销售订单草稿
  const firstTasks = await uploadFile(page, drawer, `销售订单-${suffix}.csv`, buffer)
  const firstId = firstTasks[0].id
  await waitTaskStatus(page, firstId, ['PREVIEW_READY'])
  let detail = await openTaskRow(page, drawer, `销售订单-${suffix}.csv`)
  await confirmCommit(page, detail)
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({ timeout: 20_000 })
  await waitTaskStatus(page, firstId, ['COMPLETED'])
  await closeDetailDrawer(page)

  // 2) 同一文件改名再次上传：弹窗展示原始上传人 / 时间 / 状态 / 是否已生成正式单据
  const secondTasks = await uploadFile(page, drawer, `销售订单-改名重传-${suffix}.csv`, buffer, {
    expectDuplicateDialog: true,
  })
  const secondId = secondTasks[0].id
  await waitTaskStatus(page, secondId, ['PREVIEW_READY'])
  detail = await openTaskRow(page, drawer, `销售订单-改名重传-${suffix}.csv`)
  await expect(detail.getByTestId('document-import-dedup-banner')).toBeVisible()
  await expect(detail.getByTestId('document-import-dedup-banner')).toContainText('确定重复')
  await expect(detail.getByTestId('document-import-dedup-comparison')).toBeVisible()
  await expect(detail.getByTestId('document-import-dedup-banner')).toContainText('已生成正式业务单据')
  await detail.getByRole('button', { name: '查看重复识别依据' }).click()
  await expect(detail.getByTestId('document-import-dedup-evidence')).toContainText('命中的指纹类型')
  await page.screenshot({ path: resolve(QA_DIR, '01-dedup-duplicate-banner.png') })

  // 确定重复：预览行已被正式唯一约束标记错误，提交按钮不可用，不生成第二张正式订单
  const duplicatePreview = await apiJson(page, `/document-import/tasks/${secondId}/preview?page=1&page_size=20`)
  expect(duplicatePreview.body.counts.error).toBe(1)
  expect(JSON.stringify(duplicatePreview.body.items)).toContain('已存在')
  await expect(detail.getByRole('button', { name: '提交导入' })).toBeDisabled()
  const afterBlocked = await apiJson(page, `/sales-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=10`)
  const blockedOrders = (afterBlocked.body.items || []).filter((item) => item.order_no === orderNo)
  expect(blockedOrders.length).toBe(1)
  await closeDetailDrawer(page)

  // 3) 同客户、同日期、同商品与金额，但不同单号：疑似重复，展示差异并交由员工确认
  const newOrderNo = `${orderNo}-B`
  const similarCsv = `\ufeff客户,销售单号,订单日期,商品名称,数量,单价\n华东机电有限公司,${newOrderNo},2026-12-19,A4 复印纸 70g,2,${price}\n`
  const thirdTasks = await uploadFile(
    page,
    drawer,
    `销售订单-疑似-${suffix}.csv`,
    Buffer.from(similarCsv, 'utf8'),
  )
  const thirdId = thirdTasks[0].id
  await waitTaskStatus(page, thirdId, ['PREVIEW_READY'])
  detail = await openTaskRow(page, drawer, `销售订单-疑似-${suffix}.csv`)
  await expect(detail.getByTestId('document-import-dedup-banner')).toContainText('高度疑似重复')
  const comparison = detail.getByTestId('document-import-dedup-comparison')
  await expect(comparison).toBeVisible()
  await expect(comparison).toContainText(newOrderNo)
  await expect(comparison).toContainText('有差异')
  await page.screenshot({ path: resolve(QA_DIR, '02-dedup-suspected-comparison.png') })

  // 直接提交：默认不自动导入，弹窗展示关键字段差异
  let dialog = await confirmCommit(page, detail)
  await expect(dialog.getByTestId('document-import-commit-dedup')).toBeVisible({ timeout: 15_000 })
  await expect(dialog.getByTestId('document-import-commit-dedup')).toContainText('高度疑似重复')
  await expect(dialog.getByTestId('document-import-commit-dedup')).toContainText('有差异')
  await page.screenshot({ path: resolve(QA_DIR, '03-dedup-confirm-dialog.png') })

  // 员工标记为不同单据并导入：记录处理结果后允许创建新草稿
  await dialog.getByTestId('document-import-commit-mark-different').click()
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({ timeout: 20_000 })
  await expect(dialog).toBeHidden({ timeout: 15_000 })
  const committed = await waitTaskStatus(page, thirdId, ['COMPLETED'])
  expect(committed.success_count).toBe(1)
  const afterConfirm = await apiJson(page, `/sales-orders?keyword=${encodeURIComponent(newOrderNo)}&page=1&page_size=10`)
  expect((afterConfirm.body.items || []).some((item) => item.order_no === newOrderNo)).toBe(true)

  await closeDetailDrawer(page)
  await closeGlobalDrawer(page)
})
