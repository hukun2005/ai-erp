<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import PageHeader from '../components/PageHeader.vue'
import CenterWorkbench from '../components/CenterWorkbench.vue'
import CenterQuickSearch from '../components/CenterQuickSearch.vue'
import GlobalDocumentImportButton from '../components/GlobalDocumentImportButton.vue'
import { centerDocImportContext } from '../utils/documentImportContext'

const props = defineProps({
  tabs: { type: Array, required: true },
  workbenchKey: { type: String, default: '' },
})

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

// 业务中心上下文入口：按 workbenchKey 预选 registry 中真实存在的业务类型，
// 是否可用（权限/支持情况）由按钮读取后端 /document-import/status 后决定。
const docContext = computed(() => centerDocImportContext(props.workbenchKey))

const availableTabs = computed(() =>
  props.tabs.filter((tab) => {
    if (tab.perm && !userStore.hasPerm(tab.perm)) return false
    if (tab.permsAny?.length && !userStore.hasAnyPerm(tab.permsAny)) return false
    return true
  }),
)

function resolveTab(value) {
  const name = String(value || '')
  return availableTabs.value.some((tab) => tab.name === name)
    ? name
    : availableTabs.value[0]?.name || ''
}

const active = computed({
  get: () => resolveTab(route.query.tab),
  set: (value) => {
    if (route.query.tab !== value) {
      router.replace({ query: { ...route.query, tab: value } })
    }
  },
})

const activeActions = computed(() => {
  const tab = availableTabs.value.find((item) => item.name === active.value)
  return (tab?.actions || []).filter((action) => {
    if (action.perm && !userStore.hasPerm(action.perm)) return false
    if (action.permsAny?.length && !userStore.hasAnyPerm(action.permsAny)) return false
    return true
  })
})

const centerTitle = computed(() => route.meta.title || '业务中心')
const centerDescription = computed(() => route.meta.desc || '统一处理相关业务任务')

function runAction(action) {
  router.push({ path: action.to, query: action.query || {} })
}
</script>

<template>
  <div class="business-center">
    <PageHeader :title="centerTitle" :description="centerDescription">
      <template #actions>
        <GlobalDocumentImportButton
          v-if="docContext"
          :module="docContext.module"
          :doc-type="docContext.docType"
          :center="docContext.center"
          :source="docContext.source"
          :note-modules="docContext.noteModules"
          :data-doc-center="workbenchKey"
        />
        <CenterQuickSearch />
        <el-button
          v-for="action in activeActions"
          :key="action.label"
          type="primary"
          plain
          @click="runAction(action)"
        >
          {{ action.label }}
        </el-button>
      </template>
    </PageHeader>
    <CenterWorkbench v-if="workbenchKey" :center-key="workbenchKey" />
    <el-empty v-if="availableTabs.length === 0" description="当前账号没有可访问的业务页面" />
    <el-tabs v-else v-model="active" class="center-tabs">
      <el-tab-pane v-for="tab in availableTabs" :key="tab.name" :label="tab.label" :name="tab.name">
        <component :is="tab.component" v-if="active === tab.name" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.business-center { padding: 0 4px; }
.center-tabs :deep(> .el-tabs__content) { overflow: visible; }
</style>
