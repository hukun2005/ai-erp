<script setup>
/**
 * 统一业务创建中心（自包含）：顶栏唯一「新建」触发按钮 + 统一创建对话框。
 *
 * - 动作清单与手动/导入可用性全部来自 `GET /api/creation-center/actions`（后端按当前账号
 *   最终有效权限计算）；前端不复制权限键，也不把无权动作渲染到列表或搜索结果里。
 * - 手动新建：router.push 到现有业务页面/query（现有页面通过 `?new=1` 打开原表单）。
 * - 智能文档导入：复用全局 `erp:document-import-open` 事件（GlobalDocumentImportDrawer），
 *   带上 module/docType/center/context，实际支持情况以后端 registry 为准。
 * - 本地偏好（最近使用、常用置顶、上次创建方式）按 user_id 隔离保存于 localStorage，
 *   不保存业务数据；切换账号立即清空界面上的上一账号动作。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { creationCenterApi } from '../../api'
import { useUserStore } from '../../stores/user'
import { canAccessLocation, isMenuUsable } from '../../utils/centerPermissions'
import { openDocumentImport } from '../../utils/documentImportContext'
import {
  CREATION_CENTER_OPEN_EVENT,
  groupCreationActions,
  matchesCreationQuery,
  preferredActionKeys,
  preferredCreationMode,
  readCreationCenterPrefs,
  rememberCreationCenterUse,
  toggleCreationCenterFavorite,
} from '../../utils/creationCenter'

const router = useRouter()
const userStore = useUserStore()

const actions = ref([])
const loaded = ref(false)
const loading = ref(false)
const loadError = ref('')
const open = ref(false)
const keyword = ref('')
const selectedKey = ref('')
const expanded = ref(false)
const searchInput = ref(null)
const prefs = ref(readCreationCenterPrefs(userStore.user))

let requestSeq = 0
let importTimer = null

function errorMessage(error) {
  return error?.response?.data?.detail || error?.message || '无法读取创建中心可用动作'
}

function refreshPrefs() {
  prefs.value = readCreationCenterPrefs(userStore.user)
}

// 菜单快照必须就绪（后端 /auth/menus 成功返回且属于当前账号）才展示入口；失败关闭。
const menuReady = computed(() => isMenuUsable(userStore))
// 导入抽屉必须经当前账号后端菜单白名单里的智能文档导入入口访问（与 MainLayout 顶栏导入按钮同口径）；
// 空菜单快照（menu: [] 但 menuUsable=true）会在这里 fail-closed，不会仅凭 DB 权限继续显示入口。
const canUseImportEntry = computed(() => canAccessLocation(userStore, '/document-import'))

/**
 * 后端接口已按最终有效权限过滤；这里只做同一账号菜单快照的二次防抖：
 * 手动动作要求目标页面在当前账号菜单快照内可访问；导入动作要求菜单快照可用。
 */
const effectiveActions = computed(() => {
  if (!menuReady.value) return []
  return actions.value.filter((action) => {
    if (action.manual_allowed && canAccessLocation(userStore, action.manualRoute)) return true
    return Boolean(action.import_allowed) && canUseImportEntry.value
  })
})

const triggerVisible = computed(() => menuReady.value && effectiveActions.value.length > 0)

const filteredActions = computed(() =>
  effectiveActions.value.filter((action) => matchesCreationQuery(action, keyword.value)),
)

const detailAction = computed(
  () =>
    filteredActions.value.find((action) => action.key === selectedKey.value) ||
    filteredActions.value[0] ||
    null,
)

const preferredActions = computed(() => {
  const byKey = new Map(effectiveActions.value.map((action) => [action.key, action]))
  return preferredActionKeys(effectiveActions.value, prefs.value)
    .map((key) => byKey.get(key))
    .filter(Boolean)
})

const restActions = computed(() => {
  const used = new Set(preferredActions.value.map((action) => action.key))
  return effectiveActions.value.filter((action) => !used.has(action.key))
})

const groupedFiltered = computed(() => groupCreationActions(filteredActions.value))
const groupedRest = computed(() => groupCreationActions(restActions.value))
const restCount = computed(() => restActions.value.length)
const showCollapsedHint = computed(
  () => !keyword.value.trim() && preferredActions.value.length > 0 && restCount.value > 0 && !expanded.value,
)

