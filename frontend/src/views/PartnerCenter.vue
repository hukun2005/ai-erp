<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Customers from './Customers.vue'
import Suppliers from './Suppliers.vue'

const tabs = [
  {
    name: 'customers',
    label: '客户管理',
    component: Customers,
    perm: 'customer:view',
    actions: [{ label: '新建客户', to: '/customers', query: { new: '1' }, perm: 'customer:manage' }],
  },
  { name: 'suppliers', label: '供应商管理', component: Suppliers, perm: 'supplier:view' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="partner" />
</template>
