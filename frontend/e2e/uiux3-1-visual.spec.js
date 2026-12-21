import { expect, test } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * UI/UX 3.1 验收：真实控件边界 + 多分辨率 + 明暗主题 + 三种密度 + 创建中心响应式 + 性能基线。
 * 截图输出 docs/qa/UIUX_3_1/<phase>/，指标输出 metrics-<phase>.json，用于修改前后对比。
 */
const ADMIN = { username: 'admin', password: 'admin123' }
const PHASE = process.env.UIUX31_PHASE || 'after'
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/UIUX_3_1', PHASE)
const VIEWPORTS = [
  { key: '1920x1080', width: 1920, height: 1080 },
  { key: '1600x900', width: 1600, height: 900 },
  { key: '1440x900', width: 1440, height: 900 },
  { key: '1366x768', width: 1366, height: 768 },
  { key: '1280x800', width: 1280, height: 800 },
  { key: '1024x768', width: 1024, height: 768 },
  { key: '768x1024', width: 768, height: 1024 },
  { key: '390x844', width: 390, height: 844 },
]
const metrics = { phase: PHASE, viewports: {}, densities: {}, perf: {} }

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
  await expect(page.locator('.topbar')).toBeVisible({ timeout: 20_000 })
  await waitToasts(page)
}

async function waitToasts(page) {
  // 登录欢迎等全局提示是短暂的顶层浮层，等它消失后再做真实控件边界检查
  await page.locator('.el-message').first().waitFor({ state: 'hidden', timeout: 8000 }).catch(() => {})
}

async function shot(page, name) {
  await waitToasts(page)
  await page.waitForTimeout(200)
  await page.screenshot({ path: resolve(QA_DIR, `${name}.png`) })
}

const trigger = (page) => page.getByTestId('creation-center-trigger')
const centerDialog = (page) => page.locator('.creation-center-dialog')

async function openCenter(page) {
  await trigger(page).click()
  await expect(centerDialog(page)).toBeVisible({ timeout: 10_000 })
  await expect(page.getByTestId('creation-center-search')).toBeVisible()
}

async function closeCenter(page) {
  await page.keyboard.press('Escape')
  await expect(centerDialog(page)).toBeHidden({ timeout: 10_000 })
}

/** 采集顶栏实际控件边界：可见性、互相重叠、命中测试、是否超出视口 */
function topbarGeometry(page) {
  return page.evaluate(() => {
    const sels = [
      '.search-btn',
      '[data-testid="global-doc-import-entry"]',
      '[data-testid="creation-center-trigger"]',
      '.bell-btn',
      '.ai-chip',
      '.theme-btn',
      '.user-chip',
    ]
    const visible = (el) => {
      if (!el) return false
      const r = el.getBoundingClientRect()
      const st = getComputedStyle(el)
      return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0
    }
    const rectOf = (el) => {
      const r = el.getBoundingClientRect()
      return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height }
    }
    const items = sels
      .map((sel) => ({ sel, el: document.querySelector(sel) }))
      .filter((item) => visible(item.el))
      .map((item) => ({ sel: item.sel, rect: rectOf(item.el) }))
    const overlaps = []
    for (let i = 0; i < items.length; i += 1) {
      for (let j = i + 1; j < items.length; j += 1) {
        const a = items[i].rect
        const b = items[j].rect
        const x = Math.min(a.right, b.right) - Math.max(a.left, b.left)
        const y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)
        if (x > 1 && y > 1) overlaps.push(`${items[i].sel} × ${items[j].sel}`)
      }
    }
    const hits = items.map((item) => {
      const el = document.querySelector(item.sel)
      const r = item.rect
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)
      return { sel: item.sel, hit: !!top && (el === top || el.contains(top) || top.contains(el)) }
    })
    const topbar = document.querySelector('.topbar')?.getBoundingClientRect()
    const tabs = document.querySelector('.page-tabs')?.getBoundingClientRect()
    const content = document.querySelector('.content')?.getBoundingClientRect()
    return {
      vw: window.innerWidth,
      vh: window.innerHeight,
      items,
      overlaps,
      hits,
      topbar: topbar ? { top: topbar.top, bottom: topbar.bottom, left: topbar.left, right: topbar.right } : null,
      tabs: tabs ? { top: tabs.top, bottom: tabs.bottom } : null,
      content: content ? { top: content.top } : null,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })
}