/**
 * 列表统一数据模型：搜索结果 / 常用与最近 / 普通分组共用同一套列表项模板，
 * 不再维护三份重复模板。仅改变展示结构，权限计算、偏好、搜索与导入上下文保持不变。
 */
const displaySections = computed(() => {
  if (keyword.value.trim()) {
    return groupedFiltered.value.map((section) => ({
      key: `search-${section.name}`,
      name: section.name,
      items: section.items,
      expandRest: false,
    }))
  }
  const sections = []
  if (preferredActions.value.length) {
    sections.push({
      key: 'preferred',
      name: '常用与最近',
      items: preferredActions.value,
      expandRest: showCollapsedHint.value,
    })
  }
  if (!showCollapsedHint.value) {
    for (const section of groupedRest.value) {
      sections.push({
        key: `rest-${section.name}`,
        name: section.name,
        items: section.items,
        expandRest: false,
      })
    }
  }
  return sections
})

const preferredMode = computed(() => preferredCreationMode(detailAction.value, prefs.value))
const modeOrder = computed(() =>
  preferredMode.value === 'import' ? ['import', 'manual'] : ['manual', 'import'],
)

function isFavorite(key) {
  return (prefs.value.favorites || []).includes(key)
}

function ensureSelection() {
  const rows = effectiveActions.value
  if (!rows.length) {
    selectedKey.value = ''
    return
  }
  if (rows.some((action) => action.key === selectedKey.value)) return
  const last = prefs.value.lastActionKey
  selectedKey.value = rows.some((action) => action.key === last) ? last : rows[0].key
}

