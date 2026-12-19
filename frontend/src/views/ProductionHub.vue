<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Production from './Production.vue'
import ProductionCenter from './ProductionCenter.vue'

const tabs = [
  { name: 'orders', label: '生产订单', component: Production, perm: 'production:view' },
  { name: 'collab', label: '生产协同', component: ProductionCenter, perm: 'production:view' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="production" />
</template>
