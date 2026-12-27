<script setup>
/**
 * 账号与标签权限中心：
 * - 账号权限：多角色、单独授权/回收、临时授权、部门与数据范围入口；
 * - 标签权限：一级菜单 → 页面 → 业务操作权限树；业务中心标签、左侧菜单与顶部标签
 *   由系统按最终有效业务操作权限自动生成，管理员无需再单独配置重复的标签可见权限；
 * - 变更记录：角色模板/账号授权的每次变更留痕。
 * 所有授权结果以后端返回的有效权限为准，前端不自行判断。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import { accessApi, dataScopeApi, userApi } from '../api'
import CenterAutoStatus from '../components/access/CenterAutoStatus.vue'
import { computeCenterVisibility } from '../utils/centerPermissions.js'

const router = useRouter()
const tab = ref('users')
const loading = ref(false)

// ── 账号权限 ────────────────────────────────────────────
const users = ref([])
const userKeyword = ref('')
const selectedUserId = ref(null)
const access = ref(null)
const selectedRoles = ref([])
const grants = ref([])
const preview = ref(null)
const previewLoading = ref(false)
const profile = reactive({ department: '', position: '' })
const savingUser = ref(false)
const scopeRules = ref([])
const SCOPE_NAMES = {
  all: '全企业',
  own: '本人负责',
  department: '本部门',
  warehouse: '指定仓库',
  customer: '指定客户',
  supplier: '指定供应商',
}
const RESOURCE_NAMES = {
  sales: '销售订单',
  purchase: '采购订单',
  inventory: '库存',
  customer: '客户',
  supplier: '供应商',
}

async function loadUsers() {
  const data = await userApi.list({ keyword: userKeyword.value, page_size: 100 })
  users.value = data.items || []
  if (!selectedUserId.value && users.value.length) selectUser(users.value[0].id)
}

async function selectUser(id) {
  selectedUserId.value = id
  loading.value = true
  preview.value = null
  try {
    access.value = await accessApi.userAccess(id)
    selectedRoles.value = (access.value.role_keys || []).filter((key) => key !== access.value.primary_role)
    grants.value = (access.value.grants || []).map((row) => ({
      permission: row.permission,
      effect: row.effect,
      expires_at: row.expires_at,
      reason: row.reason,
    }))
    profile.department = access.value.department || ''
    profile.position = access.value.position || ''
    try {
      const rules = await dataScopeApi.rules('user', access.value.username)
      scopeRules.value = rules.items || []
    } catch {
      scopeRules.value = []
    }
    await loadPreview(id)
  } finally {
    loading.value = false
  }
}

/** 管理员只读预览：调用 admin-only preview 接口，仅展示该账号的最终有效菜单/动作 */
async function loadPreview(id = selectedUserId.value) {
  if (!id) return
  previewLoading.value = true
  try {
    preview.value = await accessApi.previewUser(id)
  } catch {
    preview.value = null
  } finally {
    previewLoading.value = false
  }
}

const previewCenters = computed(() => preview.value?.centers || [])

// 后端 pages[].allowed_actions 已按最终有效权限过滤；与 menu 分组按页面名合并展示
const previewGroups = computed(() => {
  if (!preview.value) return []
  const allowedByPage = new Map(
    (preview.value.pages || []).map((page) => [page.name, page.allowed_actions || []]),
  )
  return (preview.value.menu || [])
    .map((group) => ({
      name: group.name,
      pages: (group.pages || []).map((page) => ({
        ...page,
        allowedActions: allowedByPage.get(page.name) || [],
      })),
    }))
    .filter((group) => group.pages.length)
})

async function saveProfile() {
  await userApi.update(selectedUserId.value, {
    department: profile.department,
    position: profile.position,
  })
  ElMessage.success('部门与岗位已更新，数据范围规则可继续在数据范围权限中配置')
  await selectUser(selectedUserId.value)
  await loadUsers()
}

