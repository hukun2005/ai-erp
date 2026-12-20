import test from 'node:test'
import assert from 'node:assert/strict'
import {
  accessibleRoutesFor,
  canAccessCenterTab,
  canAccessLocation,
  canAccessRouteName,
  canAccessTopTab,
  filterCenterItemsByPermissions,
  filterTabsByPermissions,
  filterTopTabsByPermissions,
  firstAccessibleRoute,
  isMenuUsable,
} from '../../src/utils/centerPermissions.js'
import { HOME_TAB, tabsStorageKey } from '../../src/stores/tabs.js'

function makeStore({ permissions = [], pages = [], menuUsable = true, menu = null } = {}) {
  const perms = new Set(permissions)
  const menuGroups = menu || (pages.length ? [{ name: '测试分组', pages: pages.map((name) => ({ name })) }] : [])
  return {
    menu: menuGroups,
    menuUsable,
    menuStatus: menuUsable ? 'ready' : 'error',
    hasPerm: (perm) => perms.has('*') || perms.has(perm),
    hasAnyPerm: (list) => (list || []).some((perm) => perms.has('*') || perms.has(perm)),
  }
}

test('顶部路由必须同时满足最终权限与后端菜单', () => {
  const sales = makeStore({
    permissions: ['sales:view', 'quote:view'],
    pages: ['my-workbench', 'inbox', 'sales-center'],
  })
  assert.equal(canAccessRouteName(sales, 'sales-center'), true)
  assert.equal(canAccessRouteName(sales, 'finance-center'), false)
  assert.equal(canAccessLocation(sales, '/finance-center'), false)
  // 旧地址落到最终中心路由：/returns 的 tab=returns 会由中心按内部标签权限再次过滤
  assert.equal(canAccessLocation(sales, '/returns'), true)
  // 有权限但后端菜单未下发对应中心 → 不可访问
  const customerNoMenu = makeStore({ permissions: ['customer:view'], pages: ['sales-center'] })
  assert.equal(canAccessLocation(customerNoMenu, '/customers'), false)
  // /sales-orders → /sales-center?tab=orders，按落点路由的权限+菜单判断
  assert.equal(canAccessLocation(sales, '/sales-orders?new=1'), true)
  assert.deepEqual(
    accessibleRoutesFor(sales).map((route) => route.name),
    ['my-workbench', 'inbox', 'sales-center'],
  )
  assert.equal(firstAccessibleRoute(sales).name, 'my-workbench')
})

test('空菜单 fail-closed，不回退本地全量路由', () => {
  const store = makeStore({ permissions: ['*'], menu: [], menuUsable: true })
  assert.equal(isMenuUsable(store), true)
  assert.equal(canAccessRouteName(store, 'dashboard'), false)
  assert.equal(canAccessLocation(store, '/sales-center'), false)
  assert.equal(firstAccessibleRoute(store), null)
  assert.deepEqual(accessibleRoutesFor(store), [])
})

test('菜单未加载 / 加载失败且无快照时任何路由都不可访问', () => {
  const store = makeStore({ permissions: ['*'], menu: [], menuUsable: false })
  assert.equal(isMenuUsable(store), false)
  assert.equal(canAccessRouteName(store, 'dashboard'), false)
  assert.equal(canAccessLocation(store, '/dashboard'), false)
})

test('legacy 路由仅在权限满足且菜单快照可用时作为直达兼容', () => {
  const manager = makeStore({ permissions: ['user:manage'], pages: ['system-center'] })
  assert.equal(canAccessRouteName(manager, 'access-control'), true)
  assert.equal(canAccessRouteName(manager, 'audit-logs'), false)
  const sales = makeStore({ permissions: ['sales:view'], pages: ['sales-center'] })
  assert.equal(canAccessRouteName(sales, 'access-control'), false)
  assert.equal(canAccessRouteName(makeStore({ permissions: ['audit:view'], pages: [], menuUsable: false }), 'audit-logs'), false)
  // 成功返回的空菜单：legacy 也不放行
  assert.equal(canAccessRouteName(makeStore({ permissions: ['audit:view'], menu: [], menuUsable: true }), 'audit-logs'), false)
})

