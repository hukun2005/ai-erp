<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Production from './Production.vue'
import ProductionCenter from './ProductionCenter.vue'

const tabs = [
  { name: 'orders', label: '生产订单', component: Production, permsAny: ['production:view', 'production:manage', 'production:schedule', 'production:issue', 'production:approve'] },
  { name: 'collab', label: '生产协同', component: ProductionCenter, permsAny: ['production:view', 'production:manage', 'production:schedule', 'production:issue', 'production:approve'] },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="production" />
</template>