async function saveRoles() {
  savingUser.value = true
  try {
    access.value = await accessApi.setUserRoles(selectedUserId.value, selectedRoles.value)
    selectedRoles.value = (access.value.role_keys || []).filter((key) => key !== access.value.primary_role)
    ElMessage.success('多角色授权已保存，权限与菜单立即生效')
    await loadLogs()
  } finally {
    savingUser.value = false
  }
}

function addGrant() {
  grants.value.push({ permission: '', effect: 'allow', expires_at: null, reason: '' })
}

function removeGrant(index) {
  grants.value.splice(index, 1)
}

async function saveGrants() {
  const payload = grants.value
    .filter((row) => row.permission)
    .map((row) => ({
      permission: row.permission,
      effect: row.effect,
      expires_at: row.expires_at || null,
      reason: row.reason || '',
    }))
  access.value = await accessApi.setUserGrants(selectedUserId.value, payload)
  grants.value = (access.value.grants || []).map((row) => ({
    permission: row.permission,
    effect: row.effect,
    expires_at: row.expires_at,
    reason: row.reason,
  }))
  ElMessage.success('单独授权已保存，下一次请求立即生效')
  await loadLogs()
}

// ── 标签权限（业务操作权限树 + 业务中心自动显示状态） ─────────────
const roles = ref([])
const catalog = ref({ groups: [], permission_labels: {}, centers: [], permission_map: [], mapping_audit: {}, summary: {} })
const selectedRoleKey = ref('')
const roleForm = reactive({ name: '', description: '', data_scope: 'own', color: '#6366f1' })
const treeRef = ref()
const _treeChecked = ref([])
const savingRole = ref(false)
const newRoleVisible = ref(false)
const newRole = reactive({ role_key: '', name: '', description: '', data_scope: 'own', color: '#0ea5e9' })
const rolePermSearch = ref('')
const roleCheckedPermissions = ref([])

const permissionLabels = computed(() => catalog.value.permission_labels || {})
const flatPermissions = computed(() =>
  Object.entries(permissionLabels.value).map(([value, label]) => ({ value, label })),
)
const currentRole = computed(() => roles.value.find((row) => row.role_key === selectedRoleKey.value))
const isAdminRole = computed(() => selectedRoleKey.value === 'admin')
const roleCenters = computed(() =>
  computeCenterVisibility(
    isAdminRole.value ? ['*'] : roleCheckedPermissions.value,
    catalog.value.centers || [],
  ),
)

const keyPermission = ref({})
const treeData = ref([])

function buildTree() {
  const map = {}
  const groups = (catalog.value.groups || []).map((group) => {
    const children = group.pages.map((page) => {
      const pageKey = `page:${page.name}`
      const operations =
        Array.isArray(page.operations) && page.operations.length
          ? page.operations
          : (page.actions || []).map((action) => ({
              permission: action.permission,
              label: action.label,
              operation_type: 'action',
            }))
      const perms = []
      const childNodes = []
      operations.forEach((op) => {
        if (!op.permission || perms.includes(op.permission)) return
        perms.push(op.permission)
        const key = `op:${page.name}:${op.permission}`
        map[key] = [op.permission]
        childNodes.push({ key, label: `${op.label}（${op.permission}）`, operation: op })
      })
      if (!perms.length) {
        const legacy = page.perm ? [page.perm] : page.perms_any || []
        legacy.forEach((perm) => {
          if (!perm || perms.includes(perm)) return
          perms.push(perm)
          const key = `op:${page.name}:${perm}`
          map[key] = [perm]
          childNodes.push({ key, label: `${permissionLabels.value[perm] || perm}（${perm}）` })
        })
      }
      map[pageKey] = perms
      return {
        key: pageKey,
        label: page.title,
        disabled: !perms.length,
        children: childNodes,
      }
    })
    return { key: `group:${group.name}`, label: group.name, children }
  })
  keyPermission.value = map
  treeData.value = groups
}

function leafKeys() {
  return Object.keys(keyPermission.value).filter((key) => key.startsWith('op:'))
}

