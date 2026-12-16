<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { setupApi } from '../api'

const router = useRouter()
const loading = ref(false)
const saving = ref('')
const payload = ref(null)

const STATUS = {
  done: { text: '已完成', type: 'success' },
  skipped: { text: '已跳过', type: 'info' },
  pending: { text: '待完成', type: 'warning' },
}

const groups = computed(() => {
  const result = []
  for (const step of payload.value?.steps || []) {
    let group = result.find((item) => item.name === step.group)
    if (!group) {
      group = { name: step.group, steps: [] }
      result.push(group)
    }
    group.steps.push(step)
  }
  return result
})

async function load() {
  loading.value = true
  try {
    payload.value = (await setupApi.status()).data
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '加载初始化进度失败')
  } finally {
    loading.value = false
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
    payload.value = (await setupApi.markStep(step.key, { status, note: '' })).data
    ElMessage.success('已更新')
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '更新失败')
  } finally {
    saving.value = ''
  }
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
        <p class="muted">
          完成率 {{ payload?.completion_percent ?? 0 }}%（{{ (payload?.done ?? 0) + (payload?.skipped ?? 0) }} /
          {{ payload?.total ?? 22 }}）；「已完成」优先来自真实业务数据，未能自动判断的步骤需人工确认。
        </p>
      </div>
      <el-tag v-if="payload?.activated" type="success">已正式启用</el-tag>
      <el-tag v-else type="warning">未启用</el-tag>
    </div>

    <el-alert
      v-if="payload?.activation_blockers?.length"
      type="warning"
      :closable="false"
      show-icon
      :title="`启用阻塞：${payload.activation_blockers.join('、')} 未确认`"
    />

    <el-card v-for="group in groups" :key="group.name" class="group" shadow="never">
      <template #header>
        <strong>{{ group.name }}</strong>
      </template>
      <div v-for="step in group.steps" :key="step.key" class="step">
        <div class="step-main">
          <el-tag :type="STATUS[step.status]?.type" size="small">{{ STATUS[step.status]?.text }}</el-tag>
          <span class="title">{{ step.title }}</span>
          <el-tag v-if="step.auto_detected" size="small" type="success" effect="plain">数据已具备</el-tag>
          <span class="hint">{{ step.hint }}</span>
        </div>
        <div class="actions">
          <el-button v-if="step.route" link type="primary" @click="go(step)">前往处理</el-button>
          <el-button
            v-if="step.status !== 'done'"
            size="small"
            type="primary"
            :loading="saving === step.key"
            @click="mark(step, 'done')"
          >
            确认完成
          </el-button>
          <el-button
            v-else-if="!step.auto_detected"
            size="small"
            :loading="saving === step.key"
            @click="mark(step, 'pending')"
          >
            撤销确认
          </el-button>
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.setup-center { padding: 16px; }
.header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; margin: 4px 0 0; }
.group { margin-bottom: 12px; }
.step { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px dashed var(--el-border-color-lighter); }
.step:last-child { border-bottom: none; }
.step-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.title { font-weight: 600; }
.hint { color: var(--el-text-color-secondary); font-size: 12px; }
.actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
</style>
