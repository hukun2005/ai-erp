import test from 'node:test'
import assert from 'node:assert/strict'
import {
  backendCenterTabVisible,
  canAccessCenterTab,
  computeCenterVisibility,
  routePermissionAllowed,
} from '../../src/utils/centerPermissions.js'

const CENTERS = [
  {
    center_key: 'purchase',
    title: '采购中心',
    kind: 'center',
    permissions: ['purchase:view', 'purchase:receive', 'purchase:approve'],
    tabs: [
      { tab_key: 'orders', title: '采购订单', permissions: ['purchase:view', 'purchase:receive', 'purchase:approve'] },
      { tab_key: 'inquiries', title: '采购询价', permissions: ['purchase:view'] },
      { tab_key: 'settlement', title: '入库结算明细', permissions: ['inbound:view'] },
    ],
  },
  {
    center_key: 'sales',
    title: '销售中心',
    kind: 'center',
    permissions: ['sales:view', 'quote:view'],
    tabs: [{ tab_key: 'orders', title: '销售订单', permissions: ['sales:view'] }],
  },
]

function makeStore({ permissions = [], menu = [] } = {}) {
  const set = new Set(permissions)
  return {
    permissions,
    menu,
    hasPerm: (perm) => set.has('*') || set.has(perm),
    hasAnyPerm: (perms) => set.has('*') || (perms || []).some((perm) => set.has(perm)),
  }
}

test('拥有任意一项映射业务操作权限即自动显示业务中心，无需单独标签权限', () => {
  const centers = computeCenterVisibility(['purchase:receive'], CENTERS)
  const purchase = centers.find((unit) => unit.center_key === 'purchase')
  const sales = centers.find((unit) => unit.center_key === 'sales')
  assert.equal(purchase.visible, true)
  assert.deepEqual(purchase.trigger_permissions, ['purchase:receive'])
  assert.equal(purchase.granted_count, 1)
  assert.equal(purchase.total_count, 3)
  assert.deepEqual(purchase.ungranted_operations, ['purchase:view', 'purchase:approve'])
  const tabs = Object.fromEntries(purchase.tabs.map((tab) => [tab.tab_key, tab]))
  assert.equal(tabs.orders.visible, true)
  assert.equal(tabs.inquiries.visible, false)
  assert.equal(tabs.settlement.visible, false)
  assert.equal(sales.visible, false)
  assert.equal(sales.granted_count, 0)
})

test('没有任何相关有效权限时业务中心自动隐藏', () => {
  const centers = computeCenterVisibility([], CENTERS)
  assert.ok(centers.every((unit) => unit.visible === false))
  assert.ok(centers.every((unit) => unit.trigger_permissions.length === 0))
})

test('通配权限（管理员）显示全部业务中心与页面', () => {
  const centers = computeCenterVisibility(['*'], CENTERS)
  assert.ok(centers.every((unit) => unit.visible === true))
  assert.equal(centers[0].granted_count, 3)
  assert.ok(centers[0].tabs.every((tab) => tab.visible))
})

test('路由权限在本地 meta 未命中时回退到后端自动生成的菜单快照', () => {
  const route = { name: 'purchase-center', meta: { permAny: ['purchase:view'] } }
  const partialStore = makeStore({
    permissions: ['purchase:receive'],
    menu: [{ name: '采购管理', pages: [{ name: 'purchase-center', perms_any: ['purchase:receive', 'purchase:view'] }] }],
  })
  assert.equal(routePermissionAllowed(route, partialStore), true)
  const noMenuStore = makeStore({ permissions: ['purchase:receive'], menu: [] })
  assert.equal(routePermissionAllowed(route, noMenuStore), false)
  const otherCenter = makeStore({
    permissions: ['sales:view'],
    menu: [{ name: '销售管理', pages: [{ name: 'sales-center', perms_any: ['sales:view'] }] }],
  })
  assert.equal(routePermissionAllowed(route, otherCenter), false)
})

test('内部标签优先采用后端 centers 的最终可见性（显式收回查看权限后隐藏）', () => {
  const store = makeStore({ permissions: ['return:manage', 'return:approve'] })
  store.centers = [
    {
      center_key: 'sales',
      tabs: [{ tab_key: 'returns', visible: false }],
    },
  ]
  const returnsTab = { name: 'returns', permsAny: ['return:view', 'return:manage', 'return:approve'] }
  assert.equal(backendCenterTabVisible(store, 'sales', 'returns'), false)
  assert.equal(canAccessCenterTab(returnsTab, store, 'sales'), false)
  // 后端未下发该中心/标签时回退本地声明
  assert.equal(backendCenterTabVisible(store, 'purchase', 'orders'), null)
  assert.equal(canAccessCenterTab(returnsTab, store, 'purchase'), true)
})
