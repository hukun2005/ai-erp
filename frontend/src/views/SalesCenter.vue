<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Quotations from './Quotations.vue'
import SalesOrders from './SalesOrders.vue'
import Returns from './Returns.vue'
import Outbounds from './Outbounds.vue'

const tabs = [
  { name: 'quotes', label: '销售报价', component: Quotations, permsAny: ['quote:view', 'quote:manage'] },
  {
    name: 'orders',
    label: '销售订单',
    component: SalesOrders,
    permsAny: ['sales:view', 'sales:manage', 'sales:approve', 'order:intake', 'order:confirm'],
    actions: [{ label: '新建销售订单', to: '/sales-orders', query: { new: '1' }, perm: 'sales:manage' }],
  },
  { name: 'outbounds', label: '销售出库', component: Outbounds, permsAny: ['outbound:view', 'outbound:manage', 'outbound:approve'] },
  { name: 'returns', label: '退货管理', component: Returns, permsAny: ['return:view', 'return:manage', 'return:approve'] },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="sales" default-tab="orders" />
</template>