function assertTopbar(geo, label) {
  const bySel = Object.fromEntries(geo.items.map((item) => [item.sel, item.rect]))
  expect(geo.overlaps, `${label} 顶栏控件重叠`).toEqual([])
  expect(geo.hits.filter((item) => !item.hit), `${label} 顶栏控件被遮挡`).toEqual([])
  for (const item of geo.items) {
    expect(item.rect.left, `${label} ${item.sel} 超出左边界`).toBeGreaterThanOrEqual(-1)
    expect(item.rect.right, `${label} ${item.sel} 超出右边界`).toBeLessThanOrEqual(geo.vw + 1)
    expect(item.rect.top, `${label} ${item.sel} 超出上边界`).toBeGreaterThanOrEqual(-1)
    expect(item.rect.bottom, `${label} ${item.sel} 超出下边界`).toBeLessThanOrEqual(geo.vh + 1)
  }
  expect(bySel['.search-btn'], `${label} 搜索入口缺失`).toBeTruthy()
  expect(bySel['[data-testid="global-doc-import-entry"]'], `${label} 智能文档导入入口缺失`).toBeTruthy()
  expect(bySel['[data-testid="creation-center-trigger"]'], `${label} 新建入口缺失`).toBeTruthy()
  expect(bySel['.user-chip'], `${label} 用户菜单缺失`).toBeTruthy()
  expect(bySel['.search-btn'].width, `${label} 搜索入口被压缩`).toBeGreaterThanOrEqual(30)
  expect(bySel['[data-testid="global-doc-import-entry"]'].width, `${label} 导入入口被压缩`).toBeGreaterThanOrEqual(30)
  // 手机端（<=768）新建按钮按既有设计收为图标按钮，桌面/平板保留「新建」文字
  const createMinWidth = geo.vw <= 768 ? 30 : 48
  expect(bySel['[data-testid="creation-center-trigger"]'].width, `${label} 新建按钮被压缩`).toBeGreaterThanOrEqual(createMinWidth)
  expect(bySel['.user-chip'].width, `${label} 用户菜单被压缩`).toBeGreaterThanOrEqual(32)
  if (geo.tabs && geo.content) {
    expect(geo.tabs.bottom, `${label} 页签栏遮挡内容`).toBeLessThanOrEqual(geo.content.top + 2)
  }
}

test.describe.configure({ mode: 'serial' })