function checkedKeysFor(permissions) {
  const set = new Set(permissions || [])
  const keys = []
  Object.entries(keyPermission.value).forEach(([key, perms]) => {
    if (!key.startsWith('op:')) return
    if (perms.length && perms.every((perm) => set.has(perm))) keys.push(key)
  })
  return keys
}

function filterPermNode(value, data) {
  const keyword = String(value || '').trim().toLowerCase()
  if (!keyword) return true
  return (
    String(data?.label || '').toLowerCase().includes(keyword) ||
    String(data?.key || '').toLowerCase().includes(keyword)
  )
}

function onPermSearchInput(value) {
  treeRef.value?.filter(value)
}

function onRoleTreeCheck() {
  roleCheckedPermissions.value = isAdminRole.value ? ['*'] : collectPermissions()
}

function checkAllPerms() {
  treeRef.value?.setCheckedKeys(leafKeys())
  onRoleTreeCheck()
}

function clearAllPerms() {
  treeRef.value?.setCheckedKeys([])
  onRoleTreeCheck()
}

async function loadRoles() {
  const data = await accessApi.roles()
  roles.value = data.items || []
  if (!selectedRoleKey.value && roles.value.length) {
    const preferred = roles.value.find((row) => row.role_key === 'sales') || roles.value[0]
    selectRole(preferred.role_key)
  } else if (selectedRoleKey.value) {
    selectRole(selectedRoleKey.value)
  }
}

async function selectRole(roleKey) {
  selectedRoleKey.value = roleKey
  const row = roles.value.find((item) => item.role_key === roleKey)
  if (!row) return
  roleForm.name = row.name
  roleForm.description = row.description
  roleForm.data_scope = row.data_scope
  roleForm.color = row.color
  roleCheckedPermissions.value = isAdminRole.value ? ['*'] : [...(row.permissions || [])]
  await nextTick()
  const keys = isAdminRole.value ? [] : checkedKeysFor(row.permissions)
  treeRef.value?.setCheckedKeys(keys)
  if (rolePermSearch.value) treeRef.value?.filter(rolePermSearch.value)
}

function collectPermissions() {
  const set = new Set()
  const keys = treeRef.value?.getCheckedKeys() || []
  keys.forEach((key) => {
    ;(keyPermission.value[key] || []).forEach((perm) => set.add(perm))
  })
  return [...set]
}

async function saveRolePermissions() {
  if (!currentRole.value) return
  savingRole.value = true
  try {
    const permissions = isAdminRole.value ? ['*'] : collectPermissions()
    const data = await accessApi.updateRole(selectedRoleKey.value, {
      name: roleForm.name,
      description: roleForm.description,
      data_scope: roleForm.data_scope,
      permissions,
    })
    ElMessage.success(`角色权限已保存，影响 ${data.affected_users || 0} 个账号，下一次请求立即生效`)
    await loadRoles()
    await loadLogs()
    if (access.value) await selectUser(selectedUserId.value)
  } finally {
    savingRole.value = false
  }
}

async function createRole() {
  if (!newRole.role_key || !newRole.name) return ElMessage.warning('请填写角色标识与名称')
  const created = await accessApi.createRole({ ...newRole })
  ElMessage.success('自定义角色已创建，请继续勾选业务操作权限')
  newRoleVisible.value = false
  Object.assign(newRole, { role_key: '', name: '', description: '', data_scope: 'own', color: '#0ea5e9' })
  await loadRoles()
  selectRole(created.role_key)
}

async function removeRole() {
  if (!currentRole.value || currentRole.value.is_system) return
  await ElMessageBox.confirm(`确定删除角色「${currentRole.value.name}」吗？`, '删除角色', { type: 'warning' })
  await accessApi.deleteRole(selectedRoleKey.value)
  ElMessage.success('角色已删除')
  selectedRoleKey.value = ''
  await loadRoles()
}

// ── 变更记录 ────────────────────────────────────────────
const logs = ref([])

async function loadLogs() {
  const data = await accessApi.changeLogs({ limit: 100 })
  logs.value = data.items || []
}

function formatTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 16)
}

