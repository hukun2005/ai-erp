import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * UI/UX 3.0 外壳设计规范 E2E（真实后端 + 真实 Vite 前端，不使用任何 mock）。
 *
 * 覆盖：
 *  1. 顶栏三区（左定位 / 中高频 / 右系统工具）在 1440 / 1366 / 1280 下入口可见、不重叠、不溢出；
 *     窄窗口搜索缩短为图标；「智能文档导入」始终可见并可直达 /ai-hub?tab=document-import。
 *  2. 显示设置（主题 / 密度）切换、快捷主题按钮 aria-label、深色浮层与 Element Plus 映射可读。
 *  3. PageHeader 结构与按钮层级（销售 / 采购 / 仓储中心）。
 *  4. 浅 / 深主题关键文字对比度基本检查 + .erp-btn-* 设计系统类契约。
 *  5. 手机端（390x844）入口收纳到「更多工具」菜单且智能文档导入 / 搜索仍可达。
 *  6. 业务中心内部 ?tab= 切换不重建外层业务中心实例（KeepAlive 稳定 key）。
 */

const ADMIN = { username: 'admin', password: 'admin123' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/UIUX_3_0/checks')
mkdirSync(QA_DIR, { recursive: true })

const SCREENSHOT_WIDTHS = [
  { key: '1440x900', width: 1440, height: 900 },
  { key: '1366x768', width: 1366, height: 768 },
  { key: '1280x800', width: 1280, height: 800 },
]

const DESKTOP_TOPBAR_CONTROLS = [
  'topbar-nav-toggle',
  'topbar-search',
  'global-doc-import-entry',
  'creation-center-trigger',
  'topbar-inbox',
  'topbar-ai',
  'theme-toggle',
  'display-settings-trigger',
  'user-menu-trigger',
]

const CENTERS = [
  {
    key: 'sales',
    path: '/sales-center?tab=orders',
    title: '销售中心',
    primary: '新建销售订单',
  },
  {
    key: 'purchase',
    path: '/purchase-center?tab=orders',
    title: '采购中心',
    primary: '新建采购订单',
  },
  {
    key: 'warehouse',
    path: '/warehouse-center?tab=inbounds',
    title: '仓储中心',
    primary: '登记入库',
  },
]

async function shot(page, name, options = {}) {
  await page.screenshot({ path: resolve(QA_DIR, name), ...options })
}

async function openGlobalDocDrawer(page) {
  const existing = page.locator('.global-doc-import-drawer')
  if (!(await existing.isVisible().catch(() => false))) {
    await page.getByTestId('global-doc-import-entry').click()
  }
  const drawer = page.locator('.global-doc-import-drawer')
  await expect(drawer).toBeVisible()
  await expect(drawer.locator('.page-title')).toContainText('智能文档导入')
  return drawer
}

async function closeGlobalDocDrawer(page) {
  const drawer = page.locator('.global-doc-import-drawer')
  if (await drawer.isVisible().catch(() => false)) {
    await drawer.getByTestId('global-doc-import-close').click()
    await expect(drawer).toBeHidden()
  }
}

async function waitForToastsGone(page) {
  // 登录后的欢迎提示位于顶栏中间，等待其消失，避免偶发遮挡中栏入口。
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 8_000 })
}

async function login(page, account = ADMIN) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
  await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({
    timeout: 30_000,
  })
  await waitForToastsGone(page)
}

async function openDisplaySettings(page) {
  await page.getByTestId('display-settings-trigger').click()
  await expect(page.locator('.display-menu')).toBeVisible()
}

async function topbarGeometry(page) {
  return page.evaluate((controlIds) => {
    const EMPTY = 0.5
    const box = (el) => {
      const r = el.getBoundingClientRect()
      return { x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom }
    }
    const bar = document.querySelector('[data-testid="topbar"]')
    const zones = ['topbar-left', 'topbar-center', 'topbar-right'].map((id) => {
      const el = document.querySelector(`[data-testid="${id}"]`)
      return { id, ...box(el) }
    })
    const controls = controlIds.map((id) => {
      const el = document.querySelector(`[data-testid="${id}"]`)
      if (!el) return { id, missing: true }
      const cs = getComputedStyle(el)
      return { id, ...box(el), display: cs.display, text: (el.textContent || '').trim() }
    })
    const docEntry = document.querySelector('[data-testid="global-doc-import-entry"]')
    const docText = docEntry?.querySelector('.doc-import-text')
    const searchBtn = document.querySelector('[data-testid="topbar-search"]')
    const searchText = searchBtn?.querySelector('.search-text')
    const searchKbd = searchBtn?.querySelector('kbd')
    return {
      vw: window.innerWidth,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      bar: box(bar),
      zones,
      controls,
      docTextVisible: Boolean(docText && docText.getBoundingClientRect().width > 0),
      searchTextVisible: Boolean(searchText && searchText.getBoundingClientRect().width > 0),
      searchKbdVisible: Boolean(searchKbd && searchKbd.getBoundingClientRect().width > 0),
      searchWidth: searchBtn ? searchBtn.getBoundingClientRect().width : 0,
      tolerance: EMPTY,
    }
  }, DESKTOP_TOPBAR_CONTROLS)
}

