<script setup>
/** 扫码录单输入框：扫码枪回车、手输条码或摄像头扫码，命中后把商品抛给父组件。 */
import { nextTick, onBeforeUnmount, ref } from 'vue'
import { productApi } from '../api'

const props = defineProps({
  placeholder: { type: String, default: '扫描条码或输入条码后回车' },
  // 可选：限定物料类型（raw_material / finished_good），不匹配时提示
  productType: { type: String, default: '' },
  // 连续扫描：扫完自动清空并重新聚焦，扫码枪可以一直扫不用点鼠标
  keepFocus: { type: Boolean, default: true },
})
const emit = defineEmits(['select'])

const code = ref('')
const loading = ref(false)
const inputRef = ref(null)
const cameraVisible = ref(false)
const cameraLoading = ref(false)
const cameraActive = ref(false)
const cameraError = ref('')
const cameraStatus = ref('')
const videoRef = ref(null)
let mediaStream = null
let detector = null
let cameraTimer = null
let cameraGeneration = 0

function refocus() {
  if (!props.keepFocus) return
  nextTick(() => inputRef.value?.focus())
}

async function resolveCode(raw) {
  const value = String(raw || '').trim()
  if (!value || loading.value) return null
  loading.value = true
  try {
    const product = await productApi.scan(value)
    if (props.productType && product.product_type !== props.productType) {
      const name = product.product_type === 'raw_material' ? '原料' : '成品'
      const { ElMessage } = await import('element-plus')
      ElMessage.warning(`「${product.name}」是${name}，与当前单据不匹配`)
      return null
    }
    emit('select', product)
    return product
  } catch {
    // http 拦截器已提示「未找到条码」。
    return null
  } finally {
    loading.value = false
  }
}

async function submit() {
  const product = await resolveCode(code.value)
  if (product) code.value = ''
  refocus()
}

function stopCamera() {
  cameraGeneration += 1
  if (cameraTimer) {
    clearTimeout(cameraTimer)
    cameraTimer = null
  }
  cameraActive.value = false
  if (mediaStream) {
    for (const track of mediaStream.getTracks()) {
      try { track.stop() } catch { /* 摄像头轨道可能已结束 */ }
    }
    mediaStream = null
  }
  if (videoRef.value) {
    try { videoRef.value.srcObject = null } catch { /* video 可能已被卸载 */ }
  }
  detector = null
  cameraLoading.value = false
}

function closeCamera() {
  cameraVisible.value = false
  stopCamera()
}

async function cameraLoop(generation) {
  if (!cameraActive.value || generation !== cameraGeneration || !videoRef.value || !detector) return
  try {
    const codes = await detector.detect(videoRef.value)
    if (generation !== cameraGeneration || !cameraActive.value) return
    const raw = codes?.find((item) => item && item.rawValue)?.rawValue
    if (raw) {
      cameraStatus.value = `识别到 ${raw}，正在查询真实商品…`
      const product = await resolveCode(raw)
      if (product) {
        cameraStatus.value = `已添加 ${product.name}`
        code.value = ''
        closeCamera()
        refocus()
        return
      }
      cameraStatus.value = `条码 ${raw} 未匹配到当前单据可用的真实商品，请重新对准条码`
    }
  } catch (error) {
    if (generation === cameraGeneration) {
      cameraError.value = error?.message || '摄像头扫码识别失败，请使用扫码枪或手输条码'
    }
  }
  if (generation === cameraGeneration && cameraActive.value) {
    cameraTimer = setTimeout(() => cameraLoop(generation), 260)
  }
}