onMounted(async () => {
  const [catalogData] = await Promise.all([
    accessApi.catalog().then((data) => (catalog.value = data)),
    loadUsers(),
  ])
  if (catalogData) buildTree()
  await loadRoles()
  await loadLogs()
})
</script>

<template>
  <div class="access-page">
    <div class="page-head">
      <div>
        <h2>账号与标签权限</h2>
        <p>按角色、账号和标签细粒度授权；所有接口在服务端校验，撤销权限后无需重新登录即可生效。</p>
      </div>
      <div class="head-actions">
        <el-button @click="router.push('/users')">用户与角色</el-button>
        <el-button type="primary" plain @click="router.push('/data-scope')">数据范围权限</el-button>
      </div>
    </div>

    <el-tabs v-model="tab">
      <el-tab-pane label="账号权限" name="users">
        <div class="split">
          <div class="card user-list">
            <el-input
              v-model="userKeyword"
              placeholder="搜索用户名 / 姓名"
              clearable
              size="small"
              @keyup.enter="loadUsers"
              @clear="loadUsers"
            />
            <div class="user-items" v-loading="loading">
              <button
                v-for="user in users"
                :key="user.id"
                class="user-item"
                :class="{ active: user.id === selectedUserId }"
                @click="selectUser(user.id)"
              >
                <span class="user-name">{{ user.full_name || user.username }}</span>
                <span class="user-meta">{{ user.username }} · {{ user.role_name }}</span>
                <el-tag v-if="!user.is_active" size="small" type="danger">已禁用</el-tag>
              </button>
              <el-empty v-if="!users.length" description="没有匹配账号" :image-size="60" />
            </div>
          </div>

          <div class="detail" v-if="access">
            <div class="card">
              <div class="card-head">
                <strong>{{ access.full_name || access.username }}</strong>
                <span class="muted">{{ access.username }} · 权限版本 v{{ access.perm_version }}</span>
              </div>
              <div class="grid-2">
                <div class="field">
                  <label>部门</label>
                  <el-input v-model="profile.department" size="small" placeholder="用于本部门数据范围" />
                </div>
                <div class="field">
                  <label>岗位</label>
                  <el-input v-model="profile.position" size="small" />
                </div>
              </div>
              <div class="row-actions">
                <el-button size="small" @click="saveProfile">保存部门与岗位</el-button>
                <span class="muted">数据范围（仓库/客户/供应商）由「数据范围权限」页面配置</span>
              </div>
              <div class="scope-line">
                <span class="muted">用户级数据范围：</span>
                <el-tag v-for="rule in scopeRules" :key="rule.resource" size="small" effect="plain">
                  {{ RESOURCE_NAMES[rule.resource] || rule.resource }}：
                  {{ SCOPE_NAMES[rule.scope_type] || rule.scope_type || '沿用角色' }}
                </el-tag>
                <span v-if="!scopeRules.length" class="muted">未单独配置，沿用角色默认范围</span>
                <el-button link type="primary" size="small" @click="router.push('/data-scope')">去配置</el-button>
              </div>
            </div>

            <div class="card">
              <div class="card-head">
                <strong>多角色授权</strong>
                <span class="muted">主角色：{{ access.primary_role }} · 角色权限取并集</span>
              </div>
              <div class="role-options">
                <el-checkbox-group v-model="selectedRoles">
                  <el-checkbox
                    v-for="role in roles"
                    :key="role.role_key"
                    :value="role.role_key"
                    :disabled="role.role_key === access.primary_role"
                  >
                    {{ role.name }}
                    <span class="muted">（{{ role.data_scope === 'all' ? '全企业' : '本人' }}）</span>
                  </el-checkbox>
                </el-checkbox-group>
              </div>
              <div class="row-actions">
                <el-button size="small" type="primary" :loading="savingUser" @click="saveRoles">保存角色</el-button>
              </div>
            </div>

            <div class="card">
              <div class="card-head">
                <strong>单独授权 / 回收</strong>
                <span class="muted">用户级规则优先于角色；deny 优先级最高；可设置有效期</span>
              </div>
              <el-table :data="grants" size="small" empty-text="暂无用户级授权">
                <el-table-column label="权限" min-width="220">
                  <template #default="{ row }">
                    <el-select v-model="row.permission" filterable placeholder="选择权限" size="small">
                      <el-option
                        v-for="perm in flatPermissions"
                        :key="perm.value"
                        :label="`${perm.label}（${perm.value}）`"
                        :value="perm.value"
                      />
                    </el-select>
                  </template>
                </el-table-column>
                <el-table-column label="类型" width="110">
                  <template #default="{ row }">
                    <el-select v-model="row.effect" size="small">
                      <el-option label="授予" value="allow" />
                      <el-option label="收回" value="deny" />
                    </el-select>
                  </template>
                </el-table-column>
                <el-table-column label="有效期至（空=长期）" width="190">
                  <template #default="{ row }">
                    <el-date-picker
                      v-model="row.expires_at"
                      type="datetime"
                      size="small"
                      value-format="YYYY-MM-DDTHH:mm:ss"
                      placeholder="长期有效"
                      style="width: 100%"
                    />
                  </template>
                </el-table-column>
                <el-table-column label="原因" min-width="140">
                  <template #default="{ row }">
                    <el-input v-model="row.reason" size="small" placeholder="临时授权原因" />
                  </template>
                </el-table-column>
                <el-table-column width="70" align="center">
                  <template #default="{ $index }">
                    <el-button link type="danger" @click="removeGrant($index)">移除</el-button>
                  </template>
                </el-table-column>
              </el-table>
              <div class="row-actions">
                <el-button size="small" @click="addGrant">新增授权</el-button>
                <el-button size="small" type="primary" @click="saveGrants">保存授权</el-button>
              </div>
            </div>

            <div class="card">
              <div class="card-head">
                <strong>当前有效权限</strong>
                <span class="muted">数据范围：{{ access.data_scope === 'all' ? '全企业' : '本人负责' }}</span>
              </div>
              <div class="perm-tags">
                <el-tag v-for="perm in access.permissions" :key="perm" size="small" effect="plain">
                  {{ perm === '*' ? '全部权限' : `${permissionLabels[perm] || perm}（${perm}）` }}
                </el-tag>
              </div>
            </div>

            <div class="card">
              <div class="card-head">
                <strong>菜单与动作预览（只读）</strong>
                <el-button size="small" :loading="previewLoading" @click="loadPreview()">刷新预览</el-button>
              </div>
              <p class="muted">
                以该账号最终有效权限实时计算：多角色并集 + 用户级授权/回收（deny 优先）+ 有效期；
                仅供管理员核对，不切换当前登录身份，也不绕过任何真实接口校验。
              </p>
              <template v-if="preview">
                <div class="scope-line">
                  <span class="muted">
                    最终数据范围：{{ preview.data_scope === 'all' ? '全企业' : '仅本人/受限' }} ·
                    {{ preview.group_count }} 个分组 / {{ preview.page_count }} 个页面
                  </span>
                  <span v-if="preview.denied_permissions?.length" class="muted">
                    · 已回收：{{ preview.denied_permissions.join('、') }}
                  </span>
                  <span v-if="preview.next_expiry" class="muted">· 最近授权到期：{{ formatTime(preview.next_expiry) }}</span>
                </div>
                <CenterAutoStatus
                  :centers="previewCenters"
                  :labels="permissionLabels"
                  compact
                  title="业务中心自动显示状态（按该账号最终有效权限自动计算）"
                  style="margin-top: 10px"
                />
                <div
                  v-for="group in previewGroups"
                  :key="`preview-${group.name}`"
                  style="margin-top: 10px"
                >
                  <strong>{{ group.name }}</strong>
                  <div
                    v-for="page in group.pages"
                    :key="`preview-page-${page.name}`"
                    class="scope-line"
                    style="margin: 4px 0 0 8px"
                  >
                    <span>{{ page.title }}</span>
                    <span v-if="!page.allowedActions.length" class="muted">仅查看</span>
                    <el-tag
                      v-for="action in page.allowedActions"
                      :key="`preview-action-${page.name}-${action.permission}`"
                      size="small"
                      effect="plain"
                    >
                      {{ action.label }}（{{ action.permission }}）
                    </el-tag>
                  </div>
                </div>
                <el-empty
                  v-if="!previewGroups.length"
                  description="该账号当前没有任何可访问菜单"
                  :image-size="50"
                />
              </template>
            </div>
          </div>
          <el-empty v-else description="请选择左侧账号" />
        </div>
      </el-tab-pane>

      <el-tab-pane label="标签权限" name="roles">
        <div class="split role-split">
          <div class="card role-list">
            <div class="card-head">
              <strong>角色模板</strong>
              <el-button size="small" type="primary" plain @click="newRoleVisible = true">新建角色</el-button>
            </div>
            <button
              v-for="role in roles"
              :key="role.role_key"
              class="user-item"
              :class="{ active: role.role_key === selectedRoleKey }"
              @click="selectRole(role.role_key)"
            >
              <span class="user-name">
                {{ role.name }}
                <el-tag v-if="role.is_system" size="small" type="info">内置</el-tag>
                <el-tag v-else size="small" type="success">自定义</el-tag>
              </span>
              <span class="user-meta">{{ role.role_key }} · {{ role.user_count }} 个账号</span>
            </button>
          </div>

          <div class="detail" v-if="currentRole">
            <div class="card">
              <div class="card-head">
                <strong>{{ currentRole.name }}</strong>
                <span class="muted">共 {{ catalog.summary.page_count }} 个页面 / {{ catalog.summary.action_count }} 个操作权限</span>
              </div>
              <div class="grid-3">
                <div class="field">
                  <label>角色名称</label>
                  <el-input v-model="roleForm.name" size="small" />
                </div>
                <div class="field">
                  <label>数据范围</label>
                  <el-select v-model="roleForm.data_scope" size="small">
                    <el-option label="全部数据" value="all" />
                    <el-option label="仅本人数据" value="own" />
                  </el-select>
                </div>
                <div class="field">
                  <label>标识</label>
                  <el-input :model-value="currentRole.role_key" disabled size="small" />
                </div>
              </div>
              <div class="field">
                <label>说明</label>
                <el-input v-model="roleForm.description" size="small" />
              </div>
              <el-alert
                v-if="isAdminRole"
                type="warning"
                :closable="false"
                title="系统管理员必须保留全部权限，不能停用或删除，避免企业失去系统管理能力。"
                style="margin-top: 8px"
              />
            </div>

            <div class="card" v-loading="loading">
              <div class="card-head">
                <strong>业务操作权限</strong>
                <span class="muted">仅需勾选业务操作权限；业务中心、左侧菜单与顶部标签由系统自动生成，无需单独配置</span>
              </div>
              <div class="perm-toolbar">
                <el-input
                  v-model="rolePermSearch"
                  size="small"
                  clearable
                  placeholder="搜索权限名称或标识，如 采购入库 / purchase:receive"
                  style="max-width: 320px"
                  @input="onPermSearchInput"
                />
                <el-button size="small" @click="checkAllPerms">全选</el-button>
                <el-button size="small" @click="clearAllPerms">清空</el-button>
              </div>
              <CenterAutoStatus
                :centers="roleCenters"
                :labels="permissionLabels"
                title="业务中心自动显示状态（保存后生效，按业务操作权限自动计算）"
                style="margin-bottom: 8px"
              />
              <el-tree
                ref="treeRef"
                :data="treeData"
                node-key="key"
                show-checkbox
                default-expand-all
                :filter-node-method="filterPermNode"
                :props="{ label: 'label', children: 'children', disabled: 'disabled' }"
                class="perm-tree"
                :check-strictly="false"
                @check="onRoleTreeCheck"
              />
              <div class="row-actions">
                <el-button size="small" type="primary" :loading="savingRole" :disabled="isAdminRole" @click="saveRolePermissions">
                  保存角色权限
                </el-button>
                <el-button
                  v-if="!currentRole.is_system"
                  size="small"
                  type="danger"
                  plain
                  @click="removeRole"
                >
                  删除角色
                </el-button>
                <span class="muted">保存后权限版本递增，使用该角色的账号下一次请求即生效</span>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <el-tab-pane label="变更记录" name="logs">
        <div class="card">
          <div class="card-head">
            <strong>权限变更记录</strong>
            <el-button size="small" @click="loadLogs">刷新</el-button>
          </div>
          <el-table :data="logs" size="small" max-height="560">
            <el-table-column prop="created_at" label="时间" width="150">
              <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column prop="actor" label="操作人" width="110" />
            <el-table-column label="对象" width="150">
              <template #default="{ row }">
                {{ row.target_type === 'role' ? '角色' : '账号' }} · {{ row.target }}
              </template>
            </el-table-column>
            <el-table-column prop="change" label="变更" width="160" />
            <el-table-column prop="before" label="变更前" min-width="160" show-overflow-tooltip />
            <el-table-column prop="after" label="变更后" min-width="160" show-overflow-tooltip />
            <el-table-column prop="reason" label="原因" min-width="120" show-overflow-tooltip />
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="newRoleVisible" title="新建自定义角色" width="520px">
      <div class="field">
        <label>角色标识</label>
        <el-input v-model="newRole.role_key" placeholder="英文/数字/下划线，如 auditor" />
      </div>
      <div class="field">
        <label>角色名称</label>
        <el-input v-model="newRole.name" placeholder="如 内审员" />
      </div>
      <div class="field">
        <label>说明</label>
        <el-input v-model="newRole.description" />
      </div>
      <div class="field">
        <label>数据范围</label>
        <el-select v-model="newRole.data_scope" style="width: 100%">
          <el-option label="全部数据" value="all" />
          <el-option label="仅本人数据" value="own" />
        </el-select>
      </div>
      <template #footer>
        <el-button @click="newRoleVisible = false">取消</el-button>
        <el-button type="primary" @click="createRole">创建并配置权限</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.access-page { padding: 16px 20px 32px; }
