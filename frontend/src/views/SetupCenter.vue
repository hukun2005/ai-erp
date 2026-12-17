<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { setupApi } from '../api'

const router = useRouter()
const loading = ref(false)
const loaded = ref(false)
const saving = ref('')
const payload = ref(null)
const loadError = ref('')

const STATUS = {
  done: { text: '已完成', type: 'success' },
  skipped: { text: '已跳过', type: 'info' },
  pending: { text: '待完成', type: 'warning' },
}

const steps = computed(() => (Array.isArray(payload.value?.steps) ? payload.value.steps : []))
const activationRequired = computed(() => payload.value?.activation_required || [])

const groups = computed(() => {
  const result = []
  for (const step of steps.value) {
    let group = result.find((item) => item.name === step.group)
    if (!group) {
      group = { name: step.group, steps: [] }
      result.push(group)
    }
    group.steps.push(step)
  }
  return result
})

function isRequired(step) {
  return step.key === 'activate' || activationRequired.value.includes(step.key)
}

function statusMeta(step) {
  if (saving.value === step.key) return { text: '保存中', type: 'warning' }
  if (step.status === 'pending' && step.manual) return { text: '待确认', type: 'warning' }
  if (step.status === 'pending') return { text: '未开始', type: 'info' }
  return STATUS[step.status] || { text: step.status || '未知', type: 'info' }
}

function completionHint(step) {
  if (step.auto_detected) return '数据检查已通过，可直接确认'
  if (step.manual) return '需要人工确认'
  return '完成对应业务数据后自动判定'
}

function canSkip(step) {
  return !isRequired(step) && !step.auto_detected && step.status !== 'done' && step.status !== 'skipped'
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await setupApi.status()
    if (!data || !Array.isArray(data.steps)) {
      throw new Error('初始化接口返回格式异常，未返回步骤列表')
    }
    payload.value = data
  } catch (error) {
    payload.value = null
    loadError.value =
      error?.response?.data?.detail || error?.message || '加载初始化进度失败，请检查网络后重试'
  } finally {
    loading.value = false
    loaded.value = true
  }
}

async function mark(step, status) {
  if (status === 'done' && step.key === 'activate') {
    try {
      await ElMessageBox.confirm(
        '启用后系统进入正式经营状态，期初数据需已核对。确认启用吗？',
        '正式启用',
        { type: 'warning' },
      )
    } catch {
      return
    }
  }
  saving.value = step.key
  try {
    const data = await setupApi.markStep(step.key, { status, note: '' })
    if (!data || !Array.isArray(data.steps)) {
      throw new Error('初始化接口返回格式异常，未返回步骤列表')
    }
    payload.value = data
    ElMessage.success(status === 'skipped' ? '已跳过' : '已更新')
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || error?.message || '更新失败')
  } finally {
    saving.value = ''
  }
}

function activate() {
  return mark({ key: 'activate', title: '正式启用' }, 'done')
}

function go(step) {
  if (step.route) router.push({ name: step.route })
}

onMounted(load)
</script>

