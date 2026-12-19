<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Inbound from './Inbound.vue'
import Transfers from './Transfers.vue'
import StockAdjustments from './StockAdjustments.vue'
import Stocktakes from './Stocktakes.vue'
import Warehouses from './Warehouses.vue'

const tabs = [
  {
    name: 'inbounds',
    label: '入库单',
    component: Inbound,
    perm: 'inbound:view',
    actions: [{ label: '登记入库', to: '/inbounds', query: { new: '1' }, perm: 'inbound:manage' }],
  },
  { name: 'transfers', label: '库存调拨', component: Transfers, perm: 'transfer:view' },
  { name: 'adjustments', label: '库存调整', component: StockAdjustments, perm: 'inventory:view' },
  { name: 'stocktakes', label: '库存盘点', component: Stocktakes, perm: 'stocktake:view' },
  { name: 'warehouses', label: '仓库与库位', component: Warehouses, perm: 'warehouse:manage' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="warehouse" />
</template>