async function loadActions({ silent = false } = {}) {
  const token = userStore.token
  const userId = userStore.user?.id
  const seq = ++requestSeq
  if (!token || userId === null || userId === undefined) {
    actions.value = []
    loaded.value = false
    loadError.value = ''
    loading.value = false
    return
  }
  if (!silent) loading.value = true
  try {
    const data = await creationCenterApi.actions()
    if (seq !== requestSeq || token !== userStore.token || userId !== userStore.user?.id) return
    actions.value = Array.isArray(data?.actions) ? data.actions : []
    loaded.value = true
    loadError.value = ''
    ensureSelection()
  } catch (error) {
    if (seq !== requestSeq || token !== userStore.token || userId !== userStore.user?.id) return
    loadError.value = errorMessage(error)
    // 权限/网络异常时失败关闭：清空旧动作，避免把上一账号或已回收权限继续展示。
    actions.value = []
    loaded.value = false
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function resetForAccount() {
  requestSeq += 1
  actions.value = []
  loaded.value = false
  loadError.value = ''
  loading.value = false
  selectedKey.value = ''
  keyword.value = ''
  expanded.value = false
  refreshPrefs()
}

async function openCenter() {
  if (!triggerVisible.value) return
  refreshPrefs()
  keyword.value = ''
  expanded.value = false
  open.value = true
  ensureSelection()
  await loadActions({ silent: true })
  if (!effectiveActions.value.length) {
    open.value = false
    return
  }
  ensureSelection()
  await nextTick()
  searchInput.value?.focus?.()
}

function _closeCenter() {
  open.value = false
}

function selectAction(action) {
  if (!action) return
  selectedKey.value = action.key
}

function onSearchEnter() {
  if (detailAction.value) selectedKey.value = detailAction.value.key
}

function toggleFavorite(key) {
  prefs.value = toggleCreationCenterFavorite(userStore.user, key)
}

function manualTarget(action) {
  const query = { ...(action.query || {}) }
  if (!query.new) query.new = '1'
  return { path: action.manualRoute, query }
}

async function runManual() {
  const action = detailAction.value
  if (!action?.manual_allowed) return
  prefs.value = rememberCreationCenterUse(userStore.user, action.key, 'manual')
  open.value = false
  try {
    await router.push(manualTarget(action))
  } catch (error) {
    ElMessage.error(error?.message || '无法打开新建页面')
  }
}

function openImportDrawer(action) {
  openDocumentImport({
    module: action.importModuleDocType,
    docType: action.importModuleDocType,
    center: action.center,
    label: action.label,
    source: 'creation-center',
  })
}

async function runImport() {
  const action = detailAction.value
  if (!action?.import_allowed) return
  prefs.value = rememberCreationCenterUse(userStore.user, action.key, 'import')
  open.value = false
  // 等创建弹窗关闭后再打开全局导入抽屉，保证后打开的 Element Plus 浮层位于最上层。
  await nextTick()
  if (importTimer) clearTimeout(importTimer)
  importTimer = setTimeout(() => {
    importTimer = null
    openImportDrawer(action)
  }, 220)
}

function onPermChanged() {
  refreshPrefs()
  loadActions({ silent: true })
}

let lastFocusLoad = 0
function onFocus() {
  if (!userStore.token) return
  // 窗口焦点短时间反复触发时避免重复请求动作清单（权限变更走 erp-perm-changed 立即刷新）
  const now = Date.now()
  if (now - lastFocusLoad < 10000) return
  lastFocusLoad = now
  loadActions({ silent: true })
}

// 业务中心页/页头按钮的轻量集成入口：预选动作并打开创建中心（仍按后端动作清单过滤）。
function onOpenRequest(event) {
  if (!triggerVisible.value) return
  const key = String(event?.detail?.key || '')
  if (key) selectedKey.value = key
  openCenter()
}

watch(
  () => [userStore.token, userStore.user?.id],
  ([token, userId], previous) => {
    const previousToken = previous?.[0]
    const previousId = previous?.[1]
    if (token === previousToken && userId === previousId) return
    resetForAccount()
    if (token && userId !== null && userId !== undefined) loadActions()
  },
)

// 仅当有效权限集合或权限版本真正变化时刷新动作清单：
// 每次导航 /auth/menus 都会替换 user 对象引用，直接 watch 数组会导致重复请求。
watch(
  () => `${userStore.user?.permissions?.join(',') || ''}|${userStore.permVersion}`,
  () => {
    if (userStore.token) loadActions({ silent: true })
  },
)

watch(
  () => [userStore.menuUsable, userStore.menuStatus],
  () => {
    if (userStore.token && menuReady.value && !loaded.value) loadActions({ silent: true })
  },
)

watch(open, (value) => {
  if (value) refreshPrefs()
})

onMounted(() => {
  refreshPrefs()
  window.addEventListener('erp-perm-changed', onPermChanged)
  window.addEventListener('focus', onFocus)
  window.addEventListener(CREATION_CENTER_OPEN_EVENT, onOpenRequest)
  if (userStore.token) loadActions()
})

onBeforeUnmount(() => {
  window.removeEventListener('erp-perm-changed', onPermChanged)
  window.removeEventListener('focus', onFocus)
  window.removeEventListener(CREATION_CENTER_OPEN_EVENT, onOpenRequest)
  if (importTimer) clearTimeout(importTimer)
})
</script>

<template>
  <button
    v-if="triggerVisible"
    type="button"
    class="creation-trigger"
    aria-label="新建"
    title="新建：手动新建或智能文档导入"
    aria-haspopup="dialog"
    :aria-expanded="open"
    data-testid="creation-center-trigger"
    @click="openCenter"
  >
    <el-icon><Plus /></el-icon>
    <span class="creation-trigger-label">新建</span>
  </button>

  <el-dialog
    v-model="open"
    class="creation-center-dialog"
    data-testid="creation-center-dialog"
    width="min(1060px, 95vw)"
    top="5vh"
    append-to-body
    :close-on-click-modal="true"
  >
    <template #header>
      <div class="creation-dialog-title">
        <span class="creation-dialog-mark"><el-icon><Plus /></el-icon></span>
        <div>
          <h2>新建</h2>
          <p>选择业务类型，再选择手动新建或智能文档导入。仅展示当前账号最终有效权限可用的入口。</p>
        </div>
      </div>
    </template>

    <div class="creation-center" data-testid="creation-center">
      <div class="creation-search-row">
        <el-input
          ref="searchInput"
          v-model="keyword"
          data-testid="creation-center-search"
          placeholder="搜索业务类型，或输入“智能文档导入”"
          clearable
          size="large"
          aria-label="搜索业务类型或智能文档导入"
          @keydown.enter.prevent="onSearchEnter"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <span class="creation-count" data-testid="creation-center-count">
          {{ keyword.trim() ? `匹配 ${filteredActions.length} 项` : `可用 ${effectiveActions.length} 项` }}
        </span>
      </div>

      <div class="creation-body">
        <div class="creation-list" role="listbox" aria-label="可创建的业务类型" data-testid="creation-center-list">
          <div v-if="!filteredActions.length" class="creation-empty" data-testid="creation-center-empty">
            <el-icon class="creation-empty-icon"><Search /></el-icon>
            <p>没有匹配的业务类型</p>
            <span>可尝试搜索“销售订单”“入库单”或“智能文档导入”</span>
          </div>

          <template v-else>
            <section v-for="section in displaySections" :key="section.key" class="creation-group">
              <h3 class="creation-group-title">
                {{ section.name }} <span class="creation-group-count">{{ section.items.length }}</span>
              </h3>
              <div v-for="item in section.items" :key="item.key" class="creation-item-row">
                <button
                  type="button"
                  role="option"
                  class="creation-item"
                  :class="{ selected: detailAction?.key === item.key }"
                  :aria-selected="detailAction?.key === item.key"
                  :data-testid="`creation-action-${item.key}`"
                  :data-action-key="item.key"
                  @click="selectAction(item)"
                >
                  <el-icon class="creation-item-icon"><component :is="item.icon" /></el-icon>
                  <span class="creation-item-main">
                    <span class="creation-item-label">{{ item.label }}</span>
                    <span class="creation-item-sub">{{ item.center }} · {{ item.group }}</span>
                  </span>
                  <span class="creation-item-tags">
                    <span v-if="isFavorite(item.key)" class="mini-tag pin">置顶</span>
                    <span v-if="item.manual_allowed" class="mini-tag manual">手动</span>
                    <span v-if="item.import_allowed" class="mini-tag import">导入</span>
                  </span>
                </button>
                <button
                  type="button"
                  class="creation-fav-btn"
                  :class="{ active: isFavorite(item.key) }"
                  :aria-label="isFavorite(item.key) ? `取消置顶 ${item.label}` : `置顶 ${item.label}`"
                  :title="isFavorite(item.key) ? '取消置顶' : '置顶为常用'"
                  :data-testid="`creation-favorite-${item.key}`"
                  @click="toggleFavorite(item.key)"
                >
                  <el-icon><StarFilled v-if="isFavorite(item.key)" /><Star v-else /></el-icon>
                </button>
              </div>
              <button
                v-if="section.expandRest"
                type="button"
                class="creation-expand"
                data-testid="creation-center-expand"
                @click="expanded = true"
              >
                <span>展开全部业务类型（还有 {{ restCount }} 项）</span>
                <el-icon><ArrowDown /></el-icon>
              </button>
            </section>
          </template>
        </div>

        <aside class="creation-detail" data-testid="creation-center-detail" aria-live="polite">
          <template v-if="detailAction">
            <div class="detail-head">
              <el-icon class="detail-icon"><component :is="detailAction.icon" /></el-icon>
              <div class="detail-head-text">
                <h3 :data-testid="'creation-detail-label'">{{ detailAction.label }}</h3>
                <p>{{ detailAction.description }}</p>
              </div>
            </div>
            <div class="detail-meta">
              <span class="meta-pill">{{ detailAction.center }}</span>
              <span v-if="detailAction.requiresApproval" class="meta-pill approval">需审批</span>
              <span v-if="detailAction.requiresConfirm" class="meta-pill confirm">需确认 / 过账</span>
              <span v-if="detailAction.draftSupported" class="meta-pill">支持草稿</span>
            </div>

            <div class="detail-modes">
              <template v-for="mode in modeOrder" :key="mode">
                <div
                  v-if="mode === 'manual'"
                  class="mode-card"
                  :class="{ unavailable: !detailAction.manual_allowed, preferred: preferredMode === 'manual' }"
                  data-testid="creation-manual-card"
                >
                  <div class="mode-card-head">
                    <span class="mode-step">A</span>
                    <div class="mode-card-text">
                      <h4>手动新建</h4>
                      <p>进入现有业务表单，保留原字段校验与业务流程</p>
                    </div>
                    <span v-if="preferredMode === 'manual'" class="preferred-tag">上次使用</span>
                  </div>
                  <el-button
                    v-if="detailAction.manual_allowed"
                    type="primary"
                    size="large"
                    data-testid="creation-manual-submit"
                    @click="runManual"
                  >
                    手动新建{{ detailAction.label }}
                  </el-button>
                  <template v-else>
                    <el-button type="primary" size="large" disabled data-testid="creation-manual-unavailable">
                      手动新建不可用
                    </el-button>
                    <p class="mode-reason" data-testid="creation-manual-reason">
                      {{ detailAction.manual_denied_reason || '当前账号暂不可手动新建该业务' }}
                    </p>
                  </template>
                </div>

                <div
                  v-else
                  class="mode-card import"
                  :class="{ unavailable: !detailAction.import_allowed, preferred: preferredMode === 'import' }"
                  data-testid="creation-import-card"
                >
                  <div class="mode-card-head">
                    <span class="mode-step">B</span>
                    <div class="mode-card-text">
                      <h4>智能文档导入</h4>
                      <p>上传 Excel / Word / CSV，识别、校验后再确认写入 ERP</p>
                    </div>
                    <span v-if="preferredMode === 'import'" class="preferred-tag">上次使用</span>
                  </div>
                  <el-button
                    v-if="detailAction.import_allowed"
                    class="mode-submit import-submit"
                    size="large"
                    data-testid="creation-import-submit"
                    @click="runImport"
                  >
                    智能文档导入
                  </el-button>
                  <template v-else>
                    <el-button class="mode-submit import-submit" size="large" disabled data-testid="creation-import-unavailable">
                      智能文档导入不可用
                    </el-button>
                    <p class="mode-reason" data-testid="creation-import-reason">
                      {{ detailAction.import_denied_reason || '当前账号暂不可用智能文档导入该业务' }}
                    </p>
                    <p
                      v-if="detailAction.importSupported && detailAction.importPermission"
                      class="mode-perm"
                    >
                      导入所需权限：{{ detailAction.importPermission }}
                    </p>
                  </template>
                </div>
              </template>
            </div>

            <p class="detail-foot">
              手动新建与智能文档导入分别按最终有效权限计算；导入不会跳过原业务校验、审批与过账规则。
            </p>
          </template>
          <div v-else class="creation-empty">
            <p>请选择左侧的业务类型</p>
          </div>
        </aside>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.creation-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  gap: 5px;
  height: var(--erp-topbar-control-size);
  padding: 0 var(--erp-topbar-pill-padding-x);
  border: 1px solid transparent;
  border-radius: var(--erp-radius-md);
  background: var(--erp-primary);
  color: var(--erp-on-primary);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: var(--erp-font-weight-semibold);
  white-space: nowrap;
  cursor: pointer;
  box-shadow: 0 1px 2px var(--erp-primary-ring);
  transition: background var(--erp-transition), box-shadow var(--erp-transition);
}

.creation-trigger:hover {
  background: var(--erp-primary-hover);
  box-shadow: 0 4px 12px var(--erp-primary-ring);
}

.creation-trigger:active {
  background: var(--erp-primary-active);
}

.creation-trigger:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
}

