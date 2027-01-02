<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Requisitions from './Requisitions.vue'
import Inquiries from './Inquiries.vue'
import PurchaseOrders from './PurchaseOrders.vue'
import ProPurchaseSettlement from './ProPurchaseSettlement.vue'

const tabs = [
  { name: 'requisitions', label: '采购申请', component: Requisitions, permsAny: ['requisition:view', 'requisition:manage', 'requisition:approve'] },
  { name: 'inquiries', label: '采购询价', component: Inquiries, permsAny: ['purchase:view', 'purchase:manage'] },
  {
    name: 'orders',
    label: '采购订单',
    component: PurchaseOrders,
    permsAny: ['purchase:view', 'purchase:manage', 'purchase:receive', 'purchase:approve'],
    actions: [{ label: '新建采购订单', to: '/purchase-orders', query: { new: '1' }, perm: 'purchase:manage' }],
  },
  { name: 'settlement', label: '入库结算明细', component: ProPurchaseSettlement, permsAny: ['inbound:view', 'inbound:manage'] },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="purchase" default-tab="orders" />
</template>
