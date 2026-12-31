<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import Users from './Users.vue'
import AccessControl from './AccessControl.vue'
import DataScope from './DataScope.vue'
import AuditLogs from './AuditLogs.vue'
import SystemSettings from './SystemSettings.vue'
import Automation from './Automation.vue'
import DataExchange from './DataExchange.vue'
import Backup from './Backup.vue'
import SetupCenter from './SetupCenter.vue'
import ApprovalSettings from './ApprovalSettings.vue'
import EnterpriseOnboarding from './EnterpriseOnboarding.vue'

const onboardingPerms = [
  'onboarding:view',
  'onboarding:import',
  'onboarding:inventory',
  'onboarding:history',
  'onboarding:finance',
  'onboarding:review',
  'onboarding:activate',
  'onboarding:rollback',
]

const tabs = [
  { name: 'users', label: '用户管理', component: Users, perm: 'user:manage' },
  { name: 'access-control', label: '角色权限', component: AccessControl, perm: 'user:manage' },
  { name: 'data-scope', label: '数据范围', component: DataScope, perm: 'user:manage' },
  { name: 'audit-logs', label: '审计日志', component: AuditLogs, perm: 'audit:view' },
  { name: 'system-settings', label: '系统配置', component: SystemSettings, permsAny: ['notify:manage', 'api:manage'] },
  { name: 'automation', label: '自动化管理', component: Automation, permsAny: ['automation:view', 'automation:manage'] },
  { name: 'data-exchange', label: '数据交换', component: DataExchange, perm: 'finance:view' },
  {
    name: 'approval-settings',
    label: '审批与信用',
    component: ApprovalSettings,
    permsAny: ['approval:manage', 'credit:manage'],
  },
  { name: 'backup', label: '备份与恢复', component: Backup, perm: 'user:manage' },
  { name: 'setup-center', label: '初始化向导', component: SetupCenter, perm: 'user:manage' },
  {
    name: 'enterprise-onboarding',
    label: '初始化与数据迁移',
    component: EnterpriseOnboarding,
    permsAny: onboardingPerms,
  },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="system" />
</template>
