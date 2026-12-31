import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }
const RUN = `${Date.now()}`.slice(-6)
const COMPANY = `E2E新程科技-${RUN}`
const CUSTOMER = `E2E迁移客户-${RUN}`
const CUSTOMER2 = `E2E手工映射客户-${RUN}`
const SKU_FG = `E2E-${RUN}-FG`
const SKU_SF = `E2E-${RUN}-SF`
const SKU_RM = `E2E-${RUN}-RM`
const SO_ARCHIVE = `E2E-SO-${RUN}`
const TMP_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-erp-onboarding-'))

function writeCsv(name, headers, rows) {
  const escape = (value) => {
    const text = value === null || value === undefined ? '' : String(value)
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  const lines = [headers, ...rows].map((row) => row.map(escape).join(','))
  const filePath = path.join(TMP_DIR, name)
  fs.writeFileSync(filePath, `\uFEFF${lines.join('\n')}\n`, 'utf8')
  return filePath
}

async function login(page, account = ADMIN) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function openOnboarding(page) {
  await page.goto('/#/enterprise-onboarding')
  await expect(page.getByRole('heading', { name: '企业初始化与数据迁移' }).first()).toBeVisible()
  await expect(page.getByTestId('onboarding-hero')).toBeVisible()
}

function batchDialog(page) {
  return page.locator('.el-dialog').filter({ has: page.locator('.batch-detail') })
}

async function chooseSelectOption(page, text) {
  const option = page.locator('.el-select-dropdown:visible .el-select-dropdown__item').filter({ hasText: text }).last()
  await expect(option).toBeVisible({ timeout: 5_000 })
  await option.click()
  await expect(page.locator('.el-select-dropdown:visible')).toHaveCount(0, { timeout: 5_000 })
}

async function uploadFile(page, filePath, options = {}) {
  if (options.typeLabel) {
    const typeField = page.locator('.upload-toolbar .field').filter({ hasText: '导入类型' })
    await typeField.locator('.el-select').click()
    await chooseSelectOption(page, options.typeLabel)
  }
  if (options.mode === 'connect') {
    await page.locator('.upload-toolbar').getByText('业务衔接模式').click()
  }
  await page.locator('.upload-drop input[type="file"]').setInputFiles(filePath)
  await page.getByRole('button', { name: '上传并智能识别' }).click()
  const dialog = batchDialog(page)
  await expect(dialog).toBeVisible({ timeout: 30_000 })
  await expect(dialog.locator('.batch-summary')).toBeVisible({ timeout: 30_000 })
  return dialog
}

async function confirmImport(page, dialog, expected = {}) {
  await dialog.getByRole('button', { name: '确认正式导入' }).click()
  const box = page.locator('.el-message-box')
  await expect(box).toBeVisible()
  await box.getByRole('button', { name: '确认导入' }).click()
  await expect(page.locator('.el-message').filter({ hasText: '导入完成' }).last()).toBeVisible({ timeout: 45_000 })
  await expect(dialog.locator('.batch-summary')).toContainText('已完成', { timeout: 30_000 })
  if (expected.success !== undefined) {
    await expect(dialog.locator('.batch-summary')).toContainText(`${expected.success} / ${expected.failed || 0} / ${expected.skipped || 0}`)
  }
}

async function closeDialog(page, dialog) {
  await dialog.getByRole('button', { name: '关闭', exact: true }).click()
  await expect(dialog).toBeHidden({ timeout: 10_000 })
}

async function apiWithToken(page, method, apiPath, token, body) {
  return page.evaluate(
    async ({ method, apiPath, token, body }) => {
      const response = await fetch(`/api${apiPath}`, {
        method,
        headers: {
          Authorization: `Bearer ${token}`,
          ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      const text = await response.text()
      let payload = null
      try {
        payload = text ? JSON.parse(text) : null
      } catch {
        payload = text
      }
      return { status: response.status, payload }
    },
    { method, apiPath, token, body },
  )
}

async function loginToken(page, account) {
  return page.evaluate(async (account) => {
    const response = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(account),
    })
    const data = await response.json()
    return data.access_token
  }, account)
}

async function uploadViaApi(page, token, filename, content, extra = {}) {
  return page.evaluate(
    async ({ token, filename, content, extra }) => {
      const form = new FormData()
      form.append('files', new File([content], filename, { type: 'text/csv' }))
      Object.entries(extra).forEach(([key, value]) => form.append(key, String(value)))
      const response = await fetch('/api/onboarding/migration/upload', {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      })
      const text = await response.text()
      let payload = null
      try {
        payload = text ? JSON.parse(text) : null
      } catch {
        payload = text
      }
      return { status: response.status, payload }
    },
    { token, filename, content, extra },
  )
}

test.describe.serial('企业初始化与数据迁移中心', () => {
  test.afterAll(() => {
    try {
      fs.rmSync(TMP_DIR, { recursive: true, force: true })
    } catch {
      // 忽略临时目录清理失败
    }
  })

  test('1. 新企业管理员首次登录展示引导，进入中心、完成基础设置并下载模板', async ({ page }) => {
    const errors = []
    page.on('pageerror', (error) => errors.push(String(error)))

    await login(page)
    const welcome = page.locator('.onboarding-welcome')
    await expect(welcome).toBeVisible()
    await expect(welcome.getByRole('heading', { name: '欢迎使用 AI-ERP' })).toBeVisible()
    await expect(welcome).toContainText('在正式开始使用之前，请完成企业基础信息、业务资料和历史数据初始化。')
    await expect(welcome).toContainText('初始化进度')
    await welcome.getByRole('button', { name: '开始企业初始化' }).click()

    await expect(page).toHaveURL(/enterprise-onboarding/)
    await expect(page.getByTestId('onboarding-hero')).toContainText('尚未开始')
    await page.getByRole('button', { name: '开始企业初始化' }).first().click()
    await expect(page.getByTestId('onboarding-hero')).toContainText('初始化中')

    await page.getByTestId('nav-profile').click()
    await page.getByPlaceholder('请输入企业全称').fill(COMPANY)
    await page.getByPlaceholder('请输入企业简称').fill('E2E新程')
    await page.getByPlaceholder('企业联系人').fill('王经理')
    await page.getByPlaceholder('联系电话').fill('13800002222')
    await page.getByRole('button', { name: '保存企业基础信息' }).click()
    await expect(page.locator('.el-message').filter({ hasText: '企业基础信息已保存' }).last()).toBeVisible()
    await expect(page.getByTestId('onboarding-hero')).toContainText(COMPANY)

    // 第二入口：系统管理 → 初始化与数据迁移
    await page.goto('/#/system-center')
    await page.getByRole('tab', { name: '初始化与数据迁移' }).click()
    await expect(page.getByRole('heading', { name: '企业初始化与数据迁移' }).first()).toBeVisible()
    await openOnboarding(page)

    await page.getByTestId('nav-templates').click()
    const customerCard = page.locator('.template-card').filter({ hasText: '客户资料' }).first()
    await expect(customerCard).toBeVisible()
    const downloadPromise = page.waitForEvent('download')
    await customerCard.getByRole('button', { name: '下载模板' }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toContain('客户资料')
    expect(download.suggestedFilename()).toMatch(/\.xlsx$/)
    expect(errors).toEqual([])
  })

  test('2. 上传客户资料→AI 自动识别字段→人工确认映射→重复客户检查→正式导入→重复文件识别', async ({ page }) => {
    await login(page)
    await openOnboarding(page)
    await page.getByTestId('nav-master_data').click()

    const customerFile = writeCsv(
      '客户资料.csv',
      ['客户名称', '联系人', '联系电话'],
      [
        [CUSTOMER, '张三', '13800000001'],
        [CUSTOMER, '张三', '13800000001'],
      ],
    )
    const dialog = await uploadFile(page, customerFile)
    await expect(dialog).toContainText('客户资料')
    await expect(dialog.locator('.mapping-table-wrap')).toContainText('客户名称')
    await expect(dialog.locator('.mapping-table-wrap')).toContainText('100%')

    await dialog.getByRole('tab', { name: '导入前预览' }).click()
    await expect(dialog.locator('.el-tab-pane:visible .preview-summary')).toContainText('校验成功 1')
    await expect(dialog.locator('.el-tab-pane:visible .preview-summary')).toContainText('跳过 1')

    await confirmImport(page, dialog, { success: 1, skipped: 1 })
    await closeDialog(page, dialog)

    // 后续重复上传相同文件：识别为重复文件并禁止重复导入
    await page.locator('.upload-drop input[type="file"]').setInputFiles(customerFile)
    await page.getByRole('button', { name: '上传并智能识别' }).click()
    const duplicateDialog = batchDialog(page)
    await expect(duplicateDialog).toBeVisible({ timeout: 30_000 })
    await expect(duplicateDialog.locator('.batch-summary')).toContainText('重复文件')
    await expect(duplicateDialog).toContainText('禁止重复导入')
    await closeDialog(page, duplicateDialog)

    // 人工映射：未知表头文件需要人工选择导入类型并映射字段后才能预览导入
    const manualFile = writeCsv('未知结构资料.csv', ['列A', '列B'], [[CUSTOMER2, '李四']])
    const manualDialog = await uploadFile(page, manualFile)
    await expect(manualDialog.locator('.batch-summary')).toContainText('待确认映射')
    const typeSelect = manualDialog.locator('.mapping-toolbar .field').filter({ hasText: '导入类型' }).locator('.el-select')
    await typeSelect.click()
    await chooseSelectOption(page, '客户资料')
    const nameRow = manualDialog.locator('.mapping-table-wrap .el-table__row').filter({ hasText: '客户名称' }).first()
    await nameRow.locator('.el-select').click()
    await chooseSelectOption(page, '列A')
    const contactRow = manualDialog.locator('.mapping-table-wrap .el-table__row').filter({ hasText: '联系人' }).first()
    await contactRow.locator('.el-select').click()
    await chooseSelectOption(page, '列B')
    await manualDialog.getByRole('button', { name: '保存映射并重新预览' }).click()
    await expect(page.locator('.el-message').filter({ hasText: '字段映射已确认' }).last()).toBeVisible()
    await expect(manualDialog.locator('.el-tab-pane:visible .preview-summary')).toContainText('校验成功 1')
    await confirmImport(page, manualDialog, { success: 1 })
    await closeDialog(page, manualDialog)
  })

  test('3. 导入商品、多级 BOM、库存期初、历史销售、应收与科目期初并完成财务确认与关联检查', async ({ page }) => {
    await login(page)
    await openOnboarding(page)

    await page.getByTestId('nav-master_data').click()
    const productFile = writeCsv(
      '商品资料.csv',
      ['商品编码', '商品名称', '规格型号', '物料类型', '计量单位'],
      [
        [SKU_FG, 'E2E成品', '标准', '成品', '件'],
        [SKU_SF, 'E2E半成品', '标准', '半成品', '件'],
        [SKU_RM, 'E2E原材料', '标准', '原材料', '个'],
      ],
    )
    const productDialog = await uploadFile(page, productFile)
    await confirmImport(page, productDialog, { success: 3 })
    await closeDialog(page, productDialog)

    const bomFile = writeCsv(
      '多级BOM.csv',
      ['BOM编号', '父物料编码', '版本', '子物料编码', '用量', '单位', '损耗率'],
      [
        [`BOM-${RUN}-TOP`, SKU_FG, 'V1', SKU_SF, 1, '件', 1],
        [`BOM-${RUN}-MID`, SKU_SF, 'V1', SKU_RM, 2, '个', 2],
      ],
    )
    const bomDialog = await uploadFile(page, bomFile)
    await confirmImport(page, bomDialog, { success: 2 })
    await closeDialog(page, bomDialog)

    await page.getByTestId('nav-inventory_opening').click()
    const stockFile = writeCsv(
      '库存期初.csv',
      ['仓库编码', '库位编码', '商品编码', '批次号', '库存数量', '可用数量', '冻结数量', '预留数量', '库存成本', '库存金额'],
      [['MAIN', 'A-01', SKU_FG, `E2E-B-${RUN}`, 5, 4, 1, 0, 10, 50]],
    )
    const stockDialog = await uploadFile(page, stockFile)
    await confirmImport(page, stockDialog, { success: 1 })
    await closeDialog(page, stockDialog)

    await page.getByTestId('nav-history').click()
    const salesFile = writeCsv(
      '历史销售订单.csv',
      ['销售单号', '客户名称', '订单日期', '状态', '商品编码', '数量', '单价', '已出库数量', '已退货数量', '剩余数量'],
      [[SO_ARCHIVE, CUSTOMER, '2025-12-01', '已完成', SKU_FG, 2, 100, 2, 0, 0]],
    )
    const salesDialog = await uploadFile(page, salesFile)
    await expect(salesDialog).toContainText('历史档案模式')
    await confirmImport(page, salesDialog, { success: 1 })
    await closeDialog(page, salesDialog)

    await page.getByTestId('nav-finance_opening').click()
    const receivableFile = writeCsv(
      '应收期初.csv',
      ['客户名称', '金额', '期间'],
      [[CUSTOMER, 1200, '2026-01']],
    )
    const receivableDialog = await uploadFile(page, receivableFile, { typeLabel: '应收账款期初' })
    await confirmImport(page, receivableDialog, { success: 1 })
    await closeDialog(page, receivableDialog)

    const accountFile = writeCsv(
      '科目期初.csv',
      ['科目编码', '科目名称', '期间', '借方期初', '贷方期初'],
      [
        ['1002', '银行存款', '2026-01', 1000, 0],
        ['2001', '短期借款', '2026-01', 0, 1000],
      ],
    )
    const accountDialog = await uploadFile(page, accountFile, { typeLabel: '会计科目期初余额' })
    await confirmImport(page, accountDialog, { success: 2 })
    await closeDialog(page, accountDialog)

    const financeRow = page.locator('.finance-section .el-table__row').filter({ hasText: '2026-01' }).first()
    await expect(financeRow).toContainText('借贷平衡')
    await financeRow.getByRole('button', { name: '财务确认并生成期初凭证' }).click()
    const confirmBox = page.locator('.el-message-box')
    await expect(confirmBox).toBeVisible()
    await confirmBox.locator('input').fill('E2E 期初核对完成')
    await confirmBox.getByRole('button', { name: '确认并生成期初凭证' }).click()
    await expect(page.locator('.el-message').filter({ hasText: '已确认 2 条期初余额并生成期初凭证' }).last()).toBeVisible()
    await expect(financeRow).toContainText('0 / 2 / 0')

    await page.getByTestId('nav-plan').click()
    await page.getByRole('button', { name: '重新分析生成计划' }).click()
    await expect(page.locator('.plan-grid')).toBeVisible()
    await expect(page.locator('.plan-grid')).toContainText('推荐导入依赖顺序')
    await expect(page.locator('.plan-grid')).toContainText('多文件关联识别')
    await expect(page.locator('.plan-grid')).toContainText('可关联客户资料')
    await expect(page.locator('.plan-grid')).toContainText('可关联商品资料')
  })

  test('4. 模拟导入中断并恢复、生成初始化报告并正式启用企业', async ({ page }) => {
    await login(page)
    await openOnboarding(page)

    // 模拟导入中断：通过 API 分批处理前 10 行后暂停，再在界面恢复
    const token = await page.evaluate(() => localStorage.getItem('erp_token'))
    const rows = Array.from({ length: 30 }, (_, index) => `E2E-中断客户-${RUN}-${index}`)
    const content = `\uFEFF客户名称\n${rows.join('\n')}\n`
    const uploaded = await uploadViaApi(page, token, '中断恢复客户.csv', content, { import_type: 'customer', data_mode: 'archive' })
    expect(uploaded.status).toBe(200)
    const batchId = uploaded.payload.batches[0].id
    const paused = await apiWithToken(page, 'POST', `/onboarding/migration/batches/${batchId}/import`, token, { background: false, stop_after_rows: 10 })
    expect(paused.status).toBe(200)
    expect(paused.payload.status).toBe('PAUSED')
    expect(paused.payload.processed_rows).toBe(10)

    await page.getByTestId('nav-batches').click()
    const row = page.locator('.el-table__row').filter({ hasText: '中断恢复客户.csv' }).first()
    await expect(row).toContainText('已暂停')
    await row.getByRole('button', { name: '查看详情' }).click()
    const dialog = batchDialog(page)
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('.batch-summary')).toContainText('已暂停')
    await dialog.getByRole('button', { name: '恢复/重试导入' }).click()
    await expect(page.locator('.el-message').filter({ hasText: '批次已恢复' }).last()).toBeVisible({ timeout: 30_000 })
    await expect(dialog.locator('.batch-summary')).toContainText('已完成')
    await expect(dialog.locator('.batch-summary')).toContainText('30 / 0 / 0')
    await closeDialog(page, dialog)

    await page.getByTestId('nav-review_activate').click()
    await page.getByRole('button', { name: '生成初始化报告' }).click()
    const reportDialog = page.locator('.el-dialog').filter({ hasText: 'AI-ERP 企业初始化与数据迁移报告' })
    await expect(reportDialog).toBeVisible()
    await expect(reportDialog).toContainText(COMPANY)
    await expect(reportDialog).toContainText('迁移批次明细')
    const reportDownload = page.waitForEvent('download')
    await reportDialog.getByRole('button', { name: '导出报告 JSON' }).click()
    const exported = await reportDownload
    expect(exported.suggestedFilename()).toContain('初始化报告')
    await reportDialog.getByRole('button', { name: '关闭此对话框' }).click()

    await page.getByRole('button', { name: '确认正式启用企业' }).click()
    const activateBox = page.locator('.el-message-box')
    await expect(activateBox).toBeVisible()
    await activateBox.locator('input').fill('E2E 初始化核对完成，正式启用')
    await activateBox.getByRole('button', { name: '确认正式启用' }).click()
    await expect(page.locator('.el-message').filter({ hasText: '企业已正式启用' }).last()).toBeVisible()
    await expect(page.getByTestId('onboarding-hero')).toContainText('已正式启用')

    await page.goto('/#/dashboard')
    await expect(page.getByRole('heading', { name: '经营看板' }).first()).toBeVisible()
    await expect(page.locator('.onboarding-welcome')).toHaveCount(0)
  })

  test('5. 权限校验与跨租户数据隔离', async ({ page }) => {
    await login(page)
    await openOnboarding(page)

    // 销售角色无企业初始化权限
    const salesToken = await loginToken(page, { username: 'sales01', password: '123456' })
    const salesStatus = await apiWithToken(page, 'GET', '/onboarding/status', salesToken)
    expect(salesStatus.status).toBe(403)
    const salesUpload = await uploadViaApi(page, salesToken, '无权销售订单.csv', '销售单号\nX\n', { import_type: 'sales_order', data_mode: 'archive' })
    expect(salesUpload.status).toBe(403)

    // 财务角色可查看与处理财务期初，但不能导入历史销售
    const financeToken = await loginToken(page, { username: 'fin01', password: '123456' })
    const financeStatus = await apiWithToken(page, 'GET', '/onboarding/status', financeToken)
    expect(financeStatus.status).toBe(200)
    const financeHistory = await uploadViaApi(page, financeToken, '财务越权历史销售.csv', '销售单号\nX\n', { import_type: 'sales_order', data_mode: 'archive' })
    expect(financeHistory.status).toBe(403)

    // 跨租户：创建独立租户 B 管理员，B 的批次对默认租户不可见且不可操作
    const backendDir = path.resolve(process.cwd(), '../backend')
    const script = [
      'from app.database import SessionLocal',
      'from app.models import User',
      'from app.security import create_access_token, hash_password',
      'db = SessionLocal()',
      'u = db.query(User).filter(User.username == "e2e_tenant_b_admin").first()',
      'if not u:',
      '    u = User(username="e2e_tenant_b_admin", hashed_password=hash_password("x"), full_name="E2E租户B", role="admin", is_active=True, tenant_id="tenant-e2e-b")',
      '    db.add(u); db.commit(); db.refresh(u)',
      'print(create_access_token(u.id, u.username))',
    ].join('\n')
    const tenantBOutput = execFileSync('python', ['-c', script], { cwd: backendDir, env: process.env, encoding: 'utf8' })
    const tenantBToken = tenantBOutput.trim().split(/\r?\n/).filter(Boolean).pop().trim()
    expect(tenantBToken.length).toBeGreaterThan(20)

    const tenantBStatus = await apiWithToken(page, 'GET', '/onboarding/status', tenantBToken)
    expect(tenantBStatus.status).toBe(200)
    expect(tenantBStatus.payload.tenant_id).toBe('tenant-e2e-b')

    const tenantBCustomer = `\uFEFF客户名称\n租户B专属客户-${RUN}\n`
    const tenantBUpload = await uploadViaApi(page, tenantBToken, '租户B客户.csv', tenantBCustomer, { import_type: 'customer', data_mode: 'archive' })
    expect(tenantBUpload.status).toBe(200)
    const tenantBBatchId = tenantBUpload.payload.batches[0].id

    const adminToken = await page.evaluate(() => localStorage.getItem('erp_token'))
    const crossRead = await apiWithToken(page, 'GET', `/onboarding/migration/batches/${tenantBBatchId}`, adminToken)
    expect(crossRead.status).toBe(404)
    const crossImport = await apiWithToken(page, 'POST', `/onboarding/migration/batches/${tenantBBatchId}/import`, adminToken, { background: false })
    expect(crossImport.status).toBe(404)
    const ownRead = await apiWithToken(page, 'GET', `/onboarding/migration/batches/${tenantBBatchId}`, tenantBToken)
    expect(ownRead.status).toBe(200)
    expect(ownRead.payload.tenant_id).toBe('tenant-e2e-b')

    const defaultStatus = await apiWithToken(page, 'GET', '/onboarding/status', adminToken)
    expect(defaultStatus.status).toBe(200)
    expect(defaultStatus.payload.tenant_id).toBe('default')
    expect(defaultStatus.payload.counts.batches).not.toBe(tenantBStatus.payload.counts.batches + 1)
  })
})