.creation-trigger .el-icon {
  font-size: 14px;
}

.creation-dialog-title {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-right: 24px;
}

.creation-dialog-mark {
  width: 34px;
  height: 34px;
  border-radius: var(--erp-radius-md);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: var(--erp-primary-soft);
  color: var(--erp-primary);
  border: 1px solid var(--erp-primary-border);
  font-size: 17px;
}

.creation-dialog-title h2 {
  margin: 0;
  font-size: var(--erp-font-size-lg);
  line-height: 1.3;
  color: var(--erp-text-primary);
}

.creation-dialog-title p {
  margin: 2px 0 0;
  font-size: var(--erp-font-size-sm);
  line-height: 1.5;
  color: var(--erp-text-tertiary);
}

.creation-center {
  color: var(--erp-text-primary);
}

.creation-search-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.creation-search-row :deep(.el-input) {
  flex: 1;
  min-width: 0;
}

.creation-count {
  flex-shrink: 0;
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-tertiary);
  white-space: nowrap;
}

.creation-body {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(0, 0.92fr);
  gap: 12px;
  min-height: 320px;
}

.creation-list {
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  background: var(--erp-bg-subtle);
  padding: 6px;
  max-height: min(58vh, 540px);
  overflow-y: auto;
  overscroll-behavior: contain;
}

