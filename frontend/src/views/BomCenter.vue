<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Bom from './Bom.vue'
import ProBom from './ProBom.vue'

const tabs = [
  { name: 'list', label: 'BOM 清单', component: Bom, perm: 'bom:view' },
  { name: 'workspace', label: 'BOM 工作台', component: ProBom, perm: 'bom:view' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="bom" />
</template>