async function contrastReport(page, selectors) {
  return page.evaluate((items) => {
    function toRgb(color) {
      const match = String(color).match(/rgba?\(([^)]+)\)/)
      if (!match) return null
      const parts = match[1].split(/[,\s/]+/).filter(Boolean).map(Number)
      return [parts[0], parts[1], parts[2], parts.length > 3 ? parts[3] : 1]
    }
    function luminance(rgb) {
      const c = rgb.slice(0, 3).map((value) => {
        const s = value / 255
        return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4)
      })
      return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    }
    function effectiveBackground(el) {
      const layers = []
      let node = el
      while (node) {
        const cs = getComputedStyle(node)
        const color = toRgb(cs.backgroundColor)
        if (color && color[3] > 0) {
          layers.push(color)
          if (color[3] >= 0.999) break
        }
        node = node.parentElement
      }
      let base = [255, 255, 255]
      let index = layers.length - 1
      if (index >= 0 && layers[index][3] >= 0.999) {
        base = layers[index].slice(0, 3)
        index -= 1
      }
      for (; index >= 0; index -= 1) {
        const layer = layers[index]
        const alpha = layer[3]
        base = [0, 1, 2].map((k) => layer[k] * alpha + base[k] * (1 - alpha))
      }
      return base
    }
    return items.map(({ name, selector, min = 4.5 }) => {
      const el = document.querySelector(selector)
      if (!el) return { name, selector, missing: true }
      const cs = getComputedStyle(el)
      const fg = toRgb(cs.color)
      if (!fg) return { name, selector, missing: true, reason: `unparsed color ${cs.color}` }
      const bg = effectiveBackground(el)
      const l1 = luminance(fg)
      const l2 = luminance(bg)
      const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
      return {
        name,
        selector,
        min,
        ratio: Math.round(ratio * 100) / 100,
        color: cs.color,
        background: bg.map((value) => Math.round(value)),
        fontSize: cs.fontSize,
        fontWeight: cs.fontWeight,
      }
    })
  }, selectors)
}

function assertContrast(report, label) {
  for (const item of report) {
    expect(item.missing, `${label}: 找不到对比度采样元素 ${item.name} (${item.selector})`).toBeFalsy()
    expect(
      item.ratio,
      `${label}: ${item.name} 对比度 ${item.ratio} 低于 ${item.min}（前景 ${item.color} / 背景 rgb(${item.background.join(', ')})）`,
    ).toBeGreaterThanOrEqual(item.min)
  }
}

async function buttonProbe(page) {
  return page.evaluate(() => {
    const host = document.createElement('div')
    host.id = 'uiux3-btn-probe'
    host.style.cssText = 'position:fixed;left:-9999px;top:0;visibility:hidden;pointer-events:none'
    document.body.appendChild(host)
    const specs = [
      ['erp-btn erp-btn-primary', 'primary'],
      ['erp-btn erp-btn-secondary', 'secondary'],
      ['erp-btn erp-btn-ghost', 'ghost'],
      ['erp-btn erp-btn-danger', 'danger'],
      ['erp-btn erp-btn-table-action', 'tableAction'],
      ['erp-btn erp-btn-table-action erp-btn-danger', 'tableDanger'],
    ]
    const result = {}
    for (const [className, key] of specs) {
      const btn = document.createElement('button')
      btn.type = 'button'
      btn.className = className
      btn.textContent = '测试'
      host.appendChild(btn)
      const cs = getComputedStyle(btn)
      result[key] = {
        height: cs.height,
        bg: cs.backgroundColor,
        color: cs.color,
        radius: cs.borderTopLeftRadius,
        border: cs.borderTopColor,
      }
    }
    host.remove()
    return result
  })
}

