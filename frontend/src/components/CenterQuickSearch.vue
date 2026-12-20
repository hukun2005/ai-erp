<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { searchApi } from '../api'
import { useUserStore } from '../stores/user'
import { canAccessLocation } from '../utils/centerPermissions'

const router = useRouter()
const userStore = useUserStore()
const keyword = ref('')
const loading = ref(false)
const error = ref('')
const groups = ref([])
const open = ref(false)
let timer = null
let requestId = 0

const hasResults = computed(() => groups.value.length > 0)

async function runSearch() {
  const term = keyword.value.trim()
  if (!term) {
    groups.value = []
    error.value = ''
    open.value = false
    return
  }
  const current = ++requestId
  loading.value = true
  error.value = ''
  open.value = true
  const ownerId = userStore.user?.id
  try {
    const data = await searchApi.search(term)
    if (current !== requestId || ownerId !== userStore.user?.id || !userStore.token) return
    groups.value = data.groups || []
  } catch (err) {
    if (current !== requestId) return
    groups.value = []
    error.value = err?.response?.data?.detail || '搜索暂不可用'
  } finally {
    if (current === requestId) loading.value = false
  }
}

function scheduleSearch() {
  clearTimeout(timer)
  if (!keyword.value.trim()) {
    runSearch()
    return
  }
  timer = setTimeout(runSearch, 250)
}

function clear() {
  clearTimeout(timer)
  keyword.value = ''
  groups.value = []
  error.value = ''
  open.value = false
  loading.value = false
  requestId += 1
}

async function openItem(item) {
  // 后端结果已按权限过滤；再按最终菜单/路由复核一次，权限刚被撤销时不跳转到失效入口。
  if (!canAccessLocation(userStore, item.path)) {
    ElMessage.warning('当前账号无权访问该入口')
    clear()
    return
  }
  open.value = false
  await router.push({ path: item.path, query: item.query || {} })
  clear()
}

function onKeydown(event) {
  if (event.key === 'Escape') open.value = false
  if (event.key === 'Enter') {
    clearTimeout(timer)
    runSearch()
  }
}

onBeforeUnmount(() => {
  clearTimeout(timer)
  requestId += 1
})

// 切换账号 / 权限菜单刷新后，丢弃上一个账号或上一次权限口径的搜索结果。
watch(
  () => [userStore.user?.id, userStore.menu],
  () => {
    clear()
  },
)
</script>

<template>
  <div class="center-search" role="search">
    <el-input
      v-model="keyword"
      clearable
      placeholder="搜索单据号、客户、物料或批次"
      aria-label="快速搜索业务单据"
      @input="scheduleSearch"
      @focus="open = !!keyword.trim()"
      @keydown="onKeydown"
      @clear="clear"
    >
      <template #prefix>
        <el-icon><Search /></el-icon>
      </template>
    </el-input>
    <div v-if="open" class="search-popover" role="listbox" aria-label="搜索结果">
      <div v-if="loading" class="search-state">正在搜索…</div>
      <button v-else-if="error" type="button" class="search-state search-error" @click="runSearch">
        {{ error }}，点击重试
      </button>
      <div v-else-if="!hasResults" class="search-state">未找到当前账号有权查看的匹配项</div>
      <template v-else>
        <section v-for="group in groups" :key="group.key" class="search-group">
          <div class="search-group-title">{{ group.title }}</div>
          <button
            v-for="item in group.items"
            :key="`${group.key}-${item.id}`"
            type="button"
            class="search-result"
            @click="openItem(item)"
          >
            <strong>{{ item.title }}</strong>
            <span>{{ item.subtitle }}</span>
          </button>
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.center-search {
  position: relative;
  width: min(300px, 34vw);
}
.search-popover {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 40;
  width: min(420px, 88vw);
  max-height: 420px;
  overflow-y: auto;
  padding: 8px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-bg-canvas);
  box-shadow: var(--erp-shadow-md);
}
.search-state {
  display: block;
  width: 100%;
  padding: 12px;
  border: 0;
  background: transparent;
  color: var(--erp-text-tertiary);
  font-size: 13px;
  text-align: center;
}
.search-error {
  color: var(--erp-danger);
  cursor: pointer;
}
.search-group + .search-group {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--erp-border-subtle);
}
.search-group-title {
  padding: 2px 8px 4px;
  color: var(--erp-text-tertiary);
  font-size: 12px;
}
.search-result {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 7px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.search-result:hover {
  background: var(--erp-bg-hover);
}
.search-result strong {
  color: var(--erp-text-primary);
  font-size: 13px;
}
.search-result span {
  color: var(--erp-text-tertiary);
  font-size: 12px;
}
@media (max-width: 768px) {
  .center-search {
    width: 100%;
  }
  .search-popover {
    left: 0;
    right: auto;
  }
}
</style>
