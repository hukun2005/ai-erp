import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const RUN = `${Date.now().toString(36).slice(-6)}`
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/BOM_EXCEL_CUSTOM_FIELDS')
const NOTE_CODE = `e2e_note_${RUN}`
const SCORE_CODE = `e2e_score_${RUN}`
const VIEW_NAME = `E2E列视图${RUN}`

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function apiRequest(page, method, path, body) {
  return page.evaluate(async ({ method, path, body }) => {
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
  }, { method, path, body })
}
const apiGet = (page, path) => apiRequest(page, 'GET', path)

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function chooseSelect(page, testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await expect(select).toBeVisible()
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

async function pasteText(page, text) {
  await page.evaluate((value) => {
    const data = new DataTransfer()
    data.setData('text/plain', value)
    const root = document.querySelector('.spreadsheet-root')
    root.focus()
    root.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  }, text)
}

function inputByTest(scope, testId) {
  return scope.locator(
    `input[data-test="${testId}"], textarea[data-test="${testId}"], [data-test="${testId}"] input, [data-test="${testId}"] textarea`,
  ).first()
}

async function setCellValue(page, cellLocator, value) {
  const editor = page.locator('.spreadsheet-editor').first()
  await cellLocator.scrollIntoViewIfNeeded()
  await cellLocator.click()
  await expect(cellLocator).toHaveClass(/is-active/)
  if (!(await editor.count())) {
    await cellLocator.dblclick().catch(() => {})
    await editor.waitFor({ state: 'visible', timeout: 1200 }).catch(() => {})
  }
  if (!(await editor.count())) {
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('Enter')
    await editor.waitFor({ state: 'visible', timeout: 1500 }).catch(() => {})
  }
  if (!(await editor.count())) {
    await page.locator('.spreadsheet-root').focus()
    await page.keyboard.press('F2')
    await editor.waitFor({ state: 'visible', timeout: 1500 }).catch(() => {})
  }
  await expect(editor).toBeVisible()
  await editor.fill(value)
  await page.keyboard.press('Enter')
  await expect(editor).toHaveCount(0)
}

async function createProduct(page, payload) {
  return apiRequest(page, 'POST', '/products/quick', payload)
}

async function disableStaleE2eFields(page) {
  const existing = await apiGet(page, '/bom-custom/fields?include_disabled=1')
  for (const field of existing.items || []) {
    if (field.status === 'active' && String(field.code).startsWith('e2e_')) {
      await apiRequest(page, 'PUT', `/bom-custom/fields/${field.id}`, { status: 'disabled' })
    }
  }
}

async function openBomByNo(page, bomNo) {
  await page.goto('/#/bom-center?tab=list')
  const classicButton = page.getByRole('button', { name: '使用经典视图' })
  await expect(classicButton).toBeVisible({ timeout: 30_000 })
  await classicButton.click()
  const search = page.getByPlaceholder('搜索 BOM 编号 / 成品').first()
  await expect(search).toBeVisible({ timeout: 15_000 })
  await search.fill(bomNo)
  await search.press('Enter')
  const row = page.locator('.el-table__row').filter({ hasText: bomNo }).first()
  await expect(row).toBeVisible({ timeout: 15_000 })
  await row.getByRole('button', { name: '编辑' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('[data-test="bom-product"]')).toHaveAttribute('data-products-ready', '1')
}

async function createCustomFieldViaUi(page, { code, label, typeLabel }) {
  await page.locator('[data-test="custom-field-new"]').click()
  const form = page.locator('[data-test="custom-field-form"]')
  await expect(form).toBeVisible()
  await inputByTest(form, 'field-code').fill(code)
  await inputByTest(form, 'field-label').fill(label)
  if (typeLabel) await chooseSelect(page, 'field-type', typeLabel)
  const required = form.locator('.el-checkbox').filter({ hasText: '必填' }).first()
  await required.click()
  await expect(required).toHaveClass(/is-checked/)
  await page.locator('[data-test="field-save"]:visible').click()
  await expect(form).toBeHidden({ timeout: 15_000 })
  await expect(page.locator('.el-message--success').last()).toContainText('自定义字段已创建')
}

test('管理员 BOM 列设置/视图刷新恢复 + 企业自定义字段必填/类型/保存/刷新', async ({ page, context }) => {
  test.setTimeout(150_000)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  mkdirSync(QA_DIR, { recursive: true })
  await login(page, ADMIN)
  await disableStaleE2eFields(page)
  const parent = await createProduct(page, {
    name: `E2E 自定义字段成品 ${RUN}`, spec: '测试规格', unit: '件', product_type: 'finished_good', cost_price: 50, sale_price: 100,
  })
  const raw = await createProduct(page, {
    name: `E2E 自定义字段原料 ${RUN}`, spec: '原料规格', unit: '个', product_type: 'raw_material', cost_price: 10, sale_price: 20,
  })

  await page.goto('/#/bom-center?tab=list')
  await expect(page.getByRole('button', { name: '新建 BOM' })).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: '新建 BOM' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('[data-test="bom-product"]')).toHaveAttribute('data-products-ready', '1')
  await chooseSelect(page, 'bom-product', parent.sku)

  // 管理员在自定义字段管理中创建：必填文本字段 + 必填整数字段
  await page.locator('[data-test="bom-custom-fields"]').click()
  const fieldsDialog = page.locator('[data-test="custom-fields-dialog"]')
  await expect(fieldsDialog).toBeVisible()
  await createCustomFieldViaUi(page, { code: NOTE_CODE, label: 'E2E质量备注' })
  await createCustomFieldViaUi(page, { code: SCORE_CODE, label: 'E2E评分', typeLabel: '整数' })
  await page.screenshot({ path: resolve(QA_DIR, 'bom-custom-fields-dialog.png') })
  await page.locator('.el-dialog__headerbtn:visible').last().click()
  await expect(fieldsDialog).toBeHidden()

  // 粘贴真实原料行，自定义列随字段创建自动出现
  await cell(page, 0, 'product_sku').click()
  await pasteText(page, `${raw.sku}\t2\t0\t装配\t首版备注`)
  await expect(cell(page, 0, 'product_name')).toContainText(raw.name)
  await expect(page.locator(`.spreadsheet-cell[data-col="cf_${NOTE_CODE}"]`)).toHaveCount(1)

  // 必填校验：未填自定义字段直接保存应被拦截且不创建 BOM
  await page.locator('[data-test="save-bom"]').click()
  await expect(page.locator('.el-message--error').last()).toContainText('为必填项')
  await expect(page.locator('.workspace-no')).toHaveText('未保存')

  // 类型校验：整数字段输入非法文本提示错误
  const noteCell = page.locator(`.spreadsheet-cell[data-row="0"][data-col="cf_${NOTE_CODE}"]`)
  await setCellValue(page, noteCell, '外观检查')
  await expect(noteCell).toHaveText('外观检查')
  const scoreCell = page.locator(`.spreadsheet-cell[data-row="0"][data-col="cf_${SCORE_CODE}"]`)
  await setCellValue(page, scoreCell, 'abc')
  await page.locator('[data-test="save-bom"]').click()
  await expect(page.locator('.el-message--error').last()).toContainText('必须为整数')
  await setCellValue(page, scoreCell, '88')
  await expect(scoreCell).toHaveText('88')

  // 列设置：搜索、隐藏、上移、固定、拖拽列宽
  await page.locator('[data-test="bom-column-settings"]').click()
  const panel = page.locator('[data-test="column-settings-panel"]')
  await expect(panel).toBeVisible()
  await inputByTest(panel, 'column-search').fill('remark')
  await expect(panel.locator('[data-column-key="remark"]')).toBeVisible()
  await expect(panel.locator('[data-column-key="product_name"]')).toHaveCount(0)
  await inputByTest(panel, 'column-search').fill('')
  await expect(panel.locator('[data-column-key="product_name"]')).toBeVisible()
  // 关键字段不能隐藏（复选框禁用）
  await expect(panel.locator('[data-test="column-visible-quantity"]')).toHaveClass(/is-disabled/)
  await panel.locator('[data-test="column-visible-remark"]').click()
  await expect(panel.locator('[data-column-key="remark"]')).toHaveClass(/is-hidden-column/)
  await panel.locator('[data-test="column-up-process_name"]').click()
  await panel.locator('[data-test="column-fixed-product_name"]').click()
  await expect(panel.locator('[data-column-key="product_name"]')).toHaveClass(/is-fixed-column/)
  await page.screenshot({ path: resolve(QA_DIR, 'bom-column-settings.png') })
  await page.locator('.el-drawer__close-btn:visible').click()
  await expect(panel).toBeHidden()

  expect(await page.locator('.spreadsheet-table thead th[data-col="remark"]').count()).toBe(0)
  const headersBefore = await page.locator('.spreadsheet-table thead th').allTextContents()
  expect(headersBefore.findIndex((text) => text.includes('工序'))).toBeLessThan(headersBefore.findIndex((text) => text.includes('损耗率')))
  await expect(page.locator('.spreadsheet-table thead th').filter({ hasText: '物料名称' }).first()).toHaveClass(/is-left-fixed/)

  // 拖拽列宽：工序列（原 115px）向右拖 50px
  const processHeader = page.locator('.spreadsheet-table thead th').filter({ hasText: '工序' }).first()
  const beforeBox = await processHeader.boundingBox()
  const resizerBox = await processHeader.locator('.col-resizer').boundingBox()
  await page.mouse.move(resizerBox.x + resizerBox.width / 2, resizerBox.y + resizerBox.height / 2)
  await page.mouse.down()
  await page.mouse.move(resizerBox.x + resizerBox.width / 2 + 50, resizerBox.y + resizerBox.height / 2, { steps: 4 })
  await page.mouse.up()
  await expect.poll(async () => (await processHeader.boundingBox()).width).toBeGreaterThan(beforeBox.width + 25)

  // 保存个人视图并设为默认
  await page.locator('[data-test="bom-column-settings"]').click()
  await expect(panel).toBeVisible()
  await inputByTest(panel, 'view-name-input').fill(VIEW_NAME)
  await panel.locator('.el-checkbox').filter({ hasText: '设为默认视图' }).first().click()
  await panel.locator('[data-test="view-save"]').click()
  await expect(page.locator('.el-message--success').last()).toContainText(`视图「${VIEW_NAME}」已保存`)
  await expect(panel.locator('.view-row').filter({ hasText: VIEW_NAME })).toBeVisible()
  await page.locator('.el-drawer__close-btn:visible').click()
  await expect(panel).toBeHidden()

  // 保存 BOM（先保存 BOM 再写自定义值）
  await page.locator('[data-test="save-bom"]').click()
  await expect(page.locator('.el-message--success').last()).toContainText('已保存为草稿', { timeout: 20_000 })
  const bomNo = (await page.locator('.workspace-no').textContent()).trim()
  expect(bomNo).toMatch(/^BOM/)
  const bomList = await apiGet(page, `/boms?keyword=${encodeURIComponent(bomNo)}&page=1&page_size=20`)
  expect(bomList.total).toBe(1)
  const bomRow = bomList.items[0]
  const detail = await apiGet(page, `/boms/${bomRow.id}`)
  expect(detail.items[0].product_sku).toBe(raw.sku)
  expect(detail.items[0].quantity).toBe(2)
  const values = await apiGet(page, `/bom-custom/values/${bomRow.id}`)
  const itemId = detail.items[0].id
  expect(values.values[String(itemId)][NOTE_CODE]).toBe('外观检查')
  expect(values.values[String(itemId)][SCORE_CODE]).toBe(88)

  // 刷新后重新打开 BOM：列设置由后端个人默认视图恢复，自定义字段值加载
  await page.reload({ waitUntil: 'domcontentloaded' })
  await openBomByNo(page, bomNo)
  await expect(cell(page, 0, `cf_${NOTE_CODE}`)).toHaveText('外观检查')
  await expect(cell(page, 0, `cf_${SCORE_CODE}`)).toHaveText('88')
  await expect(cell(page, 0, 'remark')).toHaveCount(0)
  const headersAfter = await page.locator('.spreadsheet-table thead th').allTextContents()
  expect(headersAfter.findIndex((text) => text.includes('工序'))).toBeLessThan(headersAfter.findIndex((text) => text.includes('损耗率')))
  await expect(page.locator('.spreadsheet-table thead th').filter({ hasText: '物料名称' }).first()).toHaveClass(/is-left-fixed/)
  await expect.poll(async () => (await page.locator('.spreadsheet-table thead th').filter({ hasText: '工序' }).first().boundingBox()).width).toBeGreaterThan(140)
  await page.screenshot({ path: resolve(QA_DIR, 'bom-view-restored.png') })

  // 清理：删除个人视图并停用有值字段，避免影响后续回归
  const viewList = await apiGet(page, '/bom-custom/views')
  const ownView = viewList.items.find((view) => view.name === VIEW_NAME && view.scope === 'personal' && view.can_delete)
  if (ownView) await apiRequest(page, 'DELETE', `/bom-custom/views/${ownView.id}`)
  const allFields = await apiGet(page, '/bom-custom/fields?include_disabled=1')
  for (const code of [NOTE_CODE, SCORE_CODE]) {
    const field = allFields.items.find((entry) => entry.code === code)
    if (field && field.status === 'active') await apiRequest(page, 'PUT', `/bom-custom/fields/${field.id}`, { status: 'disabled' })
  }
})

test('非管理员业务角色 BOM 网格按权限过滤隐藏字段与角色视图（后端响应同步脱敏）', async ({ page, browser }) => {
  test.setTimeout(120_000)
  mkdirSync(QA_DIR, { recursive: true })
  await login(page, ADMIN)
  await disableStaleE2eFields(page)
  let hiddenFieldId = null
  let visibleFieldId = null
  let roleViewId = null
  let staffUserId = null
  const secretCode = `e2e_secret_${RUN}`
  const visibleCode = `e2e_vis_${RUN}`
  const roleViewName = `E2E销售视图${RUN}`
  const staffUsername = `e2e_prod_${RUN}`
  const staffAccount = { username: staffUsername, password: '123456' }
  try {
    const staffUser = await apiRequest(page, 'POST', '/users', {
      username: staffUsername,
      password: staffAccount.password,
      full_name: 'E2E 生产业务员',
      role: 'production_manager',
    })
    staffUserId = staffUser.id
    const parent = await createProduct(page, {
      name: `E2E 员工过滤成品 ${RUN}`, spec: '', unit: '件', product_type: 'finished_good', cost_price: 30, sale_price: 60,
    })
    const raw = await createProduct(page, {
      name: `E2E 员工过滤原料 ${RUN}`, spec: '', unit: '个', product_type: 'raw_material', cost_price: 5, sale_price: 8,
    })
    const bomResp = await apiRequest(page, 'POST', '/boms', {
      product_id: parent.id, name: `E2E员工过滤BOM ${RUN}`, items: [{ product_id: raw.id, quantity: 3 }],
    })
    const bomId = bomResp.id
    const bomNo = bomResp.bom_no
    const itemId = bomResp.items[0].id
    const visibleField = await apiRequest(page, 'POST', '/bom-custom/fields', {
      code: visibleCode, label: 'E2E普通可见字段', field_type: 'text', visible_to_staff: true,
    })
    visibleFieldId = visibleField.id
    const hiddenField = await apiRequest(page, 'POST', '/bom-custom/fields', {
      code: secretCode, label: 'E2E内部密保字段', field_type: 'text', visible_to_staff: false,
    })
    hiddenFieldId = hiddenField.id
    await apiRequest(page, 'PUT', `/bom-custom/values/${bomId}`, {
      items: [{ item_id: itemId, values: { [visibleCode]: '普通可见值', [secretCode]: '机密值不可见' } }],
    })
    const roleView = await apiRequest(page, 'POST', '/bom-custom/views', {
      name: roleViewName,
      scope: 'role',
      role_key: 'production_manager',
      is_default: true,
      state: {
        order: ['product_sku', 'quantity', `cf_${secretCode}`, `cf_${visibleCode}`, 'remark'],
        hidden: ['remark', `cf_${secretCode}`],
        widths: { [`cf_${secretCode}`]: 210, remark: 200 },
        fixed: ['product_sku', `cf_${secretCode}`],
      },
    })
    roleViewId = roleView.id
    expect(roleView.state.order).toContain(`cf_${secretCode}`)

    const staffContext = await browser.newContext()
    const staffPage = await staffContext.newPage()
    await login(staffPage, staffAccount)
    await openBomByNo(staffPage, bomNo)
    // 普通员工无权看到自定义字段管理入口/保存按钮
    await expect(staffPage.locator('[data-test="bom-custom-fields"]')).toHaveCount(0)
    // 隐藏字段列不存在，可见字段值正常显示
    await expect(staffPage.locator(`.spreadsheet-cell[data-col="cf_${secretCode}"]`)).toHaveCount(0)
    await expect(staffPage.locator(`.spreadsheet-cell[data-row="0"][data-col="cf_${visibleCode}"]`)).toHaveText('普通可见值')
    // 角色视图已按最终权限应用：隐藏备注，且不暴露隐藏字段列
    await expect(staffPage.locator('.spreadsheet-table thead th[data-col="remark"]')).toHaveCount(0)
    await expect(staffPage.locator('.spreadsheet-table thead th').filter({ hasText: 'E2E内部密保字段' })).toHaveCount(0)
    // 列设置里也搜不到/看不到隐藏字段
    await staffPage.locator('[data-test="bom-column-settings"]').click()
    const panel = staffPage.locator('[data-test="column-settings-panel"]')
    await expect(panel).toBeVisible()
    await inputByTest(panel, 'column-search').fill(secretCode)
    await expect(panel.locator('[data-column-key="cf_' + secretCode + '"]')).toHaveCount(0)
    await expect(panel.locator('.column-empty').first()).toBeVisible()
    await inputByTest(panel, 'column-search').fill('')
    await expect(panel.locator(`[data-column-key="cf_${visibleCode}"]`)).toBeVisible()
    await staffPage.screenshot({ path: resolve(QA_DIR, 'bom-staff-filtered.png') })
    await staffPage.locator('.el-drawer__close-btn:visible').click()

    // 直接调用普通员工的读接口：字段定义与值都不含隐藏字段，视图状态已裁剪
    const staffFields = await staffPage.evaluate(() => fetch('/api/bom-custom/fields', {
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
    }).then((response) => response.json()))
    expect(staffFields.items.some((entry) => entry.code === secretCode)).toBe(false)
    expect(staffFields.items.some((entry) => entry.code === visibleCode)).toBe(true)
    const staffValuesResp = await staffPage.evaluate((id) => fetch(`/api/bom-custom/values/${id}`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
    }).then((response) => response.json()), bomId)
    expect(JSON.stringify(staffValuesResp)).not.toContain('机密值不可见')
    expect(JSON.stringify(staffValuesResp)).not.toContain(secretCode)
    expect(staffValuesResp.values[String(itemId)][visibleCode]).toBe('普通可见值')
    const staffViews = await staffPage.evaluate(() => fetch('/api/bom-custom/views', {
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
    }).then((response) => response.json()))
    const staffRoleView = staffViews.items.find((entry) => entry.id === roleViewId)
    expect(staffRoleView).toBeTruthy()
    expect(staffRoleView.state.order).not.toContain(`cf_${secretCode}`)
    expect(staffRoleView.state.hidden).not.toContain(`cf_${secretCode}`)
    expect(staffRoleView.state.fixed).not.toContain(`cf_${secretCode}`)
    expect(staffRoleView.state.widths[`cf_${secretCode}`]).toBeUndefined()
    expect(staffViews.default_view_id).toBe(roleViewId)
    // 拥有 bom:manage 的业务角色也不能绕过隐藏字段配置直接写隐藏字段值
    const staffPut = await staffPage.evaluate(async ({ id, itemId, code }) => {
      const response = await fetch(`/api/bom-custom/values/${id}`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ items: [{ item_id: itemId, values: { [code]: '越权写入' } }] }),
      })
      return response.status
    }, { id: bomId, itemId, code: secretCode })
    expect(staffPut).toBe(400)
    await staffContext.close()
  } finally {
    if (roleViewId) {
      try { await apiRequest(page, 'PUT', `/bom-custom/views/${roleViewId}`, { is_default: false }) } catch { /* 清理尽力而为 */ }
      try { await apiRequest(page, 'DELETE', `/bom-custom/views/${roleViewId}`) } catch { /* 清理尽力而为 */ }
    }
    if (hiddenFieldId) {
      try { await apiRequest(page, 'DELETE', `/bom-custom/fields/${hiddenFieldId}`) } catch { /* 清理尽力而为 */ }
    }
    if (visibleFieldId) {
      try { await apiRequest(page, 'PUT', `/bom-custom/fields/${visibleFieldId}`, { status: 'disabled' }) } catch { /* 清理尽力而为 */ }
    }
    if (staffUserId) {
      try { await apiRequest(page, 'DELETE', `/users/${staffUserId}`) } catch { /* 清理尽力而为 */ }
    }
  }
})