async function startCamera() {
  cameraError.value = ''
  cameraStatus.value = ''
  stopCamera()
  const generation = cameraGeneration
  if (!navigator.mediaDevices?.getUserMedia) {
    cameraError.value = '当前页面不安全或设备不支持摄像头权限（需要 HTTPS 或 localhost）；请使用扫码枪或手输条码。'
    return
  }
  if (typeof window.BarcodeDetector === 'undefined') {
    cameraError.value = '当前浏览器不支持原生 BarcodeDetector 摄像头扫码；建议使用新版 Chrome/Android，或继续使用扫码枪/手输条码。'
    return
  }
  cameraLoading.value = true
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: { ideal: 'environment' } },
    })
    if (generation !== cameraGeneration || !cameraVisible.value) {
      for (const track of stream.getTracks()) track.stop()
      return
    }
    mediaStream = stream
    await nextTick()
    if (!videoRef.value || generation !== cameraGeneration) {
      stopCamera()
      return
    }
    videoRef.value.srcObject = stream
    try { await videoRef.value.play() } catch { /* 某些移动浏览器需用户手势，已由打开按钮触发 */ }
    let options
    try {
      const formats = typeof window.BarcodeDetector.getSupportedFormats === 'function'
        ? await window.BarcodeDetector.getSupportedFormats()
        : []
      const wanted = ['qr_code', 'ean_13', 'ean_8', 'code_128', 'code_39', 'upc_a', 'upc_e']
      const supported = formats.filter((format) => wanted.includes(format))
      if (supported.length && formats.length) options = { formats: supported }
    } catch { /* 部分实现不提供 getSupportedFormats，交给默认格式 */ }
    detector = options ? new window.BarcodeDetector(options) : new window.BarcodeDetector()
    if (generation !== cameraGeneration) return
    cameraActive.value = true
    cameraStatus.value = '请将条码对准摄像头，识别后自动查询商品并关闭摄像头'
    cameraLoop(generation)
  } catch (error) {
    if (generation === cameraGeneration) {
      const denied = error?.name === 'NotAllowedError' || error?.name === 'SecurityError'
      cameraError.value = denied
        ? '摄像头权限被拒绝：请在浏览器地址栏允许摄像头权限后重试，或使用扫码枪/手输条码。'
        : `摄像头不可用：${error?.message || '未检测到摄像头'}。请使用扫码枪或手输条码。`
      stopCamera()
    }
  } finally {
    if (generation === cameraGeneration) cameraLoading.value = false
  }
}

async function openCamera() {
  cameraVisible.value = true
  await nextTick()
  await startCamera()
}

onBeforeUnmount(() => stopCamera())

defineExpose({ focus: refocus, openCamera })
</script>

<template>
  <div class="scan-input">
    <el-input
      ref="inputRef"
      v-model="code"
      :placeholder="placeholder"
      clearable
      class="scan-field"
      @keyup.enter="submit"
    >
      <template #prefix><el-icon><Aim /></el-icon></template>
      <template #append>
        <el-button :loading="loading" @click="submit">添加</el-button>
      </template>
    </el-input>
    <el-button
      class="scan-camera"
      :loading="cameraLoading"
      title="摄像头扫码"
      aria-label="摄像头扫码"
      data-test="open-camera-scan"
      @click="openCamera"
    >
      <el-icon><Camera /></el-icon>
    </el-button>

    <el-dialog v-model="cameraVisible" title="摄像头扫码" width="520px" append-to-body align-center @closed="stopCamera">
      <div class="camera-dialog-body">
        <el-alert v-if="cameraError" type="error" :closable="false" show-icon :title="cameraError" class="camera-alert" />
        <el-alert v-else-if="cameraStatus" type="info" :closable="false" show-icon :title="cameraStatus" class="camera-alert" />
        <div class="camera-stage">
          <video ref="videoRef" class="camera-video" muted autoplay playsinline aria-label="摄像头扫码预览" />
          <div v-if="!cameraActive && !cameraError" class="camera-placeholder">{{ cameraLoading ? '正在请求摄像头权限…' : '正在打开摄像头…' }}</div>
        </div>
        <p class="camera-tip">摄像头扫码优先建议手机/笔记本后置摄像头，需要浏览器支持 BarcodeDetector 并在 HTTPS 或 localhost 授权；识别成功后自动填写当前单据行。请仅对准真实业务条码。</p>
      </div>
      <template #footer>
        <el-button @click="closeCamera">关闭摄像头</el-button>
        <el-button v-if="cameraError" type="primary" :loading="cameraLoading" @click="startCamera">重试打开摄像头</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.scan-input {
  width: 320px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.scan-field { flex: 1; min-width: 0; }
.scan-camera { flex: 0 0 auto; padding: 8px 10px; }
.camera-dialog-body { display: flex; flex-direction: column; gap: 10px; }
.camera-alert { margin-bottom: 2px; }
.camera-stage { position: relative; width: 100%; min-height: 250px; border-radius: 8px; background: #111827; overflow: hidden; display: flex; align-items: center; justify-content: center; }
.camera-video { width: 100%; max-height: 360px; object-fit: contain; display: block; }
.camera-placeholder { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; color: #e5e7eb; font-size: 13px; background: #111827; padding: 16px; text-align: center; }
.camera-tip { margin: 0; color: #6b7280; font-size: 12px; line-height: 1.6; }
</style>
