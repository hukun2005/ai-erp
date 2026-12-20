<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Quotations from './Quotations.vue'
import SalesOrders from './SalesOrders.vue'
import Returns from './Returns.vue'
import Outbounds from './Outbounds.vue'

const tabs = [
  { name: 'quotes', label: '销售报价', component: Quotations, perm: 'quote:view' },
  {
    name: 'orders',
    label: '销售订单',
    component: SalesOrders,
    perm: 'sales:view',
    actions: [{ label: '新建销售订单', to: '/sales-orders', query: { new: '1' }, perm: 'sales:manage' }],
  },
  { name: 'outbounds', label: '销售出库', component: Outbounds, perm: 'outbound:view' },
  { name: 'returns', label: '退货管理', component: Returns, perm: 'return:view' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="sales" />
</template>