.page-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px; }
.page-head h2 { margin: 0 0 4px; font-size: 20px; }
.page-head p { margin: 0; font-size: 12px; color: var(--text-secondary); }
.head-actions { display: flex; gap: 8px; }
.card { background: var(--card-bg, #fff); border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 12px 14px; margin-bottom: 12px; }
.card-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 10px; flex-wrap: wrap; }
.split { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 12px; align-items: start; }
.role-split { grid-template-columns: 260px minmax(0, 1fr); }
.user-list { padding: 10px; }
.user-items { margin-top: 8px; max-height: 620px; overflow: auto; }
.user-item { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; width: 100%; padding: 8px 10px; border: 1px solid transparent; border-radius: 6px; background: transparent; cursor: pointer; text-align: left; }
.user-item:hover { background: var(--el-fill-color-light); }
.user-item.active { background: var(--el-color-primary-light-9); border-color: var(--el-color-primary-light-5); }
.user-name { font-size: 13px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
.user-meta { font-size: 11px; color: var(--text-secondary); }
.role-list { padding: 10px; display: flex; flex-direction: column; gap: 4px; }
.detail { min-width: 0; }
.grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.field label { font-size: 12px; color: var(--text-secondary); }
.row-actions { display: flex; align-items: center; gap: 8px; margin-top: 8px; flex-wrap: wrap; }
.scope-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.role-options { max-height: 180px; overflow: auto; }
.perm-tags { display: flex; flex-wrap: wrap; gap: 6px; max-height: 220px; overflow: auto; }
.perm-tree { max-height: 480px; overflow: auto; border: 1px solid var(--el-border-color-lighter); border-radius: 6px; padding: 8px; }
.perm-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 8px; }
.muted { color: var(--text-secondary); font-size: 12px; }
@media (max-width: 900px) {
  .split, .role-split { grid-template-columns: 1fr; }
  .grid-2, .grid-3 { grid-template-columns: 1fr; }
  .page-head { flex-direction: column; gap: 8px; }
}
</style>