<template>
  <div v-loading="loading" class="setup-center">
    <div class="header">
      <div>
        <h2>企业初始化向导</h2>
        <p v-if="payload" class="muted">
          完成率 {{ payload.completion_percent }}%（{{ (payload.done || 0) + (payload.skipped || 0) }} /
          {{ payload.total ?? 22 }}）；「已完成」优先来自真实业务数据，未能自动判断的步骤需人工确认。
        </p>
        <p v-else class="muted">
          {{ loadError ? '初始化进度暂不可用' : '正在加载初始化进度…' }}
        </p>
      </div>
      <el-tag v-if="payload?.activated" type="success">已正式启用</el-tag>
      <el-tag v-else-if="payload" type="warning">未启用</el-tag>
      <el-tag v-else-if="loadError" type="danger">加载失败</el-tag>
      <el-tag v-else type="info">加载中</el-tag>
    </div>

    <el-alert
      v-if="loadError"
      class="state-alert"
      type="error"
      :closable="false"
      show-icon
      title="初始化进度加载失败"
    >
      <div class="error-body">
        <span>{{ loadError }}</span>
        <el-button size="small" type="primary" @click="load">重试</el-button>
      </div>
    </el-alert>

    <el-skeleton v-if="loading && !payload && !loadError" :rows="6" animated />

    <el-empty
      v-else-if="!loadError && loaded && groups.length === 0"
      description="暂无初始化任务"
    >
      <el-button @click="load">重新加载</el-button>
    </el-empty>

    <template v-else-if="!loadError">
      <el-alert
        v-if="payload?.activation_blockers?.length"
        class="state-alert"
        type="warning"
        :closable="false"
        show-icon
        :title="`启用阻塞：${payload.activation_blockers.join('、')} 未确认`"
      />

      <el-card v-for="group in groups" :key="group.name" class="group" shadow="never">
        <template #header>
          <strong>{{ group.name }}</strong>
          <span class="group-count">{{ group.steps.length }} 项</span>
        </template>
        <div v-for="step in group.steps" :id="`setup-step-${step.key}`" :key="step.key" class="step">
          <div class="step-main">
            <el-tag :type="statusMeta(step).type" size="small">{{ statusMeta(step).text }}</el-tag>
            <span class="title">{{ step.title }}</span>
            <el-tag v-if="isRequired(step)" size="small" type="danger" effect="plain">必需</el-tag>
            <el-tag v-if="step.auto_detected" size="small" type="success" effect="plain">
              数据检查通过
            </el-tag>
            <el-tag v-else size="small" type="info" effect="plain">未检测到数据</el-tag>
            <span class="hint">{{ step.hint }}</span>
            <span class="condition">完成条件：{{ completionHint(step) }}</span>
          </div>
          <div class="actions">
            <el-button v-if="step.route" link type="primary" @click="go(step)">前往处理</el-button>
            <el-button
              v-if="step.status !== 'done' && step.status !== 'skipped'"
              size="small"
              type="primary"
              :loading="saving === step.key"
              @click="mark(step, 'done')"
            >
              {{ step.key === 'activate' ? '正式启用' : '确认完成' }}
            </el-button>
            <el-button
              v-if="step.status === 'pending' && canSkip(step)"
              size="small"
              :loading="saving === step.key"
              @click="mark(step, 'skipped')"
            >
              跳过
            </el-button>
            <el-button
              v-if="step.status === 'done' && !step.auto_detected"
              size="small"
              :loading="saving === step.key"
              @click="mark(step, 'pending')"
            >
              撤销确认
            </el-button>
            <el-button
              v-if="step.status === 'skipped'"
              size="small"
              :loading="saving === step.key"
              @click="mark(step, 'pending')"
            >
              恢复
            </el-button>
          </div>
        </div>
      </el-card>

      <div class="footer">
        <el-button :loading="loading" @click="load">检查全部配置</el-button>
        <el-button
          type="primary"
          :loading="saving === 'activate'"
          :disabled="payload?.activated"
          @click="activate"
        >
          完成初始化
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.setup-center { padding: 16px; }
.header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; margin: 4px 0 0; }
.state-alert { margin-bottom: 12px; }
.error-body { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-top: 4px; }
.group { margin-bottom: 12px; }
.group-count { color: var(--el-text-color-secondary); font-size: 12px; margin-left: 8px; }
.step { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px dashed var(--el-border-color-lighter); }
.step:last-child { border-bottom: none; }
.step-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.title { font-weight: 600; }
.hint { color: var(--el-text-color-secondary); font-size: 12px; }
.condition { color: var(--el-text-color-secondary); font-size: 12px; flex-basis: 100%; }
.actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.footer { display: flex; justify-content: flex-end; gap: 8px; padding: 4px 0 8px; }
</style>