test.describe('UI/UX 3.0 外壳与设计规范', () => {
  test('顶栏三区在 1440/1366/1280 下可见不溢出，智能文档导入可直达', async ({ page }) => {
    test.setTimeout(150_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    for (const width of SCREENSHOT_WIDTHS) {
      await page.setViewportSize({ width: width.width, height: width.height })
      await page.goto('/#/dashboard')
      await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({
        timeout: 30_000,
      })
      await expect(page.getByTestId('topbar')).toBeVisible()

      // 每个既有的 aria-label 都必须保留（可被辅助技术与测试定位；限定在顶栏内，避免命中侧栏同名入口）
      const topbar = page.getByTestId('topbar')
      await expect(topbar.getByRole('button', { name: /(收起|展开)侧栏/ })).toBeVisible()
      await expect(topbar.getByRole('button', { name: '全局搜索（Ctrl+K）' })).toBeVisible()
      await expect(topbar.getByRole('button', { name: '智能文档导入' })).toBeVisible()
      await expect(topbar.getByRole('button', { name: '新建', exact: true })).toBeVisible()
      await expect(topbar.getByRole('link', { name: /^消息中心/ })).toBeVisible()
      await expect(topbar.getByTestId('topbar-ai')).toBeVisible()
      await expect(topbar.getByRole('button', { name: /切换到(浅色|深色)模式/ })).toBeVisible()
      await expect(topbar.getByRole('button', { name: '显示设置' })).toBeVisible()
      await expect(topbar.getByRole('button', { name: '用户菜单' })).toBeVisible()

      for (const id of DESKTOP_TOPBAR_CONTROLS) {
        await expect(page.getByTestId(id), `${width.key} ${id} 应可见`).toBeVisible()
      }

      const geometry = await topbarGeometry(page)
      expect(geometry.overflow, `${width.key} 整体横向滚动`).toBeLessThanOrEqual(1)
      const bar = geometry.bar
      const [left, center, right] = geometry.zones
      expect(left.x, `${width.key} 左侧定位区起点`).toBeGreaterThanOrEqual(bar.x - 0.5)
      expect(left.right, `${width.key} 左侧定位区不与中栏重叠`).toBeLessThanOrEqual(center.x + 0.5)
      expect(center.right, `${width.key} 中栏不与右栏重叠`).toBeLessThanOrEqual(right.x + 0.5)
      expect(right.right, `${width.key} 右侧系统工具区在顶栏内`).toBeLessThanOrEqual(bar.right + 0.5)

      for (const control of geometry.controls) {
        expect(control.missing, `${width.key} 缺少入口 ${control.id}`).toBeFalsy()
        expect(control.w, `${width.key} ${control.id} 宽度为 0`).toBeGreaterThan(0)
        expect(control.x, `${width.key} ${control.id} 超出顶栏左侧`).toBeGreaterThanOrEqual(bar.x - 0.5)
        expect(control.right, `${width.key} ${control.id} 超出顶栏右侧`).toBeLessThanOrEqual(bar.right + 0.5)
        expect(control.y, `${width.key} ${control.id} 超出顶栏上沿`).toBeGreaterThanOrEqual(bar.y - 0.5)
        expect(control.bottom, `${width.key} ${control.id} 超出顶栏下沿`).toBeLessThanOrEqual(bar.bottom + 0.5)
      }

      // 面包屑标题必须真实占据宽度（不被中栏「吃掉」）
      const titleBox = await page.locator('.crumb-current').boundingBox()
      expect(titleBox?.width || 0, `${width.key} 面包屑标题被压缩`).toBeGreaterThan(30)
      await expect(page.locator('.crumb-current')).toContainText('经营看板')

      // 智能文档导入在三种宽度下都保留可见文字，不只靠图标/aria-label
      await expect(page.getByTestId('global-doc-import-entry')).toContainText('智能文档导入')
      expect(geometry.docTextVisible, `${width.key} 智能文档导入文字应可见`).toBe(true)

      if (width.width === 1280) {
        // 窄桌面：搜索缩短为图标按钮，但 aria-label 仍在
        expect(geometry.searchWidth, '1280 搜索按钮应缩短为图标').toBeLessThanOrEqual(42)
        expect(geometry.searchTextVisible).toBe(false)
        expect(geometry.searchKbdVisible).toBe(false)
        await expect(page.getByRole('button', { name: '全局搜索（Ctrl+K）' })).toBeVisible()
      } else {
        await expect(page.locator('.search-btn .search-text')).toBeVisible()
        await expect(page.locator('.search-btn kbd')).toBeVisible()
      }

      await shot(page, `uiux3-shell-topbar-${width.key}-light.png`)
    }

    // 与 PR99 合并后：全局入口直接打开统一智能文档导入抽屉（复用现有真实流程）
    await openGlobalDocDrawer(page)
    await shot(page, 'uiux3-shell-doc-import-from-topbar-1280.png')
    await closeGlobalDocDrawer(page)

    // 统一业务创建中心：单个「新建」入口打开创建中心，销售订单动作仍可用
    await page.getByTestId('creation-center-trigger').click()
    await expect(page.getByTestId('creation-center-dialog')).toBeVisible()
    await expect(page.getByTestId('creation-action-sales_order')).toBeVisible()
    await page.keyboard.press('Escape')

    // 已在 AI 智能中心内（切到「AI 助手」）时，顶栏全局导入抽屉仍可打开且不丢失当前页签
    await page.goto('/#/ai-hub?tab=assistant')
    await expect(page).toHaveURL(/ai-hub\?.*tab=assistant/, { timeout: 15_000 })
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('AI 助手')
    await page.locator('.center-tabs .el-tabs__item').filter({ hasText: 'AI 助手' }).click()
    await expect(page).toHaveURL(/ai-hub\?.*tab=assistant/, { timeout: 15_000 })
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('AI 助手')
    await openGlobalDocDrawer(page)
    await closeGlobalDocDrawer(page)
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('AI 助手')
  })

  test('显示设置可切换主题与密度，深色浮层与 Element Plus 映射可读', async ({ page }) => {
    test.setTimeout(150_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    // 默认浅色 + 紧凑
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
    await expect(page.locator('html')).toHaveAttribute('data-density', 'compact')

    await openDisplaySettings(page)
    await expect(page.locator('.display-menu')).toContainText('主题')
    await expect(page.locator('.display-menu')).toContainText('表格密度')
    await expect(page.getByTestId('theme-option-light')).toBeVisible()
    await expect(page.getByTestId('theme-option-dark')).toBeVisible()
    await expect(page.getByTestId('density-option-compact')).toBeVisible()
    await expect(page.getByTestId('density-option-standard')).toBeVisible()
    await expect(page.getByTestId('density-option-loose')).toBeVisible()
    const lightMenuBg = await page
      .locator('.display-menu')
      .evaluate((el) => getComputedStyle(el).backgroundColor)
    expect(lightMenuBg, '浅色下拉菜单不应是深色').toBe('rgb(255, 255, 255)')
    await shot(page, 'uiux3-shell-display-settings-light.png')

    // 通过显示设置切到深色
    await page.getByTestId('theme-option-dark').click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await expect
      .poll(() => page.evaluate(() => localStorage.getItem('erp.ui.theme')))
      .toBe('dark')
    await expect(page.locator('.display-menu')).toBeHidden()

    // 快捷主题按钮的 aria-label 随主题变化（既有功能/无障碍名称保留）
    await expect(page.getByRole('button', { name: '切换到浅色模式' })).toBeVisible()
    await shot(page, 'uiux3-shell-topbar-1440x900-dark.png')

    // 深色下重新打开显示设置：浮层为深色表面、菜单文字可读
    await openDisplaySettings(page)
    const darkMenu = await page.evaluate(() => {
      const menu = document.querySelector('.display-menu')
      const item = [...menu.querySelectorAll('.el-dropdown-menu__item')].find(
        (node) => !node.classList.contains('is-disabled') && !node.classList.contains('menu-caption'),
      )
      const parse = (value) => value.match(/\d+/g).slice(0, 3).map(Number)
      const luminance = (rgb) => {
        const c = rgb.map((v) => {
          const s = v / 255
          return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4)
        })
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
      }
      const bg = getComputedStyle(menu).backgroundColor
      const fg = getComputedStyle(item).color
      const l1 = luminance(parse(bg))
      const l2 = luminance(parse(fg))
      return {
        bg,
        fg,
        ratio: Math.round(((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)) * 100) / 100,
        bgLuminance: Math.round(l1 * 1000) / 1000,
        text: item.textContent.trim(),
      }
    })
    expect(darkMenu.bgLuminance, `深色下拉菜单背景过亮: ${darkMenu.bg}`).toBeLessThan(0.12)
    expect(darkMenu.ratio, '深色下拉菜单文字对比度').toBeGreaterThanOrEqual(4.5)
    await shot(page, 'uiux3-shell-display-settings-dark.png')

    // 切到标准密度：Element Plus 组件高度 / 表格密度令牌跟随
    await page.getByTestId('density-option-standard').click()
    await expect(page.locator('html')).toHaveAttribute('data-density', 'standard')
    await expect
      .poll(() => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--el-component-size').trim()))
      .toBe('32px')
    await expect
      .poll(() =>
        page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--erp-cell-padding-y').trim()),
      )
      .toBe('11px')

    // 再切回宽松并确认三段密度都可用
    await openDisplaySettings(page)
    await page.getByTestId('density-option-loose').click()
    await expect(page.locator('html')).toHaveAttribute('data-density', 'loose')
    await expect
      .poll(() => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--el-component-size').trim()))
      .toBe('36px')
    await expect
      .poll(() =>
        page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--erp-cell-padding-x').trim()),
      )
      .toBe('14px')

    // 深色下 Element Plus 的浮层 / 抽屉 / 弹窗 / 表格边框映射必须不是浅色默认值
    const epDark = await page.evaluate(() => {
      const rootStyle = getComputedStyle(document.documentElement)
      const probe = document.createElement('div')
      probe.style.cssText = 'position:fixed;left:-9999px;top:0;visibility:hidden'
      const table = document.createElement('div')
      table.className = 'el-table'
      const dialog = document.createElement('div')
      dialog.className = 'el-dialog'
      const drawer = document.createElement('div')
      drawer.className = 'el-drawer'
      probe.append(table, dialog, drawer)
      document.body.appendChild(probe)
      const result = {
        bgCanvas: rootStyle.getPropertyValue('--erp-bg-canvas').trim(),
        bgOverlay: rootStyle.getPropertyValue('--el-bg-color-overlay').trim(),
        bgFillLight: rootStyle.getPropertyValue('--erp-bg-subtle').trim(),
        elFillLight: rootStyle.getPropertyValue('--el-fill-color-light').trim(),
        elBg: rootStyle.getPropertyValue('--el-bg-color').trim(),
        tableBorder: getComputedStyle(table).getPropertyValue('--el-table-border-color').trim(),
        tableBg: getComputedStyle(table).getPropertyValue('--el-table-bg-color').trim(),
        dialogBg: getComputedStyle(dialog).backgroundColor,
        drawerBg: getComputedStyle(drawer).backgroundColor,
        popperBgVar: rootStyle.getPropertyValue('--el-bg-color-overlay').trim(),
      }
      probe.remove()
      return result
    })
    expect(epDark.bgCanvas.toLowerCase()).not.toBe('#ffffff')
    expect(epDark.elBg.toLowerCase()).not.toBe('#ffffff')
    expect(epDark.bgOverlay.toLowerCase()).not.toBe('#ffffff')
    expect(epDark.elFillLight.toLowerCase()).not.toBe('#ffffff')
    expect(epDark.tableBg.toLowerCase()).not.toBe('#ffffff')
    // 深色表格边框必须来自我们的深色令牌（默认 Element 边框是浅灰 #ebeef5）
    expect(epDark.tableBorder.toLowerCase()).not.toBe('#ebeef5')
    expect(epDark.tableBorder.toLowerCase()).not.toBe('#ffffff')
    const parseRgb = (value) => value.match(/\d+/g).slice(0, 3).map(Number)
    for (const [label, value] of [
      ['dialog', epDark.dialogBg],
      ['drawer', epDark.drawerBg],
    ]) {
      const [r, g, b] = parseRgb(value)
      expect(r + g + b, `深色 ${label} 背景应偏暗 (${value})`).toBeLessThan(240)
    }

    // 快捷主题按钮仍可单独切回浅色
    await page.getByTestId('theme-toggle').click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
    await expect(page.getByRole('button', { name: '切换到深色模式' })).toBeVisible()
    // 用户菜单在浅色下仍可打开并展示角色 / 退出登录
    await page.getByTestId('user-menu-trigger').click()
    await expect(page.locator('.el-dropdown-menu__item').filter({ hasText: '退出登录' }).last()).toBeVisible()
    await page.keyboard.press('Escape')
  })

  test('PageHeader 结构与按钮层级：销售/采购/仓储中心', async ({ page }) => {
    test.setTimeout(150_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    for (const center of CENTERS) {
      await page.goto(`/#${center.path}`)
      await expect(page.locator('.erp-page-header')).toBeVisible({ timeout: 30_000 })
      await expect(page.locator('.erp-page-header .page-title')).toHaveText(center.title)
      await expect(page.locator('.erp-page-header .page-subtitle')).not.toBeEmpty()
      await expect(page.locator('.erp-page-header .header-actions')).toBeVisible()
      await expect(page.locator('.erp-page-header .header-actions .center-search')).toBeVisible()

      // 主要操作：最多一个强调，位于 #primary 插槽且是实心主按钮
      const primaryWrapper = page.locator('.erp-page-header .header-actions-primary')
      await expect(primaryWrapper).toHaveCount(1)
      const primaryButtons = primaryWrapper.locator('.el-button')
      await expect(primaryButtons).toHaveCount(1)
      await expect(primaryButtons.first()).toHaveText(center.primary)
      await expect(primaryButtons.first()).toHaveClass(/el-button--primary/)
      await expect(primaryButtons.first()).not.toHaveClass(/is-plain/)

      const metrics = await page.evaluate(() => {
        const header = document.querySelector('.erp-page-header')
        const title = header.querySelector('.page-title')
        const subtitle = header.querySelector('.page-subtitle')
        const actions = header.querySelector('.header-actions')
        const primary = header.querySelector('.header-actions-primary .el-button')
        const primaryStyle = getComputedStyle(primary)
        const headerStyle = getComputedStyle(header)
        const titleStyle = getComputedStyle(title)
        const actionsStyle = getComputedStyle(actions)
        const emphasis = [...header.querySelectorAll('.header-actions .el-button--primary')].filter((btn) => {
          const style = getComputedStyle(btn)
          const bg = style.backgroundColor.match(/\d+/g)?.slice(0, 3).map(Number) || []
          // 实心主色（非白底）才是强调；plain 按钮背景是画布色
          return style.backgroundColor !== 'rgba(0, 0, 0, 0)' && bg[0] < 200
        })
        // 模拟存量页面的 #actions 里 type="primary" plain 按钮：应被全局样式降级为描边次级
        const legacy = document.createElement('button')
        legacy.type = 'button'
        legacy.className = 'el-button el-button--primary is-plain'
        legacy.textContent = '存量主按钮'
        actions.appendChild(legacy)
        const legacyStyle = getComputedStyle(legacy)
        const legacyResult = { bg: legacyStyle.backgroundColor, border: legacyStyle.borderColor, color: legacyStyle.color }
        legacy.remove()
        return {
          titleSize: titleStyle.fontSize,
          subtitleColor: getComputedStyle(subtitle).color,
          headerMarginBottom: parseFloat(headerStyle.marginBottom),
          actionsGap: actionsStyle.columnGap,
          primaryBg: primaryStyle.backgroundColor,
          primaryColor: primaryStyle.color,
          primaryHeight: Math.round(primary.getBoundingClientRect().height),
          emphasisCount: emphasis.length,
          legacyResult,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
        }
      })

      expect(metrics.titleSize, `${center.key} 标题字号`).toBe('20px')
      expect(metrics.headerMarginBottom, `${center.key} 头部与内容间距(20–24)`).toBeGreaterThanOrEqual(20)
      expect(metrics.headerMarginBottom, `${center.key} 头部与内容间距(20–24)`).toBeLessThanOrEqual(24)
      expect(metrics.actionsGap, `${center.key} 操作区间距`).toBe('8px')
      expect(metrics.primaryBg, `${center.key} 主操作应为实心主色`).toBe('rgb(37, 99, 235)')
      expect(metrics.primaryHeight, `${center.key} 主操作高度`).toBeGreaterThanOrEqual(28)
      expect(metrics.emphasisCount, `${center.key} 页面头部实心强调按钮最多一个`).toBeLessThanOrEqual(1)
      expect(metrics.overflow, `${center.key} 页面横向溢出`).toBeLessThanOrEqual(1)
      // 存量 primary plain 在页头被降为描边层级（不是主色实心背景）
      expect(metrics.legacyResult.bg).not.toBe('rgb(37, 99, 235)')
      expect(metrics.legacyResult.border).toContain('191, 219, 254')

      await shot(page, `uiux3-shell-pageheader-${center.key}-light.png`)
    }

    // 深色下 PageHeader 标题 / 主按钮仍可读（颜色走令牌）
    await openDisplaySettings(page)
    await page.getByTestId('theme-option-dark').click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await page.goto('/#/sales-center?tab=orders')
    await expect(page.locator('.erp-page-header .page-title')).toHaveText('销售中心')
    // 主题切换时按钮背景有过渡动画，轮询到终态再断言精确色值
    await expect
      .poll(() =>
        page.evaluate(() => {
          const btn = document.querySelector('.erp-page-header .header-actions-primary .el-button')
          if (!btn) return null
          const style = getComputedStyle(btn)
          return `${style.backgroundColor}|${style.color}`
        }),
      )
      .toBe('rgb(96, 165, 250)|rgb(11, 18, 32)')
    await page.waitForTimeout(350)
    await shot(page, 'uiux3-shell-pageheader-sales-dark.png')
  })

  test('浅/深主题关键文字对比度基本检查与设计系统按钮类', async ({ page }) => {
    test.setTimeout(180_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    const pages = [
      {
        key: 'dashboard',
        path: '/#/dashboard',
        heading: '经营看板',
        // 存量页面仍用 #actions + primary plain：页头全局样式已将其降为描边层级
        actionButton: '.erp-page-header .header-actions .el-button--primary',
      },
      {
        key: 'sales-center',
        path: '/#/sales-center?tab=orders',
        heading: '销售中心',
        actionButton: '.erp-page-header .header-actions-primary .el-button',
      },
    ]

    for (const theme of ['light', 'dark']) {
      if (theme === 'dark') {
        await openDisplaySettings(page)
        await page.getByTestId('theme-option-dark').click()
        await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
      } else {
        await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
      }

      for (const item of pages) {
        await page.goto(item.path)
        await expect(page.getByRole('heading', { name: item.heading, exact: false }).first()).toBeVisible({
          timeout: 30_000,
        })
        // 主题/路由切换时顶栏颜色有 CSS transition，等待过渡结束再量化对比度
        await page.waitForTimeout(400)
        await page.evaluate(() => document.fonts?.ready)
        await page.waitForTimeout(100)

        const report = await contrastReport(page, [
          { name: '页面标题', selector: '.erp-page-header .page-title', min: 3 },
          { name: '页面描述', selector: '.erp-page-header .page-subtitle', min: 4.5 },
          { name: '面包屑当前页', selector: '.crumb-current', min: 4.5 },
          { name: '顶栏搜索按钮', selector: '.search-btn', min: 4.5 },
          { name: '顶栏智能文档导入', selector: '.doc-import-btn', min: 4.5 },
  { name: '顶栏统一新建', selector: '.creation-trigger', min: 4.5 },
          { name: '顶栏 AI 助手', selector: '.ai-chip', min: 4.5 },
          { name: 'PageHeader 主操作', selector: item.actionButton, min: 4.5 },
          { name: '当前页面页签', selector: '.page-tab.active', min: 4.5 },
        ])
        assertContrast(report, `${theme} / ${item.key}`)

        // 表格表头 / 普通单元格文字也跟随主题（若当前页面有表格）
        const tableReport = await contrastReport(page, [
          { name: '表格表头', selector: '.el-table th.el-table__cell .cell', min: 4.5 },
          { name: '表格正文', selector: '.el-table td.el-table__cell .cell', min: 4.5 },
        ])
        for (const entry of tableReport) {
          if (!entry.missing) {
            expect(
              entry.ratio,
              `${theme} / ${item.key}: ${entry.name} 对比度 ${entry.ratio} 低于 ${entry.min}`,
            ).toBeGreaterThanOrEqual(entry.min)
          }
        }

        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        )
        expect(overflow, `${theme} / ${item.key} 横向溢出`).toBeLessThanOrEqual(1)

        // 顶栏仍完整，不因主题切换丢失入口
        await expect(page.getByTestId('global-doc-import-entry')).toBeVisible()
        await expect(page.getByTestId('display-settings-trigger')).toBeVisible()

        await shot(page, `uiux3-shell-contrast-${theme}-${item.key}.png`)
      }

      // 设计系统按钮类契约（当前为默认 compact 密度：--el-component-size = 30px）
      const probe = await buttonProbe(page)
      expect(probe.primary.height).toBe('30px')
      expect(probe.secondary.height).toBe('30px')
      expect(probe.ghost.height).toBe('30px')
      expect(probe.danger.height).toBe('30px')
      expect(probe.tableAction.height).toBe('26px')
      expect(probe.tableDanger.height).toBe('26px')
      expect(probe.primary.radius).toBe('8px')
      expect(probe.tableAction.radius).toBe('6px')
      expect(probe.ghost.bg).toBe('rgba(0, 0, 0, 0)')
      if (theme === 'light') {
        expect(probe.primary.bg).toBe('rgb(37, 99, 235)')
        expect(probe.primary.color).toBe('rgb(255, 255, 255)')
        expect(probe.danger.bg).toBe('rgb(185, 28, 28)')
        expect(probe.danger.color).toBe('rgb(255, 255, 255)')
        expect(probe.tableDanger.color).toBe('rgb(185, 28, 28)')
        expect(probe.secondary.bg).toBe('rgb(255, 255, 255)')
      } else {
        expect(probe.primary.bg).toBe('rgb(96, 165, 250)')
        // 深色主色为亮蓝，主按钮文字改为深色（≥ 7:1）
        expect(probe.primary.color).toBe('rgb(11, 18, 32)')
        expect(probe.danger.bg).toBe('rgb(248, 113, 113)')
        expect(probe.danger.color).toBe('rgb(36, 11, 11)')
      }
      // 主按钮文字与背景对比度
      const parse = (value) => value.match(/\d+/g).slice(0, 3).map(Number)
      const lum = (rgb) => {
        const c = rgb.map((v) => {
          const s = v / 255
          return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4)
        })
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
      }
      for (const key of ['primary', 'danger', 'secondary']) {
        const l1 = lum(parse(probe[key].bg))
        const l2 = lum(parse(probe[key].color))
        const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
        expect(ratio, `${theme} ${key} 按钮文字对比度 ${ratio.toFixed(2)}`).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  test('手机端 390x844：入口收进更多工具菜单，搜索与智能文档导入仍可达', async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 390, height: 844 })
    await login(page)

    await expect(page.getByTestId('topbar')).toBeVisible()
    await expect(page.getByTestId('topbar-search')).toBeVisible()
    await expect(page.getByTestId('global-doc-import-entry')).toBeVisible()
    await expect(page.getByTestId('display-settings-trigger')).toBeVisible()
    await expect(page.getByTestId('user-menu-trigger')).toBeVisible()
    await expect(page.getByTestId('topbar-tools')).toBeVisible()

    // 低频入口收进「更多工具」菜单（不占用顶栏宽度，但菜单里仍在）
    for (const id of ['topbar-inbox', 'topbar-ai', 'theme-toggle']) {
      await expect(page.getByTestId(id), `手机端 ${id} 应收进工具菜单`).toBeHidden()
    }
    await expect(page.getByTestId('creation-center-trigger')).toBeVisible()
    await expect(page.locator('.crumb-group')).toBeHidden()
    await expect(page.locator('.crumb-current')).toBeVisible()
    const titleBox = await page.locator('.crumb-current').boundingBox()
    expect(titleBox?.width || 0, '手机端标题不被入口挤没').toBeGreaterThan(40)

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow, '手机端整体横向溢出').toBeLessThanOrEqual(1)

    // 每个可见控件都在视口内
    const boxes = await page.evaluate(() => {
      const ids = ['topbar-search', 'global-doc-import-entry', 'topbar-tools', 'display-settings-trigger', 'user-menu-trigger', 'topbar-nav-toggle']
      return ids.map((id) => {
        const r = document.querySelector(`[data-testid="${id}"]`).getBoundingClientRect()
        return { id, x: r.x, right: r.right, y: r.y, bottom: r.bottom, w: r.width }
      })
    })
    for (const box of boxes) {
      expect(box.x, `手机端 ${box.id} 超出左边界`).toBeGreaterThanOrEqual(0)
      expect(box.right, `手机端 ${box.id} 超出右边界`).toBeLessThanOrEqual(390.5)
      expect(box.w, `手机端 ${box.id} 宽度为 0`).toBeGreaterThan(0)
    }
    await shot(page, 'uiux3-shell-mobile-390x844-light.png')

    // 统一新建入口在手机端仍可打开创建中心
    await page.getByTestId('creation-center-trigger').click()
    await expect(page.getByTestId('creation-center-dialog')).toBeVisible()
    await page.keyboard.press('Escape')
    // 更多工具菜单：消息中心 / AI 助手仍可访问
    await page.getByTestId('topbar-tools').click()
    await expect(page.locator('.tools-menu')).toBeVisible()
    const toolLabels = (await page.locator('.tools-menu .el-dropdown-menu__item').allTextContents()).join(' ')
    expect(toolLabels).toContain('消息中心')
    expect(toolLabels).toContain('AI 助手')
    await shot(page, 'uiux3-shell-mobile-tools-menu.png')
    await page.locator('.tools-menu .el-dropdown-menu__item').filter({ hasText: '消息中心' }).click()
    await expect(page).toHaveURL(/\/inbox(\?|$)/, { timeout: 15_000 })
    await expect(page.getByRole('heading', { name: '消息中心', exact: true }).first()).toBeVisible({
      timeout: 30_000,
    })

    // 回到看板后点击智能文档导入图标，验证手机端入口仍可打开统一导入抽屉
    await page.goto('/#/dashboard')
    await expect(page).toHaveURL(/\/dashboard(\?|$)/, { timeout: 15_000 })
    await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({
      timeout: 30_000,
    })
    await expect(page.locator('.crumb-current')).toHaveText('经营看板')
    await openGlobalDocDrawer(page)
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth))
      .toBeLessThanOrEqual(1)
    await shot(page, 'uiux3-shell-mobile-doc-import.png')
  })

  test('业务中心内部 tab 切换保留外壳实例（KeepAlive key 不随 tab 变化）', async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    await page.goto('/#/sales-center?tab=orders')
    await expect(page.locator('.business-center')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('.erp-page-header .page-title')).toHaveText('销售中心')
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('销售订单')
    const beforeTabs = await page.locator('.page-tab').count()

    // 给外壳业务中心 DOM 打标记：只有实例未被销毁重建，标记才会保留
    await page.evaluate(() => {
      document.querySelector('.business-center').__uiux3ShellMarker = 'keep-alive-ok'
    })

    const tabLabels = page.locator('.center-tabs > .el-tabs__header .el-tabs__item')
    await tabLabels.filter({ hasText: '销售报价' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=quotes/, { timeout: 15_000 })
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('销售报价')
    expect(
      await page.evaluate(() => document.querySelector('.business-center')?.__uiux3ShellMarker || null),
      '切到内部 tab 后业务中心外壳实例应保留（不重建）',
    ).toBe('keep-alive-ok')

    await tabLabels.filter({ hasText: '销售订单' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=orders/, { timeout: 15_000 })
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('销售订单')
    expect(
      await page.evaluate(() => document.querySelector('.business-center')?.__uiux3ShellMarker || null),
      '切回内部 tab 后业务中心外壳实例应保留（不重建）',
    ).toBe('keep-alive-ok')
    expect(await page.locator('.page-tab').count(), '内部 tab 切换不新增一级页签').toBe(beforeTabs)

    // 切到其它中心也应复用同一外壳 key 规则，不产生重复页签
    await page.goto('/#/purchase-center?tab=orders')
    await expect(page.locator('.erp-page-header .page-title')).toHaveText('采购中心')
    // 等待新中心实例真正挂载（旧中心实例在路由切换瞬间也会短暂读到新的 route.meta.title）
    await expect(page.locator('.center-tabs .el-tabs__item').filter({ hasText: '采购申请' })).toBeVisible({
      timeout: 30_000,
    })
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('采购订单')
    await expect(page.locator('.page-tab.active')).toContainText('采购中心')
    await page.evaluate(() => {
      document.querySelector('.business-center').__uiux3ShellMarker = 'purchase-keep-alive-ok'
    })
    await page.locator('.center-tabs > .el-tabs__header .el-tabs__item').filter({ hasText: '采购申请' }).click()
    await expect(page).toHaveURL(/purchase-center\?tab=requisitions/, { timeout: 15_000 })
    await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('采购申请')
    expect(
      await page.evaluate(() => document.querySelector('.business-center')?.__uiux3ShellMarker || null),
      '采购中心内部 tab 切换后外壳实例应保留（不重建）',
    ).toBe('purchase-keep-alive-ok')
  })
})
