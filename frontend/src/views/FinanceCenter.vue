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
  { name: 'finance', label: '财务分析', component: Finance, permsAny: ['finance:view', 'finance:manage', 'period:manage'] },
  { name: 'receivables', label: '应收与对账', component: Receivables, permsAny: ['finance:view', 'finance:manage'] },
  { name: 'payables', label: '应付与付款', component: Payables, permsAny: ['payable:view', 'payable:manage', 'payable:approve'] },
  { name: 'reconciliation', label: '对账总览', component: Reconciliation, permsAny: ['finance:view', 'finance:manage'] },
  { name: 'invoices', label: '发票管理', component: Invoices, permsAny: ['invoice:view', 'invoice:manage'] },
  { name: 'three-way-match', label: '发票三单匹配', component: ThreeWayMatch, permsAny: ['invoice:view', 'invoice:manage'] },
  { name: 'ledger', label: '总账与报表', component: Ledger, permsAny: ['ledger:view', 'ledger:manage'] },
  { name: 'tax-report', label: '税务报表', component: TaxReport, permsAny: ['finance:view', 'finance:manage'] },
  {
    name: 'bank-reconciliation',
    label: '银行对账',
    component: BankReconciliation,
    permsAny: ['bank:view', 'bank:manage', 'finance:view'],
  },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="finance" />
</template>
