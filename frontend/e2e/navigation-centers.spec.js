import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }
const SALES = { username: 'sales01', password: '123456' }
const BUYER = { username: 'buyer01', password: '123456' }
const WAREHOUSE = { username: 'wh01', password: '123456' }

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function switchAccount(page, account) {
  await page.evaluate(() => localStorage.clear())
  await page.goto('/#/login')
  await page.reload()
  await login(page, account)
}

test.describe.serial('业务中心导航整合', () => {
  test('各业务中心只有一个导航入口，旧地址保留兼容', async ({ page }) => {
    const errors = []
    page.on('pageerror', (error) => errors.push(String(error)))
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text())
    })

    await login(page, ADMIN)
    const menu = await page.evaluate(() => JSON.parse(localStorage.getItem('erp_menu') || '[]'))
    const names = menu.flatMap((group) => group.pages.map((item) => item.name))
    expect(names).toEqual(
      expect.arrayContaining([
        'sales-center',
        'purchase-center',
        'partner-center',
        'inventory-center',
        'warehouse-center',
        'bom-center',
        'production-center',
        'finance-center',
        'ai-hub',
      ]),
    )
    for (const old of [
      'quotations', 'sales-orders', 'returns', 'customers', 'suppliers',
      'requisitions', 'inquiries', 'purchase-orders', 'purchase-settlement',
      'inventory', 'pro-inventory', 'alert-logs', 'batch-trace',
      'inbounds', 'outbounds', 'transfers', 'stock-adjustments', 'stocktakes',
      'warehouses', 'boms', 'bom-workspace', 'production',
      'finance', 'receivables', 'payables', 'reconciliation', 'invoices',
      'three-way-match', 'ledger', 'tax-report', 'bank-reconciliation',
      'document-import', 'ai-center', 'ai-models', 'ai-work-center',
      'ai', 'risk-radar', 'automations',
    ]) {
      expect(names).not.toContain(old)
    }

    const tabLabels = () => page.locator('.center-tabs > .el-tabs__header .el-tabs__item')

    await page.goto('/#/sales-orders')
    await expect(page).toHaveURL(/sales-center\?tab=orders/)
    await expect(tabLabels()).toHaveText(['销售报价', '销售订单', '销售出库', '退货管理'])
    const topTabsBefore = await page.locator('.page-tab').count()
    await page.locator('.center-tabs > .el-tabs__header .el-tabs__item').filter({ hasText: '销售报价' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=quotes/)
    await expect(page.locator('.page-tab')).toHaveCount(topTabsBefore)
    await expect(page.locator('.page-tab.active')).toContainText('销售中心')

    await page.goto('/#/purchase-orders')
    await expect(page).toHaveURL(/purchase-center\?tab=orders/)
    await expect(tabLabels()).toHaveText(['采购申请', '采购询价', '采购订单', '入库结算明细'])

    await page.goto('/#/customers')
    await expect(page).toHaveURL(/partner-center\?tab=customers/)
    await expect(tabLabels()).toHaveText(['客户管理', '供应商管理'])

    await page.goto('/#/finance')
    await expect(page).toHaveURL(/finance-center\?tab=finance/)
    await expect(tabLabels()).toHaveText([
      '财务分析', '应收与对账', '应付与付款', '对账总览',
      '发票管理', '发票三单匹配', '总账与报表', '税务报表', '银行对账',
    ])

    await page.goto('/#/inventory')
    await expect(page).toHaveURL(/inventory-center\?tab=overview/)
    await expect(tabLabels()).toHaveText(['库存总览', '库存明细', '库存预警', '批次追溯'])

    await page.goto('/#/inbounds')
    await expect(page).toHaveURL(/warehouse-center\?tab=inbounds/)
    await expect(tabLabels()).toHaveText(['入库单', '库存调拨', '库存调整', '库存盘点', '仓库与库位'])

    await page.goto('/#/outbounds')
    await expect(page).toHaveURL(/sales-center\?tab=outbounds/)

    await page.goto('/#/boms')
    await expect(page).toHaveURL(/bom-center\?tab=list/)
    await page.locator('.center-tabs > .el-tabs__header .el-tabs__item').filter({ hasText: 'BOM 工作台' }).click()
    await expect(page).toHaveURL(/bom-center\?tab=workspace/)
    await expect(page.getByRole('heading', { name: 'BOM 主从表与编辑工作台' })).toBeVisible()

    await page.goto('/#/production')
    await expect(page).toHaveURL(/production-center\?tab=orders/)
    await expect(tabLabels()).toHaveText(['生产订单', '生产协同'])

    await page.goto('/#/ai')
    await expect(page).toHaveURL(/ai-hub\?tab=assistant/)
    await expect(tabLabels()).toHaveText([
      'AI 经营分析', 'AI 助手', 'AI 自动工作', 'AI 模型中心',
      '风险预警', '自动化规则', '智能文档导入',
    ])

    expect(errors).toEqual([])
  })

  test('合并后的中心仍按角色裁剪标签与入口', async ({ page }) => {
    await login(page, WAREHOUSE)
    await page.goto('/#/sales-center')
    await expect(page).toHaveURL(/sales-center/)
    await expect(page.locator('.center-tabs > .el-tabs__header .el-tabs__item')).toHaveText(['销售出库'])

    await page.goto('/#/warehouse-center')
    await expect(page.locator('.center-tabs > .el-tabs__header .el-tabs__item')).toHaveText([
      '入库单', '库存调拨', '库存调整', '库存盘点',
    ])
    await page.goto('/#/ai-hub')
    await expect(page.locator('.center-tabs > .el-tabs__header .el-tabs__item')).toHaveText([
      'AI 助手', '风险预警', '智能文档导入',
    ])

    await switchAccount(page, BUYER)
    await page.goto('/#/partner-center')
    await expect(page.locator('.center-tabs > .el-tabs__header .el-tabs__item')).toHaveText(['供应商管理'])

    await switchAccount(page, SALES)
    await page.goto('/#/ai-hub')
    await expect(page.locator('.center-tabs > .el-tabs__header .el-tabs__item')).toHaveText([
      'AI 经营分析', 'AI 助手', 'AI 自动工作', '风险预警', '智能文档导入',
    ])
  })
})