test('3.1 多分辨率：顶栏边界 / 页签 / 表格工具栏 / 创建中心 / 截图', async ({ page }) => {
  test.setTimeout(480_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)

  for (const viewport of VIEWPORTS) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await page.goto('/#/dashboard')
    await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 30_000 })
    await waitToasts(page)
    await page.waitForTimeout(250)

    const geo = await topbarGeometry(page)
    assertTopbar(geo, viewport.key)
    expect(geo.overflow, `${viewport.key} 整体横向溢出`).toBeLessThanOrEqual(1)

    // 页面标题不得与操作按钮重叠
    const titleOverlap = await page.evaluate(() => {
      const title = document.querySelector('.page-title')
      const actions = document.querySelector('.header-actions')
      if (!title || !actions) return false
      const a = title.getBoundingClientRect()
      const b = actions.getBoundingClientRect()
      return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
        Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1
    })
    expect(titleOverlap, `${viewport.key} 页面标题与操作按钮重叠`).toBe(false)
    await shot(page, `${viewport.key}-dashboard`)

    // 销售中心表格页：工具栏不得遮挡表格
    await page.goto('/#/sales-center?tab=orders')
    await expect(page.locator('.table-toolbar').filter({ visible: true }).first()).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('.el-table').filter({ visible: true }).first()).toBeVisible({ timeout: 30_000 })
    await page.waitForTimeout(250)
    const tableGeo = await page.evaluate(() => {
      const visible = (el) => el && el.offsetParent !== null && el.getBoundingClientRect().height > 0
      const toolbar = [...document.querySelectorAll('.table-toolbar')].find(visible)
      const table = [...document.querySelectorAll('.el-table')].find(visible)
      if (!toolbar || !table) return null
      const a = toolbar.getBoundingClientRect()
      const b = table.getBoundingClientRect()
      return { overlap: Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1, toolbarBottom: a.bottom, tableTop: b.top, toolbarHeight: a.height }
    })
    expect(tableGeo, `${viewport.key} 表格工具栏未渲染`).not.toBeNull()
    expect(tableGeo.overlap, `${viewport.key} 表格工具栏遮挡表格`).toBe(false)
    expect(tableGeo.toolbarBottom, `${viewport.key} 工具栏越过表格顶部`).toBeLessThanOrEqual(tableGeo.tableTop + 1)
    await shot(page, `${viewport.key}-sales-center`)

    // 创建中心：弹窗不超出屏幕，列表/详情布局与按钮不被裁切
    await openCenter(page)
    await page.waitForTimeout(150)
    const centerGeo = await page.evaluate(() => {
      const dlg = document.querySelector('.creation-center-dialog')
      const list = document.querySelector('.creation-list')
      const detail = document.querySelector('.creation-detail')
      const manual = document.querySelector('[data-testid="creation-manual-submit"]')
      const imp = document.querySelector('[data-testid="creation-import-submit"], [data-testid="creation-import-unavailable"]')
      const firstLabel = document.querySelector('.creation-item-label')
      const r = (el) => {
        if (!el) return null
        const b = el.getBoundingClientRect()
        return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width, height: b.height }
      }
      return {
        vw: window.innerWidth,
        vh: window.innerHeight,
        dlg: r(dlg),
        list: r(list),
        detail: r(detail),
        manual: r(manual),
        imp: r(imp),
        firstLabel: r(firstLabel),
        dialogOverflowX: dlg ? dlg.scrollWidth - dlg.clientWidth : 0,
      }
    })
    const label = `${viewport.key} 创建中心`
    expect(centerGeo.dlg, `${label} 未渲染`).toBeTruthy()
    expect(centerGeo.dlg.left, `${label} 超出左边界`).toBeGreaterThanOrEqual(-1)
    expect(centerGeo.dlg.top, `${label} 超出上边界`).toBeGreaterThanOrEqual(-1)
    expect(centerGeo.dlg.right, `${label} 超出右边界`).toBeLessThanOrEqual(centerGeo.vw + 1)
    expect(centerGeo.dlg.bottom, `${label} 超出下边界`).toBeLessThanOrEqual(centerGeo.vh + 1)
    expect(centerGeo.dialogOverflowX, `${label} 弹窗内部横向溢出`).toBeLessThanOrEqual(1)
    expect(centerGeo.manual.width, `${label} 手动新建按钮过窄`).toBeGreaterThanOrEqual(80)
    expect(centerGeo.manual.left, `${label} 手动按钮超出左边界`).toBeGreaterThanOrEqual(0)
    expect(centerGeo.manual.right, `${label} 手动按钮超出右边界`).toBeLessThanOrEqual(centerGeo.vw + 1)
    expect(centerGeo.manual.bottom, `${label} 手动按钮被裁切`).toBeLessThanOrEqual(centerGeo.vh + 1)
    expect(centerGeo.imp.width, `${label} 导入按钮过窄`).toBeGreaterThanOrEqual(80)
    expect(centerGeo.imp.right, `${label} 导入按钮超出右边界`).toBeLessThanOrEqual(centerGeo.vw + 1)
    expect(centerGeo.firstLabel.width, `${label} 业务名称不可见`).toBeGreaterThanOrEqual(24)
    if (viewport.width >= 861) {
      expect(centerGeo.detail.left, `${label} 左右两栏重叠`).toBeGreaterThanOrEqual(centerGeo.list.right - 1)
    } else {
      expect(centerGeo.detail.top, `${label} 窄屏未切换为上下布局`).toBeGreaterThanOrEqual(centerGeo.list.bottom - 1)
    }
    await shot(page, `${viewport.key}-creation-center`)
    await closeCenter(page)

    metrics.viewports[viewport.key] = {
      topbarControls: geo.items.length,
      searchWidth: Math.round(geo.items.find((i) => i.sel === '.search-btn').rect.width),
      createWidth: Math.round(geo.items.find((i) => i.sel === '[data-testid="creation-center-trigger"]').rect.width),
      toolbarHeight: Math.round(tableGeo.toolbarHeight),
      dialogWidth: Math.round(centerGeo.dlg.width),
      dialogHeight: Math.round(centerGeo.dlg.height),
      stacked: centerGeo.detail.top >= centerGeo.list.bottom - 1,
    }
  }
})

