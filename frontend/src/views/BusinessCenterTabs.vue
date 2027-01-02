<script setup>
import { computed, nextTick, onActivated, onDeactivated, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import PageHeader from '../components/PageHeader.vue'
import CenterWorkbench from '../components/CenterWorkbench.vue'
import CenterQuickSearch from '../components/CenterQuickSearch.vue'
import GlobalDocumentImportButton from '../components/GlobalDocumentImportButton.vue'
import { centerDocImportContext } from '../utils/documentImportContext'
import { CENTER_TAB_CACHE_LIMIT, useCenterTabCache } from '../components/center/useCenterTabCache'
import { filterCenterItemsByPermissions, filterTabsByPermissions } from '../utils/centerPermissions'

const props = defineProps({
  tabs: { type: Array, required: true },
  workbenchKey: { type: String, default: '' },
  // 中心默认展示的主业务标签（如销售订单/采购订单）；无权限或未指定时退回第一个可用标签
  defaultTab: { type: String, default: '' },
})

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

// 业务中心上下文入口：按 workbenchKey 预选 registry 中真实存在的业务类型，
// 是否可用（权限/支持情况）由按钮读取后端 /document-import/status 后决定。
const docContext = computed(() => centerDocImportContext(props.workbenchKey))

// 每个内部标签独立声明 perm / permsAny；统一口径过滤，空组/空中心不占位。
const availableTabs = computed(() => filterTabsByPermissions(props.tabs, userStore, props.workbenchKey))

const fallbackTabName = computed(() => {
  if (props.defaultTab && availableTabs.value.some((tab) => tab.name === props.defaultTab)) {
    return props.defaultTab
  }
  return availableTabs.value[0]?.name || ''
})

function resolveTab(value) {
  const name = String(value || '')
  return availableTabs.value.some((tab) => tab.name === name)
    ? name
    : fallbackTabName.value
}

// 这个组件实例只属于挂载时的中心路由。KeepAlive 停用期间全局 route 会指向别的页面，
// 因此不能直接用 route.query.tab 作为响应式来源，否则停用中的中心会被别的页面带着切标签／改 URL。
const ownRouteName = route.name
const activeName = ref(resolveTab(route.query.tab))

const active = computed({
  get: () => activeName.value,
  set: (value) => {
    if (!availableTabs.value.some((tab) => tab.name === value)) return
    activeName.value = value
    // 点击切换时立即同步 LRU 顺序，保证本次渲染里激活标签与缓存顺序一致
    touch(value)
    // URL 同步统一走 scheduleNormalizeTabUrl（串行、去重、始终读取最新 activeName），
    // 避免连续快速切标签时较早的 replace 晚到把激活标签回退到上一个标签。
    scheduleNormalizeTabUrl()
  },
})

const activeTab = computed(() => availableTabs.value.find((item) => item.name === activeName.value) || null)

// 有限 KeepAlive：只缓存最近访问的 5 个标签实例；切回已缓存标签不再重新挂载、重复拉取。
const cachePrefix = computed(() => props.workbenchKey || String(route.name || 'center'))
const {
  visited,
  cacheInclude,
  wrapperFor,
  resetCache,
  touch,
} = useCenterTabCache({
  prefix: cachePrefix.value,
  active,
  availableTabs,
})
const activeWrapper = computed(() => (activeTab.value ? wrapperFor(activeTab.value) : null))

// 同一中心内切标签时复用同一个 .content 滚动容器，需要按标签记住滚动位置，
// 否则离场标签会把容器滚动位置带给下一个标签。
const cacheEpoch = ref(0)
const stageEl = ref(null)
const scrollPositions = new Map()
let scrollContainer = null

function contentScroller() {
  if (!scrollContainer || !scrollContainer.isConnected) {
    scrollContainer = stageEl.value?.closest('.content') || null
  }
  return scrollContainer
}

function rememberScroll(name) {
  if (!name) return
  const container = contentScroller()
  if (container) scrollPositions.set(name, container.scrollTop)
}

function restoreScroll(name) {
  const container = contentScroller()
  if (container && name && scrollPositions.has(name)) {
    container.scrollTop = scrollPositions.get(name)
  }
}

watch(
  activeName,
  async (next, prev) => {
    rememberScroll(prev)
    await nextTick()
    restoreScroll(next)
  },
  { flush: 'pre' },
)
watch(visited, (list) => {
  for (const key of [...scrollPositions.keys()]) {
    if (!list.includes(key)) scrollPositions.delete(key)
  }
})
onActivated(async () => {
  syncTabFromRoute()
  await nextTick()
  restoreScroll(activeName.value)
})
onDeactivated(() => {
  rememberScroll(activeName.value)
})

// 切换账号时丢弃上一个账号的缓存实例（防止数据跨账号残留），再登记当前标签。
watch(
  () => userStore.user?.id,
  () => {
    scrollPositions.clear()
    resetCache()
    cacheEpoch.value += 1
    if (activeName.value) touch(activeName.value)
  },
)

// 同步地址栏与权限变化：
// - 仅在当前路由确实是本中心时读取 route.query.tab，停用期间忽略全局 route 的变更；
// - 合法 requested 必须被采纳（外部链接、redirect、地址栏 hash 变化都要切到对应标签）；
// - 地址里的 tab 不可用（无权限 / 标签已下线）时才归一到第一个可用标签并回写 URL。
function syncTabFromRoute() {
  const tabs = availableTabs.value
  if (!tabs.length) {
    activeName.value = ''
    return
  }
  if (!tabs.some((tab) => tab.name === activeName.value)) activeName.value = fallbackTabName.value
  if (route.name !== ownRouteName) return
  const requested = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (requested) {
    if (tabs.some((tab) => tab.name === requested)) {
      if (requested !== activeName.value) {
        activeName.value = requested
        touch(requested)
      }
      return
    }
    scheduleNormalizeTabUrl()
    return
  }
  // 没有指定 tab 时优先展示中心主业务标签（defaultTab），否则退回第一个可用标签。
  if (activeName.value !== fallbackTabName.value) activeName.value = fallbackTabName.value
}

let normalizePending = false
function scheduleNormalizeTabUrl() {
  if (normalizePending) return
  normalizePending = true
  nextTick(async () => {
    try {
      const name = activeName.value
      if (!name || route.name !== ownRouteName || route.query.tab === name) return
      await router.replace({ query: { ...route.query, tab: name } }).catch(() => {})
    } finally {
      normalizePending = false
      // 导航期间用户又切了标签：继续把地址栏校正到最新标签
      if (route.name === ownRouteName && activeName.value && route.query.tab !== activeName.value) {
        scheduleNormalizeTabUrl()
      }
    }
  })
}

watch([() => route.name, () => route.query.tab, availableTabs], syncTabFromRoute, {
  immediate: true,
  flush: 'post',
})

// 权限收回/菜单变化可能把 activeName 归一为另一个仍可用标签；URL 归一
// 与 syncTabFromRoute 共用同一个去重调度，避免两个 replace 相互取消。
watch(
  activeName,
  scheduleNormalizeTabUrl,
  { flush: 'post' },
)

const activeActions = computed(() => {
  const tab = availableTabs.value.find((item) => item.name === active.value)
  return filterCenterItemsByPermissions(tab?.actions || [], userStore)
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
      </template>
      <template #primary>
        <el-button
          v-if="activeActions[0]"
          type="primary"
          @click="runAction(activeActions[0])"
        >
          {{ activeActions[0].label }}
        </el-button>
      </template>
      <template #secondary>
        <el-button
          v-for="action in activeActions.slice(1)"
          :key="action.label"
          @click="runAction(action)"
        >
          {{ action.label }}
        </el-button>
      </template>
    </PageHeader>
    <CenterWorkbench v-if="workbenchKey && availableTabs.length" :center-key="workbenchKey" />
    <el-empty
      v-if="availableTabs.length === 0"
      data-testid="center-no-accessible-tabs"
      description="当前账号没有可访问的业务页面，请联系管理员授权"
    />
    <template v-else>
      <el-tabs v-model="active" class="center-tabs">
        <el-tab-pane v-for="tab in availableTabs" :key="tab.name" :label="tab.label" :name="tab.name" />
      </el-tabs>
      <p
        v-if="availableTabs.length > CENTER_TAB_CACHE_LIMIT"
        class="center-cache-hint"
        aria-live="polite"
        data-testid="center-cache-hint"
      >
        最近访问的 {{ CENTER_TAB_CACHE_LIMIT }} 个标签会保留筛选与填写状态（已缓存 {{ visited.length }}/{{ CENTER_TAB_CACHE_LIMIT }}）；更早的标签重新进入时会重置。
      </p>
      <div
        ref="stageEl"
        class="center-tab-stage"
        :data-active-tab="active"
        :data-cached-tabs="visited.join(',')"
        :data-cache-limit="CENTER_TAB_CACHE_LIMIT"
      >
        <KeepAlive :include="cacheInclude" :max="CENTER_TAB_CACHE_LIMIT">
          <component :is="activeWrapper" v-if="activeWrapper" :key="`${active}:${cacheEpoch}`" />
        </KeepAlive>
      </div>
    </template>
  </div>
</template>

<style scoped>
.business-center { padding: 0 4px; }
.center-tabs :deep(> .el-tabs__content) { overflow: visible; }
.center-tab-stage { min-width: 0; }
.business-center :deep(.header-actions-primary:empty),
.business-center :deep(.header-actions-secondary:empty),
.business-center :deep(.header-actions-more:empty) { display: none; }
.center-cache-hint {
  margin: 0 0 8px;
  color: var(--erp-text-tertiary);
  font-size: 12px;
  line-height: 1.5;
}
</style>