test('内部标签每个都必须显式声明 perm/permsAny，缺声明按无权处理', () => {
  const store = makeStore({ permissions: ['production:view', 'production:schedule'], pages: ['production-center'] })
  assert.equal(canAccessCenterTab({ name: 'overview', perm: 'production:view' }, store), true)
  assert.equal(canAccessCenterTab({ name: 'schedule', perm: 'production:schedule' }, store), true)
  assert.equal(canAccessCenterTab({ name: 'prep', perm: 'production:issue' }, store), false)
  assert.equal(canAccessCenterTab({ name: 'lines', permsAny: ['production:manage', 'production:schedule'] }, store), true)
  assert.equal(canAccessCenterTab({ name: 'bom', permsAny: ['production:manage', 'production:approve'] }, store), false)
  assert.equal(canAccessCenterTab({ name: 'legacy-free' }, store), false)
  assert.equal(canAccessCenterTab({ name: 'blank', perm: '', permsAny: [] }, store), false)
  const tabs = [
    { name: 'overview', perm: 'production:view' },
    { name: 'schedule', perm: 'production:schedule' },
    { name: 'prep', perm: 'production:issue' },
    { name: 'naked' },
  ]
  assert.deepEqual(
    filterTabsByPermissions(tabs, store).map((tab) => tab.name),
    ['overview', 'schedule'],
  )
})

test('内部标签同时声明 perm 与 permsAny 时两者都需满足', () => {
  const store = makeStore({ permissions: ['a:view', 'b:view'] })
  assert.equal(canAccessCenterTab({ perm: 'a:view', permsAny: ['c:view'] }, store), false)
  assert.equal(canAccessCenterTab({ perm: 'a:view', permsAny: ['b:view'] }, store), true)
})

test('页头动作 / 工作台条目使用同一过滤口径', () => {
  const store = makeStore({ permissions: ['customer:view', 'customer:manage'] })
  const actions = [
    { label: '新建客户', perm: 'customer:manage' },
    { label: '查看客户', perm: 'customer:view' },
    { label: '无权限声明' },
    { label: '审批', permsAny: ['user:manage', 'audit:view'] },
  ]
  assert.deepEqual(
    filterCenterItemsByPermissions(actions, store).map((item) => item.label),
    ['新建客户', '查看客户'],
  )
})

test('顶部页签按当前权限+菜单过滤，撤销的页签会被移除', () => {
  const store = makeStore({ permissions: ['sales:view', 'dashboard:view'], pages: ['sales-center', 'dashboard'] })
  const tabs = [
    { ...HOME_TAB },
    { name: 'sales-center', path: '/sales-center?tab=orders', title: '销售中心' },
    { name: 'finance-center', path: '/finance-center?tab=finance', title: '财务中心' },
  ]
  assert.equal(canAccessTopTab(store, tabs[0]), true)
  assert.equal(canAccessTopTab(store, tabs[1]), true)
  assert.equal(canAccessTopTab(store, tabs[2]), false)
  assert.deepEqual(
    filterTopTabsByPermissions(tabs, store).map((tab) => tab.name),
    ['dashboard', 'sales-center'],
  )
  // 没有 dashboard:view 时固定首页签也不合法
  const noDashboard = makeStore({ permissions: ['sales:view'], pages: ['sales-center'] })
  assert.equal(canAccessTopTab(noDashboard, HOME_TAB), false)
})

test('页签存储 key 只用稳定 user_id，没有 user_id 不产生全局/旧 key', () => {
  assert.equal(tabsStorageKey(7), 'erp.tabs.7')
  assert.equal(tabsStorageKey('user-abc'), 'erp.tabs.user-abc')
  assert.equal(tabsStorageKey(''), '')
  assert.equal(tabsStorageKey(null), '')
  assert.equal(tabsStorageKey(undefined), '')
  assert.notEqual(tabsStorageKey(''), 'erp.tabs')
})
