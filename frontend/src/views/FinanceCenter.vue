<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Finance from './Finance.vue'
import Receivables from './Receivables.vue'
import Payables from './Payables.vue'
import Reconciliation from './Reconciliation.vue'
import Invoices from './Invoices.vue'
import ThreeWayMatch from './ThreeWayMatch.vue'
import Ledger from './Ledger.vue'
import TaxReport from './TaxReport.vue'
import BankReconciliation from './BankReconciliation.vue'

const tabs = [
  { name: 'finance', label: '财务分析', component: Finance, perm: 'finance:view' },
  { name: 'receivables', label: '应收与对账', component: Receivables, perm: 'finance:view' },
  { name: 'payables', label: '应付与付款', component: Payables, perm: 'payable:view' },
  { name: 'reconciliation', label: '对账总览', component: Reconciliation, perm: 'finance:view' },
  { name: 'invoices', label: '发票管理', component: Invoices, perm: 'invoice:view' },
  { name: 'three-way-match', label: '发票三单匹配', component: ThreeWayMatch, perm: 'invoice:view' },
  { name: 'ledger', label: '总账与报表', component: Ledger, perm: 'ledger:view' },
  { name: 'tax-report', label: '税务报表', component: TaxReport, perm: 'finance:view' },
  {
    name: 'bank-reconciliation',
    label: '银行对账',
    component: BankReconciliation,
    permsAny: ['bank:view', 'finance:view'],
  },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="finance" />
</template>
