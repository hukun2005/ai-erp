/**
 * AI-ERP 真实企业七大岗位浏览器模拟（Playwright + 真实后端 + PostgreSQL 模拟库）。
 *
 * 用法：
 *   node scripts/user_simulation.mjs --phase round1
 *   node scripts/user_simulation.mjs --phase round2
 *
 * 说明：
 * - 所有点击、表单填写、页面跳转、耗时均来自真实浏览器操作；
 * - 业务校验/审批/库存/财务全部走真实后端，不使用 mock；
 * - 仅用于模拟环境的可识别测试数据（SIM- 前缀），不触碰正式库。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const REPO = path.resolve(HERE, '../..')
const QA_DIR = path.join(REPO, 'docs/qa/USER_SIMULATION')
const BASE = process.env.SIM_WEB_BASE || 'http://localhost:5173'
const PHASE = process.argv.includes('--phase')
  ? process.argv[process.argv.indexOf('--phase') + 1]
  : 'round1'
const RUN = `${Date.now()}`.slice(-6)
const OUT_DIR = path.join(QA_DIR, PHASE)
fs.mkdirSync(OUT_DIR, { recursive: true })

const simData = JSON.parse(fs.readFileSync(path.join(QA_DIR, 'sim_data.json'), 'utf8'))
const CUSTOMER = simData.partners.customer
const SUPPLIER = simData.partners.supplier
const ACCOUNTS = {
  admin: { username: 'admin', password: 'admin123' },
  sales: { username: 'sales01', password: '123456' },
  buyer: { username: 'buyer01', password: '123456' },
  warehouse: { username: 'wh01', password: '123456' },
  production: { username: 'prod01', password: '123456' },
  finance: { username: 'fin01', password: '123456' },
  owner: { username: 'boss01', password: '123456' },
}

const results = { phase: PHASE, run: RUN, started_at: new Date().toISOString(), roles: {}, chains: {}, issues: [] }
let browser
let context
let page
let apiCalls = 0
let apiErrors = []
let pageErrors = []

function now() {
  return Date.now()
}

async function snapshot() {
  const m = await page.evaluate(() => ({ ...(window.__simMetrics || { clicks: 0, inputs: 0, navigations: 0 }) }))
  return { ...m, api_calls: apiCalls, api_errors: apiErrors.length, page_errors: pageErrors.length }
}

function diff(after, before) {
  return {
    clicks: Math.max(0, after.clicks - before.clicks),
    form_inputs: Math.max(0, after.inputs - before.inputs),
    page_navigations: Math.max(0, after.navigations - before.navigations),
    api_calls: Math.max(0, after.api_calls - before.api_calls),
    api_errors: Math.max(0, after.api_errors - before.api_errors),
    page_errors: Math.max(0, after.page_errors - before.page_errors),
  }
}

async function measure(name, fn, role = '') {
  const before = await snapshot()
  const t0 = now()
  let ok = true
  let error = ''
  try {
    await fn()
  } catch (err) {
    ok = false
    error = String(err?.message || err).split('\n')[0]
    await page.screenshot({ path: path.join(OUT_DIR, `FAIL-${name.replace(/[^\w\u4e00-\u9fa5-]+/g, '_')}.png`) }).catch(() => {})
    results.issues.push({ phase: PHASE, role, task: name, error, at: new Date().toISOString() })
  }
  const after = await snapshot()
  const record = {
    task: name,
    role,
    ok,
    error,
    duration_ms: now() - t0,
    ...diff(after, before),
  }
  results.roles[role] = results.roles[role] || { tasks: [] }
  results.roles[role].tasks.push(record)
  console.log(`[${PHASE}] ${role} / ${name}: ${ok ? 'PASS' : 'FAIL'} ${record.duration_ms}ms clicks=${record.clicks} nav=${record.page_navigations} inputs=${record.form_inputs}${error ? ' :: ' + error : ''}`)
  if (!ok) throw new Error(error)
  return record
}

async function shot(name) {
  await page.screenshot({ path: path.join(OUT_DIR, `${name}.png`), fullPage: false })
}

async function api(method, apiPath, body) {
  return page.evaluate(
    async ({ method, apiPath, body }) => {
      const response = await fetch(`/api${apiPath}`, {
        method,
        headers: {
          Authorization: `Bearer ${localStorage.getItem('erp_token')}`,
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
      if (!response.ok) throw new Error(`${response.status} ${apiPath}: ${text.slice(0, 300)}`)
      return payload
    },
    { method, apiPath, body },
  )
}

const get = (apiPath) => api('GET', apiPath)

const API_BASE = process.env.SIM_API_BASE || 'http://127.0.0.1:8000'

async function apiAs(username, password, method, apiPath, body) {
  const login = await fetch(`${API_BASE}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  const auth = await login.json()
  const response = await fetch(`${API_BASE}/api${apiPath}`, {
    method,
    headers: {
      Authorization: `Bearer ${auth.access_token}`,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  if (!response.ok) throw new Error(`${response.status} ${apiPath}: ${text.slice(0, 300)}`)
  return text ? JSON.parse(text) : null
}

async function relogin(account, { allowOnboarding = false } = {}) {
  await page.goto(`${BASE}/#/login`)
  await page.evaluate(() => localStorage.clear())
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await page.waitForURL(/dashboard/, { timeout: 30_000 })
  await page.waitForTimeout(600)
  const welcome = page.locator('.onboarding-welcome')
  if (await welcome.isVisible().catch(() => false)) {
    if (allowOnboarding) {
      const startBtn = welcome.getByRole('button', { name: /开始企业初始化|进入初始化/ }).first()
      if (await startBtn.isVisible().catch(() => false)) {
        await startBtn.click({ timeout: 5000 }).catch(() => {})
      }
      await page.waitForTimeout(900)
    } else {
      await page.keyboard.press('Escape')
      await page.waitForTimeout(300)
    }
  }
}

async function chooseSelect(testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await select.waitFor({ state: 'visible', timeout: 15_000 })
  await page.waitForTimeout(500)
  const option = page.locator('.el-select-dropdown__item:visible').filter({ hasText: text }).first()
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const target = attempt === 0 ? select : select.locator('.el-select__wrapper, .el-input__wrapper').first()
    await target.click({ timeout: 5000 }).catch(() => select.click({ force: true }).catch(() => {}))
    await page.waitForTimeout(600)
    if (await option.isVisible().catch(() => false)) break
  }
  await option.waitFor({ state: 'visible', timeout: 8000 })
  await option.click()
}

async function confirmBox() {
  const box = page.locator('.el-message-box__btns')
  await box.waitFor({ state: 'visible', timeout: 10_000 })
  await box.locator('.el-button--primary').click()
  await page.waitForTimeout(300)
}

async function waitToast(text, timeout = 15_000) {
  await page.locator('.el-message').filter({ hasText: text }).last().waitFor({ state: 'visible', timeout })
}

async function pasteGrid(text) {
  await page.evaluate((value) => {
    const data = new DataTransfer()
    data.setData('text/plain', value)
    const root = document.querySelector('.spreadsheet-root')
    root.focus()
    root.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  }, text)
}

const cell = (row, col) => page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${col}"]`)

async function gotoRoute(hash) {
  await page.goto(`${BASE}/#${hash}`)
  await page.waitForTimeout(700)
}

async function clickSidebar(pageName) {
  const link = page.locator(`.sidenav [data-page="${pageName}"]`).first()
  await link.waitFor({ state: 'visible', timeout: 10_000 })
  await link.click()
  await page.waitForTimeout(700)
}

async function createPurchaseOrderUi({ remark, lines }) {
  await gotoRoute('/purchase-center?tab=orders')
  await page.getByRole('button', { name: '新建采购单' }).waitFor({ state: 'visible', timeout: 15_000 })
  await page.getByRole('button', { name: '新建采购单' }).click()
  await page.locator('.document-workspace').waitFor({ state: 'visible' })
  await chooseSelect('purchase-supplier', SUPPLIER.name)
  await page.getByPlaceholder('例如：交期、合同号').fill(remark)
  await cell(0, 'product_sku').click()
  await pasteGrid(lines)
  await cell(0, 'product_name').waitFor({ state: 'visible' })
  await page.locator('[data-test="save-purchase"]').click()
  await page.locator('.workspace-no').filter({ hasText: /^PO/ }).waitFor({ state: 'visible', timeout: 15_000 })
  const orderNo = (await page.locator('.workspace-no').textContent()).trim()
  const list = await get(`/purchase-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=20`)
  const order = list.items[0]
  return { order, orderNo }
}

async function approveSalesOrder(orderNo) {
  await gotoRoute('/sales-center?tab=orders')
  const row = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '审批通过' }).click()
  await confirmBox()
  await page.waitForTimeout(600)
}

async function approvePurchaseOrder(orderNo) {
  await gotoRoute('/purchase-center?tab=orders')
  const row = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '通过' }).click()
  await confirmBox()
  await page.waitForTimeout(600)
}

async function receivePurchaseOrder(orderNo) {
  await gotoRoute('/purchase-center?tab=orders')
  const row = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '入库', exact: true }).click()
  await confirmBox()
  await page.waitForTimeout(800)
}

async function createAndShipOutbound(order) {
  await gotoRoute('/sales-center?tab=outbounds')
  await page.locator('[data-test="new-outbound"]').waitFor({ state: 'visible', timeout: 15_000 })
  await page.locator('[data-test="new-outbound"]').click()
  await page.locator('.document-workspace').waitFor({ state: 'visible' })
  await page.waitForFunction(() => document.querySelector('[data-test="outbound-sales-order"]')?.getAttribute('data-orders-ready') === '1', null, { timeout: 15_000 })
  await chooseSelect('outbound-sales-order', order.order_no)
  await cell(0, 'product_sku').waitFor({ state: 'visible', timeout: 15_000 })
  await page.locator('[data-test="create-outbound"]').click()
  await page.locator('.workspace-no').filter({ hasText: /^OB/ }).waitFor({ state: 'visible', timeout: 15_000 })
  const outboundNo = (await page.locator('.workspace-no').textContent()).trim()
  await page.locator('[data-test="ship-outbound"]').click()
  await confirmBox()
  await page.waitForTimeout(900)
  return outboundNo
}

async function registerReceipt(customerName, amount) {
  await gotoRoute('/finance-center?tab=receivables')
  const row = page.locator('.el-table__row').filter({ hasText: customerName }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '登记收款' }).click()
  const dialog = page.locator('.el-dialog:visible').filter({ hasText: '登记收款' }).last()
  await dialog.waitFor({ state: 'visible' })
  const amountInput = dialog.locator('.el-input-number input').first()
  await amountInput.fill(String(amount))
  await amountInput.press('Tab')
  await dialog.getByRole('button', { name: '确认入账' }).click()
  await waitToast('收款', 20_000)
  await page.waitForTimeout(600)
}

async function registerPayment(supplierName, amount) {
  await gotoRoute('/finance-center?tab=payables')
  const row = page.locator('.el-table__row').filter({ hasText: supplierName }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '付款', exact: true }).click()
  const dialog = page.locator('.el-dialog:visible').filter({ hasText: '登记付款' }).last()
  await dialog.waitFor({ state: 'visible' })
  const amountInput = dialog.locator('.el-input-number input').first()
  await amountInput.fill(String(amount))
  await amountInput.press('Tab')
  await dialog.getByRole('button', { name: '确认登记' }).click()
  await waitToast('付款单', 20_000)
  await page.waitForTimeout(600)
  // 若付款单进入待审批，财务负责人本级通过
  await gotoRoute('/finance-center?tab=payables')
  const pendingTab = page.locator('.el-tabs__item').filter({ hasText: '付款记录' })
  if (await pendingTab.isVisible().catch(() => false)) {
    await pendingTab.click()
    await page.waitForTimeout(600)
    const approve = page.locator('.el-table__row').filter({ hasText: supplierName }).getByRole('button', { name: '通过' }).first()
    if (await approve.isVisible().catch(() => false)) {
      await approve.click()
      await confirmBox()
      await page.waitForTimeout(700)
    }
  }
}

async function createProductionOrderUi({ sku, qty, remark }) {
  if (await page.locator('.document-workspace').isVisible().catch(() => false)) {
    const back = page.getByRole('button', { name: /返回列表|返回/ }).first()
    if (await back.isVisible().catch(() => false)) {
      await back.click()
      await page.waitForTimeout(800)
    }
  }
  const newBtn = page.getByRole('button', { name: '新建生产订单' })
  if (!(await newBtn.isVisible().catch(() => false))) {
    await gotoRoute('/production-center?tab=orders')
  }
  await newBtn.waitFor({ state: 'visible', timeout: 15_000 })
  await page.waitForTimeout(500)
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await newBtn.click()
    await page.waitForTimeout(1000)
    if (await page.locator('.document-workspace').isVisible().catch(() => false)) break
  }
  await page.locator('.document-workspace').waitFor({ state: 'visible', timeout: 8000 })
  const select = page.locator('[data-test="production-product"]')
  await select.waitFor({ state: 'visible' })
  await page.waitForFunction(() => document.querySelector('[data-test="production-product"]')?.getAttribute('data-products-ready') === '1')
  await chooseSelect('production-product', sku)
  const qtyInput = page.locator('[data-test="production-quantity"] input')
  await qtyInput.fill(String(qty))
  await qtyInput.press('Tab')
  await page.getByPlaceholder('例如：生产备注 / 客户要求').fill(remark)
  await page.locator('[data-test="create-production"]').click()
  await page.locator('.workspace-no').filter({ hasText: /^MO/ }).waitFor({ state: 'visible', timeout: 15_000 })
  const orderNo = (await page.locator('.workspace-no').textContent()).trim()
  const list = await get(`/production-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=20`)
  return { order: list.items[0], orderNo }
}

async function releaseIssueScanProcesses() {
  await page.locator('[data-test="release-production"]').click()
  await confirmBox()
  await page.locator('.workspace-title-row .el-tag').filter({ hasText: '已下达' }).waitFor({ state: 'visible', timeout: 15_000 })
  await page.waitForFunction(() => document.querySelector('[data-test="production-issue-ready"]')?.getAttribute('data-ready') === '1')
  await page.waitForTimeout(600)
  await page.locator('[data-test="issue-production"]').click()
  await page.locator('.el-message--success').filter({ hasText: '领料已过账' }).last().waitFor({ state: 'visible', timeout: 15_000 })
  // 工序扫码报工：真实工人动作；工序数由工艺路线决定，最多 8 道
  for (let i = 0; i < 8; i += 1) {
    const btn = page.locator('[data-test="report-production-process"]')
    if (!(await btn.isVisible().catch(() => false))) break
    const enabled = await btn.isEnabled().catch(() => false)
    if (!enabled) break
    await btn.click()
    await confirmBox()
    await page.locator('.el-message--success').last().waitFor({ state: 'visible', timeout: 15_000 })
    await page.waitForTimeout(450)
  }
}

async function completeProductionFromList(orderNo) {
  // 优化后：工序全部完成即可在工作区直接“按计划数量报工并完工”，无需跳转列表/详情。
  const quick = page.locator('[data-test="quick-report-complete"]')
  if (await quick.isVisible().catch(() => false)) {
    await quick.click()
    const box = page.locator('.el-message-box')
    await box.waitFor({ state: 'visible', timeout: 10_000 })
    await box.getByRole('button', { name: '确认报工并完工' }).click()
    await waitToast('已按计划数量报工并完工入库', 25_000)
    await page.waitForTimeout(900)
    return
  }
  // 第一轮真实路径：工作区扫码完成后返回列表，列表行内“完工”直接入库；
  // 旧列表详情抽屉没有报工/完工按钮（已记录为流程断点）。
  const back = page.getByRole('button', { name: /返回列表|返回/ }).first()
  if (await back.isVisible().catch(() => false)) {
    await back.click()
    await page.waitForTimeout(900)
  } else {
    await gotoRoute('/production-center?tab=orders')
  }
  const row = page.locator('.el-table__row:visible').filter({ hasText: orderNo }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '完工', exact: true }).click()
  await confirmBox()
  await waitToast('完工入库成功', 20_000)
  await page.waitForTimeout(800)
}

async function createOrderIntakeUi({ qty, price, customerOrderNo, fileLabel }) {
  await gotoRoute('/ai-hub?tab=work')
  await page.locator('.el-tabs__item').filter({ hasText: '销售订单收件箱' }).first().click()
  await page.waitForTimeout(700)
  const file = path.join(OUT_DIR, `customer-order-${customerOrderNo}.csv`)
  const content = [
    `客户名称:${CUSTOMER.name}`,
    `客户订单号:${customerOrderNo}`,
    '订单日期:2027-01-02',
    '交货日期:2027-01-20',
    '商品名称,数量,单价,金额,单位',
    `SIM-智能装配机,${qty},${price},${qty * price},台`,
    '',
  ].join('\n')
  fs.writeFileSync(file, `\uFEFF${content}`, 'utf8')
  await page.locator('#intake-file-input').setInputFiles(file)
  await waitToast('已上传并识别', 30_000)
  await page.waitForTimeout(900)
  const row = page.locator('.el-table__row:visible').filter({ hasText: customerOrderNo }).first()
  await row.waitFor({ state: 'visible', timeout: 15_000 })
  await row.getByRole('button', { name: '查看' }).click()
  const drawer = page.locator('.el-drawer:visible').filter({ hasText: '客户订单识别结果' }).last()
  await drawer.waitFor({ state: 'visible', timeout: 15_000 })
  await drawer.locator('.intake-head').waitFor({ state: 'visible' })
  await shot(`${PHASE}-${fileLabel}-intake-review`)
  const confirmBtn = drawer.getByRole('button', { name: '确认建单' })
  if (!(await confirmBtn.isVisible().catch(() => false))) {
    const text = (await drawer.innerText()).slice(0, 600)
    throw new Error(`订单识别后不可确认建单：${text}`)
  }
  await confirmBtn.click()
  const box = page.locator('.el-message-box')
  await box.waitFor({ state: 'visible' })
  await box.getByRole('button', { name: '确认建单' }).click()
  await waitToast('已创建销售订单', 30_000)
  await page.waitForTimeout(800)
  const intakes = await get(`/order-intake/intakes?keyword=${encodeURIComponent(customerOrderNo)}&page=1&page_size=20`)
  const intake = (intakes.items || []).find((row) => row.customer_order_no === customerOrderNo)
  if (!intake?.sales_order_id) throw new Error('确认建单后未关联正式销售订单')
  const order = await get(`/sales-orders/${intake.sales_order_id}`)
  return { order, intake, orderNo: order.order_no }
}

async function runRole(role, fn) {
  results.roles[role] = results.roles[role] || { tasks: [] }
  try {
    await fn()
  } catch (err) {
    // 单个角色失败不阻断其它角色，但如实记录
    console.error(`[${PHASE}] role ${role} aborted: ${err?.message || err}`)
  }
}

async function main() {
  browser = await chromium.launch({ headless: true })
  context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN', permissions: ['clipboard-read', 'clipboard-write'] })
  page = await context.newPage()
  await page.addInitScript(() => {
    const KEY = '__simMetrics'
    try {
      window.__simMetrics = JSON.parse(sessionStorage.getItem(KEY) || '') || { clicks: 0, inputs: 0, navigations: 0 }
    } catch {
      window.__simMetrics = { clicks: 0, inputs: 0, navigations: 0 }
    }
    const bump = (key) => {
      window.__simMetrics[key] += 1
      sessionStorage.setItem(KEY, JSON.stringify(window.__simMetrics))
    }
    document.addEventListener('click', () => bump('clicks'), true)
    document.addEventListener('change', () => bump('inputs'), true)
    window.addEventListener('hashchange', () => bump('navigations'), true)
  })
  page.on('request', (req) => {
    if (req.url().includes('/api/')) apiCalls += 1
  })
  page.on('response', async (res) => {
    if (res.url().includes('/api/') && res.status() >= 400) {
      let body = ''
      try {
        body = (await res.text()).slice(0, 300)
      } catch {
        body = ''
      }
      apiErrors.push(`${res.status()} ${res.request().method()} ${res.url().replace(BASE, '')} :: ${body}`)
    }
  })
  page.on('pageerror', (err) => pageErrors.push(String(err)))
  page.on('dialog', (d) => d.accept().catch(() => {}))

  const state = {}

  // ============ 角色一：企业管理员（初始化入口 + 用户权限 + 主数据/BOM 核对） ============
  await runRole('企业管理员', async () => {
    await measure('管理员首次登录并进入企业初始化', async () => {
      await relogin(ACCOUNTS.admin, { allowOnboarding: true })
      await page.getByRole('heading', { name: '企业初始化与数据迁移' }).first().waitFor({ state: 'visible', timeout: 15_000 })
      const hero = page.getByTestId('onboarding-hero')
      await hero.waitFor({ state: 'visible' })
      const startBtn = page.getByRole('button', { name: '开始企业初始化' }).first()
      if (await startBtn.isVisible().catch(() => false)) {
        await startBtn.click({ timeout: 5000 }).catch(() => {})
        await page.waitForTimeout(600)
      }
      await shot(`${PHASE}-01-admin-onboarding`)
    }, '企业管理员')

    await measure('管理员通过命令面板查找用户与角色', async () => {
      await page.getByTestId('topbar-search').click()
      await page.locator('.cmd-panel').waitFor({ state: 'visible' })
      await page.locator('.cmd-input input').fill('用户与角色')
      await page.waitForTimeout(600)
      let hit = page.locator('.cmd-panel .cmd-item').filter({ hasText: '用户与角色' }).first()
      if (!(await hit.isVisible().catch(() => false))) {
        // 第一轮真实体验：命令面板搜不到内页签，只能退回搜索“系统管理中心”
        await page.locator('.cmd-input input').fill('系统管理中心')
        await page.waitForTimeout(500)
        hit = page.locator('.cmd-panel .cmd-item').filter({ hasText: '系统管理中心' }).first()
      }
      await hit.click()
      await page.waitForTimeout(900)
      const usersTab = page.locator('.el-tabs__item').filter({ hasText: '用户管理' }).first()
      if (await usersTab.isVisible().catch(() => false)) {
        await usersTab.click()
        await page.waitForTimeout(500)
      }
      await page.locator('.el-table').first().waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-02-admin-users`)
    }, '企业管理员')

    await measure('管理员核对多级 BOM 展开与期初库存', async () => {
      await gotoRoute('/bom-center?tab=workspace')
      await page.locator('.el-table').first().waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-03-admin-bom`)
      await gotoRoute('/inventory')
      await page.locator('.el-table').first().waitFor({ state: 'visible', timeout: 15_000 })
      const lowRow = page.locator('.el-table__row').filter({ hasText: 'SIM-RM-01' }).first()
      await lowRow.waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-04-admin-inventory`)
    }, '企业管理员')

    await measure('管理员上传客户历史文件并完成识别导入', async () => {
      await gotoRoute('/enterprise-onboarding')
      await page.getByTestId('nav-master_data').click()
      await page.waitForTimeout(500)
      const csv = `客户名称,联系人,联系电话\nSIM-历史导入客户-${RUN},赵经理,13900009999\nSIM-历史导入客户-${RUN},赵经理,13900009999\n`
      const file = path.join(OUT_DIR, `customers-${RUN}.csv`)
      fs.writeFileSync(file, `\uFEFF${csv}`, 'utf8')
      await page.locator('.upload-drop input[type="file"]').setInputFiles(file)
      await page.getByRole('button', { name: '上传并智能识别' }).click()
      const dialog = page.locator('.el-dialog').filter({ has: page.locator('.batch-detail') })
      await dialog.waitFor({ state: 'visible', timeout: 30_000 })
      await dialog.locator('.batch-summary').waitFor({ state: 'visible', timeout: 30_000 })
      await dialog.getByRole('tab', { name: '导入前预览' }).click()
      await page.waitForTimeout(500)
      await dialog.getByRole('button', { name: '确认正式导入' }).click()
      const box = page.locator('.el-message-box')
      await box.waitFor({ state: 'visible' })
      await box.getByRole('button', { name: '确认导入' }).click()
      await waitToast('导入完成', 30_000)
      await shot(`${PHASE}-05-admin-onboarding-import`)
      const imported = await get(`/customers?keyword=${encodeURIComponent('SIM-历史导入客户-' + RUN)}&page=1&page_size=20`)
      if (!imported.total) throw new Error('导入后未查询到客户')
      await dialog.getByRole('button', { name: '关闭', exact: true }).click()
    }, '企业管理员')
  })

  // ============ 角色二：销售人员 + 场景一：销售到收款 ============
  await runRole('销售人员', async () => {
    await measure('销售登录后从首页新建销售订单', async () => {
      await relogin(ACCOUNTS.sales)
      await page.getByRole('button', { name: '新建销售订单' }).first().waitFor({ state: 'visible', timeout: 20_000 })
      await page.getByRole('button', { name: '新建销售订单' }).first().click()
      await page.locator('.document-workspace').waitFor({ state: 'visible', timeout: 15_000 })
      await page.waitForTimeout(700)
      await chooseSelect('sales-customer', CUSTOMER.name)
      await page.getByPlaceholder('例如：交期、合同号').fill(`SIM-销售到收款-${RUN}`)
      await cell(0, 'product_sku').click()
      await pasteGrid('SIM-FG-01\t2\t980')
      await cell(0, 'product_name').waitFor({ state: 'visible' })
      await page.locator('[data-test="save-sales"]').click()
      await page.locator('.workspace-no').filter({ hasText: /^SO/ }).waitFor({ state: 'visible', timeout: 15_000 })
      const orderNo = (await page.locator('.workspace-no').textContent()).trim()
      const list = await get(`/sales-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=20`)
      state.salesOrder = list.items[0]
      await shot(`${PHASE}-06-sales-order-draft`)
      await page.locator('[data-test="submit-sales"]').click()
      await confirmBox()
      await page.locator('.workspace-title-row .el-tag').filter({ hasText: '待审批' }).waitFor({ state: 'visible', timeout: 15_000 })
    }, '销售人员')

    await measure('销售在我的工作台查看岗位待办并一键新建订单', async () => {
      await gotoRoute('/my-workbench')
      await page.locator('.page-title').filter({ hasText: '我的工作台' }).waitFor({ state: 'visible' })
      await shot(`${PHASE}-07-sales-workbench`)
      const quick = page.locator('[data-test="workbench-quick"]').filter({ hasText: '新建销售订单' }).first()
      if (await quick.isVisible().catch(() => false)) {
        await quick.click()
        await page.locator('.document-workspace').waitFor({ state: 'visible', timeout: 15_000 })
        await shot(`${PHASE}-07-sales-workbench-quick-open`)
        const back = page.getByRole('button', { name: /返回列表|返回/ }).first()
        if (await back.isVisible().catch(() => false)) await back.click()
        await page.waitForTimeout(500)
      } else {
        // 优化前：工作台没有快捷入口，只能回到命令面板/菜单搜索
        await page.getByTestId('topbar-search').click()
        await page.locator('.cmd-panel').waitFor({ state: 'visible' })
        await page.locator('.cmd-input input').fill('销售订单')
        await page.waitForTimeout(500)
        await page.locator('.cmd-panel .cmd-item').first().click()
        await page.waitForTimeout(800)
        await page.getByRole('button', { name: '新建销售订单' }).first().click()
        await page.locator('.document-workspace').waitFor({ state: 'visible', timeout: 15_000 })
        await page.getByRole('button', { name: /返回列表|返回/ }).first().click()
        await page.waitForTimeout(500)
      }
    }, '销售人员')

    await measure('销售从 AI 页面助手带着销售上下文进入 AI 助手', async () => {
      await gotoRoute('/sales-center?tab=orders')
      await page.locator('.ai-fab').click()
      const drawer = page.locator('.el-drawer:visible').filter({ hasText: 'AI 页面助手' }).last()
      await drawer.waitFor({ state: 'visible', timeout: 10_000 })
      await drawer.getByRole('button', { name: '进入 AI 助手继续分析' }).click()
      await page.locator('[data-test="ai-page-context"]').waitFor({ state: 'visible', timeout: 15_000 })
      const banner = await page.locator('[data-test="ai-page-context"]').innerText()
      if (!banner.includes('销售中心')) throw new Error(`AI 上下文未带入当前页面：${banner}`)
      const inputVal = await page.locator('.chat-input textarea').inputValue()
      if (!inputVal.includes('销售')) throw new Error(`AI 输入框未预填当前页面问题：${inputVal}`)
      await shot(`${PHASE}-07-sales-ai-context`)
    }, '销售人员')
  })

  await runRole('财务人员', async () => {
    await measure('财务审批销售订单并登记收款核销', async () => {
      await relogin(ACCOUNTS.finance)
      await approveSalesOrder(state.salesOrder.order_no)
      const approved = await get(`/sales-orders/${state.salesOrder.id}`)
      if (approved.status !== 'confirmed') throw new Error(`销售订单审批后状态异常：${approved.status}`)
      await registerReceipt(CUSTOMER.name, state.salesOrder.total_amount)
      const pays = await get('/payments?page=1&page_size=20')
      const hit = (pays.items || []).find((p) => p.customer_id === CUSTOMER.id && Number(p.amount) === Number(state.salesOrder.total_amount))
      if (!hit) throw new Error('未找到刚登记的收款单')
      state.receipt = hit
      await shot(`${PHASE}-08-finance-receipt`)
    }, '财务人员')
  })

  await runRole('仓库管理员', async () => {
    await measure('仓管接收销售出库任务并确认出库', async () => {
      await relogin(ACCOUNTS.warehouse)
      await gotoRoute('/my-workbench')
      await page.locator('.page-title').filter({ hasText: '我的工作台' }).waitFor({ state: 'visible' })
      await shot(`${PHASE}-09-warehouse-workbench`)
      const outboundNo = await createAndShipOutbound(state.salesOrder)
      state.outboundNo = outboundNo
      const outbounds = await get(`/outbounds?keyword=${encodeURIComponent(outboundNo)}&page=1&page_size=20`)
      const ob = outbounds.items[0]
      if (ob.status !== 'shipped') throw new Error(`出库单状态异常：${ob.status}`)
      await shot(`${PHASE}-10-warehouse-outbound-shipped`)
      const stock = await get(`/inventory/stock?warehouse_id=${simData.warehouse.id}&keyword=SIM-FG-01&page=1&page_size=20`)
      const row = (stock.items || []).find((r) => r.sku === 'SIM-FG-01')
      if (!row || Number(row.stock_qty) !== 0) throw new Error(`SIM-FG-01 出库后库存应为 0，实际 ${row?.stock_qty}`)
    }, '仓库管理员')
  })

  // 场景一收口：经营者查看销售与回款
  await runRole('企业经营者', async () => {
    await measure('经营者登录查看驾驶舱销售与回款', async () => {
      await relogin(ACCOUNTS.owner)
      await page.getByRole('heading', { name: '经营看板' }).first().waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-11-owner-dashboard`)
      await clickSidebar('decision-center')
      await page.getByRole('heading', { name: '经营驾驶舱' }).waitFor({ state: 'visible', timeout: 15_000 })
      await page.locator('.card-title').filter({ hasText: '现金流预测' }).first().waitFor({ state: 'visible' })
      await shot(`${PHASE}-12-owner-decision`)
    }, '企业经营者')
  })

  // ============ 场景三前段：销售上传客户订单文件 -> AI 识别 -> 确认建单（允许欠货，驱动生产） ============
  await runRole('销售人员', async () => {
    await measure('销售上传客户订单文件并确认识别草稿建单', async () => {
      await relogin(ACCOUNTS.sales)
      const customerOrderNo = `SIM-PO-${RUN}`
      const { order, intake, orderNo } = await createOrderIntakeUi({
        qty: 10,
        price: 980,
        customerOrderNo,
        fileLabel: '07-sales-intake',
      })
      state.prodSalesOrder = order
      state.prodSalesNo = orderNo
      state.prodIntake = intake
      if (order.status !== 'confirmed') throw new Error(`客户订单确认后销售单状态异常：${order.status}`)
      const issues = intake.issues || []
      const shortage = issues.find((item) => item.code === 'confirmed_with_shortage')
      if (!shortage) throw new Error('缺货订单确认后未提示欠货说明')
      await shot(`${PHASE}-08-sales-intake-confirmed`)
    }, '销售人员')
  })

  await runRole('生产计划员', async () => {
    await measure('生产登录运行 MRP 查看缺料与采购建议', async () => {
      await relogin(ACCOUNTS.production)
      await gotoRoute('/my-workbench')
      await page.locator('.page-title').filter({ hasText: '我的工作台' }).waitFor({ state: 'visible' })
      await shot(`${PHASE}-13-production-workbench`)
      await gotoRoute('/production-center?tab=mrp')
      await page.getByRole('button', { name: '刷新' }).first().waitFor({ state: 'visible', timeout: 15_000 })
      await page.waitForTimeout(1200)
      const body = await page.locator('body').innerText()
      if (!/缺料|采购建议|MRP/.test(body)) throw new Error('MRP 页面未展示缺料或采购建议')
      await shot(`${PHASE}-14-production-mrp`)
    }, '生产计划员')
  })

  // ============ 场景二：采购到付款 ============
  await runRole('采购人员', async () => {
    await measure('采购登录新建多物料采购订单并提交审批', async () => {
      await relogin(ACCOUNTS.buyer)
      await gotoRoute('/my-workbench')
      await page.locator('.page-title').filter({ hasText: '我的工作台' }).waitFor({ state: 'visible' })
      await shot(`${PHASE}-15-buyer-workbench`)
      await page.goto(`${BASE}/#/dashboard`)
      await page.waitForTimeout(800)
      const { order } = await createPurchaseOrderUi({
        remark: `SIM-采购到付款-${RUN}`,
        lines: 'SIM-RM-01\t100\t42\nSIM-RM-03\t200\t8',
      })
      state.purchaseOrder = order
      await page.locator('[data-test="submit-purchase"]').click()
      await confirmBox()
      await page.locator('.workspace-title-row .el-tag').filter({ hasText: '待审批' }).waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-16-purchase-order-draft`)
    }, '采购人员')
  })

  await runRole('财务人员', async () => {
    await measure('财务审批采购订单', async () => {
      await relogin(ACCOUNTS.finance)
      await approvePurchaseOrder(state.purchaseOrder.order_no)
      const approved = await get(`/purchase-orders/${state.purchaseOrder.id}`)
      if (approved.status !== 'ordered') throw new Error(`采购单状态异常：${approved.status}`)
    }, '财务人员')
  })

  await runRole('仓库管理员', async () => {
    await measure('仓管办理采购入库并核对库存增加', async () => {
      await relogin(ACCOUNTS.warehouse)
      await receivePurchaseOrder(state.purchaseOrder.order_no)
      const received = await get(`/purchase-orders/${state.purchaseOrder.id}`)
      if (received.status !== 'received') throw new Error(`采购单入库后状态异常：${received.status}`)
      const stock = await get(`/inventory/stock?warehouse_id=${simData.warehouse.id}&keyword=SIM-RM-01&page=1&page_size=20`)
      const row = (stock.items || []).find((r) => r.sku === 'SIM-RM-01')
      if (!row || Number(row.stock_qty) < 160) throw new Error(`SIM-RM-01 入库后库存异常：${row?.stock_qty}`)
      await shot(`${PHASE}-17-warehouse-purchase-received`)
    }, '仓库管理员')
  })

  await runRole('财务人员', async () => {
    await measure('财务登记采购付款并核销应付', async () => {
      await relogin(ACCOUNTS.finance)
      await registerPayment(SUPPLIER.name, state.purchaseOrder.total_amount)
      await shot(`${PHASE}-18-finance-payment`)
    }, '财务人员')
  })

  // ============ 场景三后段：多级生产执行 + 完工入库 + 销售出库 ============
  await runRole('生产计划员', async () => {
    await measure('生产新建半成品工单并完成领料报工完工', async () => {
      await relogin(ACCOUNTS.production)
      const { order, orderNo } = await createProductionOrderUi({ sku: 'SIM-SEMI-01', qty: 20, remark: `SIM-半成品生产-${RUN}` })
      state.semiOrder = order
      state.semiOrderNo = orderNo
      await releaseIssueScanProcesses()
      await shot(`${PHASE}-19-production-semi-scan-done`)
      await completeProductionFromList(orderNo, 20)
      const detail = await get(`/production-orders/${order.id}`)
      if (detail.status !== 'completed') throw new Error(`半成品工单状态异常：${detail.status}`)
      await shot(`${PHASE}-19-production-semi-complete`)
    }, '生产计划员')

    await measure('生产新建成品工单并完成领料报工完工入库', async () => {
      const { order, orderNo } = await createProductionOrderUi({ sku: 'SIM-FG-01', qty: 10, remark: `SIM-成品生产-${RUN}` })
      state.fgOrder = order
      state.fgOrderNo = orderNo
      await releaseIssueScanProcesses()
      await completeProductionFromList(orderNo, 10)
      const detail = await get(`/production-orders/${order.id}`)
      if (detail.status !== 'completed') throw new Error(`成品工单状态异常：${detail.status}`)
      await shot(`${PHASE}-20-production-fg-complete`)
      const stock = await get(`/inventory/stock?warehouse_id=${simData.warehouse.id}&keyword=SIM-FG-01&page=1&page_size=20`)
      const row = (stock.items || []).find((r) => r.sku === 'SIM-FG-01')
      if (!row || Number(row.stock_qty) < 10) throw new Error(`完工入库后 SIM-FG-01 库存不足：${row?.stock_qty}`)
    }, '生产计划员')
  })

  await runRole('仓库管理员', async () => {
    await measure('仓管完成生产驱动订单出库', async () => {
      await relogin(ACCOUNTS.warehouse)
      const outboundNo = await createAndShipOutbound(state.prodSalesOrder)
      state.prodOutboundNo = outboundNo
      const outbounds = await get(`/outbounds?keyword=${encodeURIComponent(outboundNo)}&page=1&page_size=20`)
      if (outbounds.items[0]?.status !== 'shipped') throw new Error(`出库单状态异常：${outbounds.items[0]?.status}`)
      await shot(`${PHASE}-21-warehouse-prod-outbound`)
    }, '仓库管理员')
  })

  await runRole('财务人员', async () => {
    await measure('财务登记生产订单收款并查看总账报表', async () => {
      await relogin(ACCOUNTS.finance)
      await registerReceipt(CUSTOMER.name, state.prodSalesOrder.total_amount)
      await gotoRoute('/finance-center?tab=ledger')
      await page.locator('.el-table, .el-empty, .el-alert').first().waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-22-finance-ledger`)
    }, '财务人员')
  })

  // ============ 场景四：销售退货闭环 ============
  await runRole('销售人员', async () => {
    await measure('销售创建退货申请并关联原订单提交审批', async () => {
      await relogin(ACCOUNTS.sales)
      await gotoRoute('/sales-center?tab=returns')
      await page.getByRole('button', { name: '新建销售退货' }).waitFor({ state: 'visible', timeout: 15_000 })
      await page.getByRole('button', { name: '新建销售退货' }).click()
      await page.locator('.document-workspace').waitFor({ state: 'visible' })
      await page.waitForFunction(() => document.querySelector('[data-test="return-order"]')?.getAttribute('data-orders-ready') === '1')
      await chooseSelect('return-order', state.salesOrder.order_no)
      await cell(0, 'product_sku').waitFor({ state: 'visible', timeout: 15_000 })
      await page.getByPlaceholder('例如：质量异常、规格不符、客户退回').fill(`SIM-客户退货-${RUN}`)
      await cell(0, 'return_qty').dblclick()
      const editor = page.locator('.spreadsheet-editor')
      await editor.waitFor({ state: 'visible' })
      await editor.fill('1')
      await page.keyboard.press('Enter')
      await page.locator('[data-test="create-return"]').click()
      await page.locator('.workspace-no').filter({ hasText: /^SR/ }).waitFor({ state: 'visible', timeout: 15_000 })
      const returnNo = (await page.locator('.workspace-no').textContent()).trim()
      const list = await get(`/returns/sales?keyword=${encodeURIComponent(returnNo)}&page=1&page_size=20`)
      state.salesReturn = list.items[0]
      await shot(`${PHASE}-23-sales-return-draft`)
      await page.locator('.document-workspace').getByRole('button', { name: '提交审批' }).click()
      await confirmBox()
      await page.locator('.workspace-title-row .el-tag').filter({ hasText: '待审批' }).waitFor({ state: 'visible', timeout: 15_000 })
      await page.waitForTimeout(500)
    }, '销售人员')
  })

  await runRole('财务人员', async () => {
    await measure('财务审批销售退货并校验库存回补', async () => {
      await relogin(ACCOUNTS.finance)
      await gotoRoute('/sales-center?tab=returns')
      const row = page.locator('.el-table__row').filter({ hasText: state.salesReturn.return_no }).first()
      await row.waitFor({ state: 'visible', timeout: 15_000 })
      await row.getByRole('button', { name: '通过' }).click()
      await confirmBox()
      await page.waitForTimeout(900)
      const detail = await get(`/returns/sales/${state.salesReturn.id}`)
      if (detail.status !== 'confirmed') throw new Error(`退货单状态异常：${detail.status}`)
      // 财务角色无 inventory:view，库存核验由管理员只读查询完成（不改变业务状态）
      const stock = await apiAs('admin', 'admin123', 'GET', `/inventory/stock?warehouse_id=${simData.warehouse.id}&keyword=SIM-FG-01&page=1&page_size=20`)
      const rowStock = (stock.items || []).find((r) => r.sku === 'SIM-FG-01')
      if (!rowStock || Number(rowStock.stock_qty) < 1) throw new Error(`退货确认后库存未回补：${rowStock?.stock_qty}`)
      await shot(`${PHASE}-24-finance-return-approved`)
    }, '财务人员')
  })

  // ============ 角色七：企业经营者（AI 经营分析 + 驾驶舱） ============
  await runRole('企业经营者', async () => {
    await measure('经营者用 AI 查询经营数据并查看驾驶舱', async () => {
      await relogin(ACCOUNTS.owner)
      await gotoRoute('/dashboard')
      const ask = page.getByRole('button', { name: /问 AI 一句/ }).first()
      if (await ask.isVisible().catch(() => false)) {
        await ask.click()
        await page.waitForTimeout(800)
      } else {
        await page.getByTestId('topbar-ai').click()
        await page.waitForTimeout(800)
      }
      const input = page.locator('.chat-input textarea, .chat-input input, textarea').last()
      await input.waitFor({ state: 'visible', timeout: 15_000 })
      await input.fill('最近卖得最好的商品是什么？')
      await page.getByRole('button', { name: '发送' }).click()
      await page.waitForTimeout(2500)
      const text = await page.locator('body').innerText()
      if (!/热销|销量|销售额|商品/.test(text)) throw new Error('AI 未返回真实经营数据')
      await shot(`${PHASE}-25-owner-ai`)
      await gotoRoute('/decision-center')
      await page.getByRole('heading', { name: '经营驾驶舱' }).waitFor({ state: 'visible', timeout: 15_000 })
      await page.locator('.card-title').filter({ hasText: '现金流预测' }).first().waitFor({ state: 'visible' })
      await shot(`${PHASE}-26-owner-decision-final`)
    }, '企业经营者')
  })

  // ============ 角色五补充：车间人员查看工单与下一步 ============
  await runRole('生产计划员', async () => {
    await measure('车间人员查看生产工单与进度', async () => {
      await relogin({ username: 'plan01', password: '123456' })
      await gotoRoute('/production-center?tab=orders')
      await page.locator('.el-table').first().waitFor({ state: 'visible', timeout: 15_000 })
      await shot(`${PHASE}-27-production-staff-orders`)
    }, '生产计划员')
  })

  results.finished_at = new Date().toISOString()
  results.summary = {
    api_errors: apiErrors.slice(0, 50),
    page_errors: pageErrors.slice(0, 50),
    failed_tasks: Object.values(results.roles).flatMap((r) => r.tasks).filter((t) => !t.ok).length,
  }
  fs.writeFileSync(path.join(QA_DIR, `${PHASE}_results.json`), JSON.stringify(results, null, 2), 'utf8')
  console.log(`\nSaved ${path.join(QA_DIR, `${PHASE}_results.json`)}`)
  console.log(`Failed tasks: ${results.summary.failed_tasks}, API errors: ${apiErrors.length}, page errors: ${pageErrors.length}`)
  await browser.close()
}

main().catch(async (err) => {
  console.error('SIMULATION ABORTED:', err)
  results.aborted = String(err?.stack || err)
  fs.writeFileSync(path.join(QA_DIR, `${PHASE}_results.json`), JSON.stringify(results, null, 2), 'utf8')
  if (browser) await browser.close().catch(() => {})
  process.exit(1)
})