.creation-group + .creation-group {
  margin-top: 4px;
}

.creation-group-title {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 6px 8px 3px;
  font-size: var(--erp-font-size-xs);
  font-weight: var(--erp-font-weight-semibold);
  letter-spacing: 0.03em;
  color: var(--erp-text-tertiary);
}

.creation-group-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 16px;
  padding: 0 5px;
  border-radius: var(--erp-radius-pill);
  background: var(--erp-bg-hover);
  font-size: 10.5px;
  font-weight: var(--erp-font-weight-medium);
  color: var(--erp-text-tertiary);
}

.creation-item-row {
  display: flex;
  align-items: stretch;
  gap: 2px;
}

.creation-item {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: var(--erp-radius-md);
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background var(--erp-transition-fast), border-color var(--erp-transition-fast),
    box-shadow var(--erp-transition-fast);
}

.creation-item:hover {
  background: var(--erp-surface-hover);
}

.creation-item:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: -2px;
}

.creation-item.selected {
  background: var(--erp-surface-card);
  border-color: var(--erp-primary-border);
  box-shadow: inset 2px 0 0 var(--erp-primary), var(--erp-shadow-xs);
}

.creation-item-icon {
  width: 26px;
  height: 26px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--erp-radius-sm);
  background: var(--erp-primary-soft);
  color: var(--erp-primary);
  font-size: 14px;
}