test('3.1 深色主题：关键页面可读、无硬编码白底与整体溢出', async ({ page }) => {
  test.setTimeout(180_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)
  await page.evaluate(() => localStorage.setItem('erp.ui.theme', 'dark'))
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')

  for (const viewport of [
    { key: '1440x900', width: 1440, height: 900 },
    { key: '1280x800', width: 1280, height: 800 },
  ]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await page.goto('/#/dashboard')
    await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 30_000 })
    await waitToasts(page)
    await page.waitForTimeout(250)
    const colors = await page.evaluate(() => {
      const parse = (value) => (value.match(/[\d.]+/g) || []).map(Number)
      const lum = (rgb) => (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255
      const bodyBg = parse(getComputedStyle(document.body).backgroundColor)
      const title = document.querySelector('.page-title')
      const titleColor = title ? parse(getComputedStyle(title).color) : [0, 0, 0]
      return { bodyLum: lum(bodyBg), titleLum: lum(titleColor) }
    })
    expect(colors.bodyLum, `${viewport.key} 深色主题页面背景过亮`).toBeLessThan(0.25)
    expect(colors.titleLum, `${viewport.key} 深色主题标题对比不足`).toBeGreaterThan(0.6)
    const geo = await topbarGeometry(page)
    assertTopbar(geo, `dark-${viewport.key}`)
    await shot(page, `dark-${viewport.key}-dashboard`)

    await page.goto('/#/sales-center?tab=orders')
    await expect(page.locator('.table-toolbar').filter({ visible: true }).first()).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('.el-table').filter({ visible: true }).first()).toBeVisible({ timeout: 30_000 })
    await page.waitForTimeout(250)
    await shot(page, `dark-${viewport.key}-sales-center`)

    await openCenter(page)
    await page.waitForTimeout(150)
    await shot(page, `dark-${viewport.key}-creation-center`)
    await closeCenter(page)
  }

  // 历史页面/组件中写死的浅色卡片背景应已收敛到主题令牌：深色模式下不得出现亮白面板
  await page.setViewportSize({ width: 1440, height: 900 })
  for (const path of ['/finance-center?tab=finance', '/users', '/quality', '/ai']) {
    await page.goto(`/#${path}`)
    await page.waitForLoadState('networkidle').catch(() => {})
    await page.waitForTimeout(250)
    const brightSurfaces = await page.evaluate(() => {
      const parse = (value) => (value.match(/[\d.]+/g) || []).map(Number)
      const lum = (rgb) => (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255
      return [...document.querySelectorAll('.metric-card, .role-card, .chat-body, .bubble, .summary-card')]
        .filter((el) => {
          const rect = el.getBoundingClientRect()
          return rect.width > 0 && rect.height > 0
        })
        .map((el) => ({ cls: String(el.className || ''), lum: lum(parse(getComputedStyle(el).backgroundColor)) }))
        .filter((row) => row.lum > 0.7)
    })
    expect(brightSurfaces, `${path} 深色模式存在硬编码亮色面板`).toEqual([])
  }
  await page.evaluate(() => localStorage.setItem('erp.ui.theme', 'light'))
})

