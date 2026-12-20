<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Inventory from './Inventory.vue'
import ProInventory from './ProInventory.vue'
import AlertLogs from './AlertLogs.vue'
import BatchTrace from './BatchTrace.vue'

const tabs = [
  {
    name: 'overview',
    label: '库存总览',
    component: Inventory,
    permsAny: ['inventory:view', 'inventory:adjust'],
    actions: [{ label: '查看库存预警', to: '/inventory', query: { low: '1' }, perm: 'inventory:view' }],
  },
  { name: 'detail', label: '库存明细', component: ProInventory, permsAny: ['inventory:view', 'inventory:adjust'] },
  { name: 'alert', label: '库存预警', component: AlertLogs, permsAny: ['inventory:view', 'inventory:adjust'] },
  { name: 'trace', label: '批次追溯', component: BatchTrace, permsAny: ['inventory:view', 'inventory:adjust'] },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="inventory" />
</template>
