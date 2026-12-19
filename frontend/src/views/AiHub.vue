<script setup>
import BusinessCenterTabs from './BusinessCenterTabs.vue'
import AiCenter from './AiCenter.vue'
import AiAssistant from './AiAssistant.vue'
import AutonomousWorkCenter from './AutonomousWorkCenter.vue'
import AiModelCenter from './AiModelCenter.vue'
import RiskRadar from './RiskRadar.vue'
import Automation from './Automation.vue'
import DocumentImport from './DocumentImport.vue'

const tabs = [
  { name: 'insights', label: 'AI 经营分析', component: AiCenter, perm: 'ai:insight' },
  { name: 'assistant', label: 'AI 助手', component: AiAssistant, perm: 'ai:assist' },
  { name: 'work', label: 'AI 自动工作', component: AutonomousWorkCenter, perm: 'autonomous:view' },
  { name: 'models', label: 'AI 模型中心', component: AiModelCenter, perm: 'ai:model:view' },
  { name: 'risk', label: '风险预警', component: RiskRadar, perm: 'dashboard:view' },
  { name: 'automations', label: '自动化规则', component: Automation, perm: 'automation:view' },
  { name: 'document-import', label: '智能文档导入', component: DocumentImport, perm: 'document:view' },
]
</script>

<template>
  <BusinessCenterTabs :tabs="tabs" workbench-key="ai" />
</template>
