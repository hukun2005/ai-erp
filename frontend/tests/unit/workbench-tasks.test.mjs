import assert from 'node:assert/strict'
import test from 'node:test'

import { dedupeWorkbenchTasks, workbenchTaskIdentity } from '../../src/utils/workbenchTasks.js'

test('同一业务任务跨中心聚合，保留多个关联来源', () => {
  const merged = dedupeWorkbenchTasks([
    {
      key: 'purchase-ordered',
      label: '已下单待收货',
      dedupeKey: 'purchase:ordered:receive',
      relatedSources: ['采购中心', '库存中心'],
    },
    {
      key: 'inventory-pending-in',
      label: '待收货采购单',
      dedupeKey: 'purchase:ordered:receive',
      relatedSources: ['采购中心', '库存中心'],
    },
  ])
  assert.equal(merged.length, 1)
  assert.deepEqual(merged[0].relatedSources, ['采购中心', '库存中心'])
  assert.deepEqual(merged[0].sourceKeys, ['purchase-ordered', 'inventory-pending-in'])
})

test('不同状态、动作、审批节点与不同订单不会仅因名称相近被合并', () => {
  const items = [
    { key: 'purchase-pending', label: '待审批采购订单', objectType: 'purchase_order', taskType: 'approve', status: 'pending', action: 'approve' },
    { key: 'purchase-ordered', label: '待审批采购订单', objectType: 'purchase_order', taskType: 'approve', status: 'ordered', action: 'approve' },
    { key: 'purchase-receive', label: '待审批采购订单', objectType: 'purchase_order', taskType: 'receive', status: 'ordered', action: 'receive' },
    { key: 'sales-a', label: '同一客户待审核订单', objectType: 'sales_order', taskType: 'approve', status: 'pending', action: 'approve', objectId: 'A' },
    { key: 'sales-b', label: '同一客户待审核订单', objectType: 'sales_order', taskType: 'approve', status: 'pending', action: 'approve', objectId: 'B' },
  ]
  assert.equal(new Set(items.map(workbenchTaskIdentity)).size, 5)
  assert.equal(dedupeWorkbenchTasks(items).length, 5)
})

test('无 dedupeKey 时按业务对象/任务/状态/动作生成稳定标识', () => {
  const a = { key: 'k1', objectType: 'inbound', taskType: 'confirm', status: 'draft', action: 'confirm' }
  const b = { key: 'k2', objectType: 'inbound', taskType: 'confirm', status: 'draft', action: 'confirm' }
  const c = { key: 'k3', objectType: 'inbound', taskType: 'confirm', status: 'posted', action: 'confirm' }
  assert.equal(workbenchTaskIdentity(a), workbenchTaskIdentity(b))
  assert.notEqual(workbenchTaskIdentity(a), workbenchTaskIdentity(c))
  assert.equal(dedupeWorkbenchTasks([a, b, c]).length, 2)
})