test('3.1 显示密度：compact / standard / loose 表格行高与按钮高度', async ({ page }) => {
  test.setTimeout(180_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)

  for (const density of ['compact', 'standard', 'loose']) {
    await page.evaluate((value) => localStorage.setItem('erp.ui.density', value), density)
    await page.reload()
    await expect(page.locator('html')).toHaveAttribute('data-density', density)
    await page.goto('/#/sales-center?tab=orders')
    await expect(page.locator('.el-table__body .el-table__row').filter({ visible: true }).first()).toBeVisible({ timeout: 30_000 })
    // CI 环境数据刷新可能短暂重建表格行：轮询到真实行/表头/按钮同时可测量为止
    let measured = null
    await expect
      .poll(
        async () => {
          measured = await page.evaluate(() => {
            const shown = (el) => {
              const r = el.getBoundingClientRect()
              return r.width > 0 && r.height > 0
            }
            const row = [...document.querySelectorAll('.el-table__body .el-table__row')].find(shown)
            const head = [...document.querySelectorAll('.el-table__header-wrapper th.el-table__cell')].find(shown)
            const btn = [...document.querySelectorAll('.content .table-toolbar button, .content .table-toolbar .el-button, .content .el-button')].find(shown)
            const h = (el) => (el ? Math.round(el.getBoundingClientRect().height) : null)
            const token = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--erp-table-row-height'))
            return {
              rowHeight: h(row) ?? (Number.isFinite(token) ? Math.round(token) : null),
              headerHeight: h(head),
              buttonHeight: h(btn),
            }
          })
          return measured.rowHeight && measured.headerHeight && measured.buttonHeight
        },
        { timeout: 15_000, message: `${density} 表格尺寸未完成渲染` },
      )
      .toBeTruthy()
    metrics.densities[density] = measured
    expect(measured.rowHeight, `${density} 表格行高`).toBeGreaterThanOrEqual(30)
    expect(measured.headerHeight, `${density} 表头高度`).toBeGreaterThanOrEqual(30)
    expect(measured.buttonHeight, `${density} 按钮高度`).toBeGreaterThanOrEqual(24)
    await page.goto('/#/dashboard')
    await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 30_000 })
    await shot(page, `density-${density}-dashboard`)
  }
  expect(metrics.densities.compact.rowHeight).toBeLessThanOrEqual(metrics.densities.standard.rowHeight)
  expect(metrics.densities.standard.rowHeight).toBeLessThanOrEqual(metrics.densities.loose.rowHeight)
  expect(metrics.densities.compact.buttonHeight).toBeLessThanOrEqual(metrics.densities.loose.buttonHeight)
  await page.evaluate(() => localStorage.setItem('erp.ui.density', 'compact'))
})

