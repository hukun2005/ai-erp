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
    permsAny: ['inbound:view', 'inbound:manage'],
    actions: [{ label: '登记入库', to: '/inbounds', query: { new: '1' }, perm: 'inbound:manage' }],
  },
  { name: 'transfers', label: '库存调拨', component: Transfers, permsAny: ['transfer:view', 'transfer:manage', 'transfer:approve'] },
  { name: 'adjustments', label: '库存调整', component: StockAdjustments, permsAny: ['inventory:view', 'inventory:adjust'] },
  { name: 'stocktakes', label: '库存盘点', component: Stocktakes, permsAny: ['stocktake:view', 'stocktake:manage', 'stocktake:approve'] },
  { name: 'warehouses', label: '仓库与库位', component: Warehouses, perm: 'warehouse:manage' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="warehouse" />
</template>