.creation-item-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.creation-item-label {
  font-size: var(--erp-font-size-base);
  font-weight: var(--erp-font-weight-semibold);
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.creation-item-sub {
  font-size: var(--erp-font-size-xs);
  line-height: 1.35;
  color: var(--erp-text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.creation-item-tags {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
}

.mini-tag {
  display: inline-flex;
  align-items: center;
  height: 17px;
  padding: 0 5px;
  border-radius: 5px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}

.mini-tag.manual {
  background: var(--erp-primary-soft, #eff6ff);
  color: var(--erp-primary, #2563eb);
}

.mini-tag.import {
  background: var(--erp-success-soft, #f0fdf4);
  color: var(--erp-success, #15803d);
}

.mini-tag.pin {
  background: var(--erp-warning-soft, #fffbeb);
  color: var(--erp-warning, #b45309);
}

.creation-fav-btn {
  flex-shrink: 0;
  width: 26px;
  border: none;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-text-tertiary);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  opacity: 0.4;
  transition: opacity var(--erp-transition-fast), background var(--erp-transition-fast),
    color var(--erp-transition-fast);
}

.creation-item-row:hover .creation-fav-btn,
.creation-item-row:focus-within .creation-fav-btn {
  opacity: 0.85;
}

.creation-fav-btn:hover {
  background: var(--erp-surface-hover);
  color: var(--erp-warning);
  opacity: 1;
}

.creation-fav-btn.active {
  color: var(--erp-warning);
  opacity: 1;
}

.creation-fav-btn:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: -2px;
  opacity: 1;
}

.creation-expand {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: 8px;
  padding: 8px;
  border: 1px dashed var(--erp-border-strong, #cbd5e1);
  border-radius: 9px;
  background: transparent;
  color: var(--erp-text-secondary, #475569);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
}

.creation-expand:hover {
  background: var(--erp-surface-hover, #f1f5f9);
  color: var(--erp-primary, #2563eb);
}

.creation-expand:focus-visible {
  outline: 2px solid var(--erp-primary, #2563eb);
  outline-offset: 1px;
}

.creation-empty {
  min-height: 240px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 24px 12px;
  text-align: center;
  color: var(--erp-text-tertiary, #5b6779);
  font-size: 12.5px;
}

.creation-empty p {
  margin: 4px 0 0;
  font-size: 13px;
  font-weight: 500;
  color: var(--erp-text-primary, #0f172a);
}

.creation-empty span {
  font-size: 11.5px;
  color: var(--erp-text-tertiary, #5b6779);
}

.creation-empty-icon {
  font-size: 22px;
  color: var(--erp-text-disabled, #94a3b8);
}

.creation-detail {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  background: var(--erp-surface-card);
  max-height: min(58vh, 540px);
  overflow-y: auto;
}

.detail-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.detail-icon {
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: var(--erp-primary-soft, #eff6ff);
  color: var(--erp-primary, #2563eb);
  font-size: 18px;
}

.detail-head-text {
  min-width: 0;
}

.detail-head-text h3 {
  margin: 0;
  font-size: var(--erp-font-size-lg);
  line-height: 1.35;
  color: var(--erp-text-primary);
}

.detail-head-text p {
  margin: 4px 0 0;
  font-size: var(--erp-font-size-sm);
  line-height: 1.55;
  color: var(--erp-text-secondary);
}

.detail-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.meta-pill {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 6px;
  background: var(--erp-bg-subtle, #f8fafc);
  border: 1px solid var(--erp-border-subtle, #eef2f7);
  color: var(--erp-text-secondary, #475569);
  font-size: 10.5px;
  white-space: nowrap;
}

.meta-pill.approval {
  background: var(--erp-warning-soft, #fffbeb);
  border-color: var(--erp-warning-border, #fde68a);
  color: var(--erp-warning, #b45309);
}

.meta-pill.confirm {
  background: var(--erp-info-soft, #ecfeff);
  border-color: var(--erp-info-border, #a5f3fc);
  color: var(--erp-info, #0e7490);
}

.detail-modes {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mode-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-surface-card);
}

.mode-card.import {
  background: var(--erp-success-soft);
  border-color: var(--erp-success-border);
}

.mode-card.preferred {
  box-shadow: 0 0 0 1px var(--erp-primary-border);
}

.mode-card.unavailable {
  background: var(--erp-bg-subtle);
  border-style: dashed;
}

.mode-card-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.mode-step {
  width: 20px;
  height: 20px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  background: var(--erp-surface-card, #fff);
  border: 1px solid var(--erp-border-base, #e2e8f0);
  font-size: 10.5px;
  font-weight: 700;
  color: var(--erp-text-secondary, #475569);
}

.mode-card-text {
  flex: 1;
  min-width: 0;
}

.mode-card-text h4 {
  margin: 0;
  font-size: 13px;
  line-height: 1.4;
  color: var(--erp-text-primary, #0f172a);
}

.mode-card-text p {
  margin: 2px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--erp-text-tertiary, #5b6779);
}

.preferred-tag {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 5px;
  background: var(--erp-primary-soft, #eff6ff);
  color: var(--erp-primary, #2563eb);
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}

.mode-card :deep(.el-button) {
  width: 100%;
  margin: 0;
}

/* 手动新建保持唯一实心主操作；智能文档导入为清晰的次级描边操作 */
.mode-card .import-submit.el-button {
  --el-button-bg-color: var(--erp-surface-card);
  --el-button-border-color: var(--erp-success-border);
  --el-button-text-color: var(--erp-success);
  --el-button-hover-bg-color: var(--erp-success-soft);
  --el-button-hover-border-color: var(--erp-success);
  --el-button-hover-text-color: var(--erp-success-hover);
  --el-button-active-bg-color: var(--erp-success-soft);
  --el-button-active-border-color: var(--erp-success);
  --el-button-active-text-color: var(--erp-success-hover);
  --el-button-disabled-bg-color: var(--erp-bg-subtle);
  --el-button-disabled-border-color: var(--erp-border-base);
  --el-button-disabled-text-color: var(--erp-text-disabled);
}

.mode-reason {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.55;
  color: var(--erp-warning, #b45309);
  word-break: break-word;
}

.mode-perm {
  margin: 0;
  font-size: 11px;
  line-height: 1.4;
  color: var(--erp-text-tertiary, #5b6779);
  word-break: break-all;
}

.detail-foot {
  margin: auto 0 0;
  padding-top: 4px;
  font-size: 11px;
  line-height: 1.55;
  color: var(--erp-text-tertiary, #5b6779);
}

/* 平板/窄桌面（<=860）：左右区域改为上下布局，避免业务列表与详情同时被挤压 */
@media (max-width: 860px) {
  .creation-body {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
    min-height: 0;
  }

  .creation-list {
    max-height: 34vh;
  }

  .creation-detail {
    max-height: none;
  }

  .creation-item-label {
    white-space: normal;
    overflow-wrap: anywhere;
  }
}

@media (max-width: 480px) {
  .creation-dialog-title p {
    display: none;
  }

  .creation-dialog-title {
    gap: 8px;
    padding-right: 16px;
  }

  .creation-search-row {
    gap: 6px;
  }

  .creation-list {
    max-height: 32vh;
  }

  .creation-detail {
    padding: 12px;
  }

  .detail-foot {
    margin-top: 4px;
  }
}

@media (max-width: 768px) {
  .creation-trigger {
    width: var(--erp-topbar-control-size, 34px);
    padding: 0;
  }

  .creation-trigger-label {
    display: none;
  }
}
</style>

<style>
.creation-center-dialog .el-dialog__header {
  padding: 16px 18px 10px;
  margin-right: 0;
}

.creation-center-dialog .el-dialog__body {
  padding: 4px 18px 16px;
  color: var(--erp-text-primary, #0f172a);
}

.creation-center-dialog .el-dialog__headerbtn {
  top: 12px;
  right: 12px;
}
</style>