test('3.1 表单/抽屉底部操作区不被裁切', async ({ page }) => {
  test.setTimeout(180_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)

  for (const viewport of [
    { key: '1440x900', width: 1440, height: 900 },
    { key: '390x844', width: 390, height: 844 },
  ]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await page.goto('/#/dashboard')
    await expect(page.locator('.topbar')).toBeVisible()

    // 全局智能文档导入抽屉：抽屉整体不超出视口，底部操作按钮在视口内
    await page.getByTestId('global-doc-import-entry').click()
    const drawer = page.getByTestId('global-document-import-drawer')
    await expect(drawer).toBeVisible({ timeout: 15_000 })
    await page.waitForTimeout(300)
    const drawerGeo = await page.evaluate(() => {
      const el = document.querySelector('[data-testid="global-document-import-drawer"]')
      const r = el.getBoundingClientRect()
      const startBtn = [...el.querySelectorAll('button')].find((b) => (b.textContent || '').includes('开始识别'))
      // 窄屏内容较长时允许滚动到主操作；scrollIntoView 后仍超出视口才算被裁切
      if (startBtn) startBtn.scrollIntoView({ block: 'center' })
      const sr = startBtn?.getBoundingClientRect()
      return {
        right: r.right,
        bottom: r.bottom,
        vw: window.innerWidth,
        vh: window.innerHeight,
        startVisible: !!startBtn && sr.width > 0 && sr.height > 0,
        startBottom: sr?.bottom ?? null,
      }
    })
    expect(drawerGeo.right, `${viewport.key} 抽屉超出右边界`).toBeLessThanOrEqual(drawerGeo.vw + 1)
    expect(drawerGeo.bottom, `${viewport.key} 抽屉超出下边界`).toBeLessThanOrEqual(drawerGeo.vh + 1)
    expect(drawerGeo.startVisible, `${viewport.key} 导入主操作按钮不可见`).toBe(true)
    expect(drawerGeo.startBottom, `${viewport.key} 导入主操作按钮被裁切`).toBeLessThanOrEqual(drawerGeo.vh + 1)
    await shot(page, `${viewport.key}-doc-import-drawer`)
    await page.keyboard.press('Escape')
    await expect(drawer).toBeHidden({ timeout: 10_000 })

    // 创建中心 -> 手动新建发票登记：真实表单弹窗底部操作区完整可见
    await openCenter(page)
    await page.getByTestId('creation-center-search').fill('发票')
    await centerDialog(page).getByTestId('creation-action-invoice').click()
    await centerDialog(page).getByTestId('creation-manual-submit').click()
    const formDialog = page.locator('.el-dialog:visible').filter({ hasText: '登记发票' }).first()
    await expect(formDialog, `${viewport.key} 发票登记表单弹窗未打开`).toBeVisible({ timeout: 20_000 })
    await page.waitForTimeout(300)
    const formGeo = await page.evaluate(() => {
      const visible = (el) => {
        if (!el) return false
        const r = el.getBoundingClientRect()
        const st = getComputedStyle(el)
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0
      }
      const dialogs = [...document.querySelectorAll('.el-dialog')].filter((d) => visible(d) && (d.textContent || '').includes('登记发票'))
      const dlg = dialogs[dialogs.length - 1]
      const footer = dlg?.querySelector('.el-dialog__footer')
      const buttons = [...(footer || dlg || document).querySelectorAll('button')].filter(visible)
      const dr = dlg?.getBoundingClientRect()
      const fr = footer?.getBoundingClientRect()
      return {
        vh: window.innerHeight,
        vw: window.innerWidth,
        dialogBottom: dr?.bottom ?? null,
        dialogRight: dr?.right ?? null,
        footerBottom: fr?.bottom ?? null,
        buttonCount: buttons.length,
        lastButtonBottom: buttons.length ? buttons[buttons.length - 1].getBoundingClientRect().bottom : null,
        lastButtonRight: buttons.length ? buttons[buttons.length - 1].getBoundingClientRect().right : null,
      }
    })
    expect(formGeo.buttonCount, `${viewport.key} 表单底部按钮缺失`).toBeGreaterThan(0)
    expect(formGeo.dialogBottom, `${viewport.key} 表单弹窗超出屏幕`).toBeLessThanOrEqual(formGeo.vh + 1)
    expect(formGeo.dialogRight, `${viewport.key} 表单弹窗超出右边界`).toBeLessThanOrEqual(formGeo.vw + 1)
    if (formGeo.footerBottom !== null) {
      expect(formGeo.footerBottom, `${viewport.key} 表单底部超出屏幕`).toBeLessThanOrEqual(formGeo.vh + 1)
    }
    expect(formGeo.lastButtonBottom, `${viewport.key} 表单保存按钮被裁切`).toBeLessThanOrEqual(formGeo.vh + 1)
    await shot(page, `${viewport.key}-invoice-form`)
    await page.keyboard.press('Escape')
    await expect(formDialog).toBeHidden({ timeout: 10_000 })
  }
})

test('3.1 性能基线：页面切换耗时与重复 API 请求计数', async ({ page }) => {
  test.setTimeout(180_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)
  const apiCalls = []
  page.on('request', (request) => {
    const url = request.url()
    if (url.includes('/api/')) apiCalls.push(url.replace(/^https?:\/\/[^/]+/, ''))
  })
  const switches = ['/sales-center?tab=orders', '/purchase-center?tab=orders', '/inventory-center?tab=detail', '/dashboard', '/sales-center?tab=orders']
  const durations = []
  for (const path of switches) {
    const start = Date.now()
    await page.goto(`/#${path}`)
    await page.waitForLoadState('networkidle').catch(() => {})
    await page.waitForTimeout(150)
    durations.push(Date.now() - start)
  }
  const counts = {}
  for (const url of apiCalls) counts[url] = (counts[url] || 0) + 1
  const duplicates = Object.entries(counts).filter(([, count]) => count > 1)
  metrics.perf = {
    switchDurationsMs: durations,
    avgSwitchMs: Math.round(durations.reduce((a, b) => a + b, 0) / durations.length),
    apiRequestCount: apiCalls.length,
    duplicateRequests: duplicates,
  }
  expect(metrics.perf.avgSwitchMs, '页面切换平均耗时异常').toBeLessThan(8000)
})

test.afterAll(() => {
  if (!metrics.perf.avgSwitchMs) return
  mkdirSync(QA_DIR, { recursive: true })
  writeFileSync(resolve(QA_DIR, `metrics-${PHASE}.json`), JSON.stringify(metrics, null, 2))
})
