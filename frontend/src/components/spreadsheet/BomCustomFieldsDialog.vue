<script setup>
/**
 * BOM 企业自定义字段管理（管理员）。
 * 字段定义保存到独立后端表；编辑/停用/删除都会留审计，已产生值的字段禁止删除。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bomCustomApi } from '../../api/bomCustom'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  fields: { type: Array, default: () => [] },
  fieldTypes: { type: Array, default: () => [] },
  roleOptions: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue', 'changed'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const typeOptions = computed(() => (props.fieldTypes.length
  ? props.fieldTypes
  : [
      { value: 'text', label: '单行文本' },
      { value: 'textarea', label: '多行文本' },
      { value: 'number', label: '整数' },
      { value: 'decimal', label: '小数' },
      { value: 'date', label: '日期' },
      { value: 'select', label: '单选' },
      { value: 'multiselect', label: '多选' },
      { value: 'bool', label: '是/否' },
    ]))

const formVisible = ref(false)
const saving = ref(false)
const deletingId = ref(null)
const blankForm = () => ({
  id: null,
  code: '',
  label: '',
  field_type: 'text',
  description: '',
  optionsText: '',
  defaultValue: '',
  required: false,
  editable: true,
  filterable: true,
  exportable: true,
  importable: true,
  visible_to_staff: true,
  visible_roles: [],
  business_scope: 'bom_items',
  sort_order: 0,
  status: 'active',
})
const form = reactive(blankForm())
const isSelectType = computed(() => ['select', 'multiselect'].includes(form.field_type))

watch(() => props.modelValue, (open) => {
  if (!open) {
    formVisible.value = false
  }
})

function startCreate() {
  Object.assign(form, blankForm())
  formVisible.value = true
}

function splitOptions(text) {
  return String(text || '')
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function startEdit(row) {
  Object.assign(form, {
    id: row.id,
    code: row.code,
    label: row.label || '',
    field_type: row.field_type || 'text',
    description: row.description || '',
    optionsText: (row.options || []).join(', '),
    defaultValue: Array.isArray(row.default_value)
      ? row.default_value.join(', ')
      : row.default_value === null || row.default_value === undefined
        ? (row.field_type === 'bool' ? '' : '')
        : row.default_value,
    required: !!row.required,
    editable: !!row.editable,
    filterable: !!row.filterable,
    exportable: !!row.exportable,
    importable: !!row.importable,
    visible_to_staff: !!row.visible_to_staff,
    visible_roles: [...(row.visible_roles || [])],
    business_scope: row.business_scope || 'bom_items',
    sort_order: Number(row.sort_order || 0),
    status: row.status || 'active',
  })
  formVisible.value = true
}

function convertDefault() {
  const raw = form.defaultValue
  if (form.field_type === 'bool') {
    if (raw === '' || raw === null || raw === undefined) return null
    return raw === true || raw === 'true'
  }
  if (form.field_type === 'multiselect') {
    const list = Array.isArray(raw) ? raw : splitOptions(raw)
    return list.length ? list : null
  }
  const text = raw === null || raw === undefined ? '' : String(raw).trim()
  if (text === '') return null
  if (form.field_type === 'number' || form.field_type === 'decimal') {
    const numberValue = Number(text)
    return Number.isFinite(numberValue) ? numberValue : text
  }
  return text
}

async function saveField() {
  if (saving.value) return
  const code = String(form.code || '').trim().toLowerCase()
  const label = String(form.label || '').trim()
  if (!code) {
    ElMessage.warning('请填写字段编码')
    return
  }
  if (!label) {
    ElMessage.warning('请填写字段名称')
    return
  }
  if (isSelectType.value && !splitOptions(form.optionsText).length) {
    ElMessage.warning('选择型字段至少填写一个选项（逗号分隔）')
    return
  }
  const payload = {
    code,
    label,
    field_type: form.field_type,
    description: String(form.description || '').trim(),
    options: isSelectType.value ? splitOptions(form.optionsText) : [],
    required: !!form.required,
    editable: !!form.editable,
    filterable: !!form.filterable,
    exportable: !!form.exportable,
    importable: !!form.importable,
    visible_to_staff: !!form.visible_to_staff,
    visible_roles: [...form.visible_roles],
    business_scope: String(form.business_scope || 'bom_items').trim() || 'bom_items',
    sort_order: Number(form.sort_order) || 0,
    default_value: convertDefault(),
  }
  saving.value = true
  try {
    if (form.id) {
      await bomCustomApi.updateField(form.id, payload)
      ElMessage.success('自定义字段已更新')
    } else {
      await bomCustomApi.createField(payload)
      ElMessage.success('自定义字段已创建')
    }
    formVisible.value = false
    emit('changed')
  } catch {
    // 请求层已展示后端校验错误，保留表单供修改。
  } finally {
    saving.value = false
  }
}

async function toggleField(row) {
  const next = row.status === 'active' ? 'disabled' : 'active'
  try {
    await bomCustomApi.updateField(row.id, { status: next })
    ElMessage.success(next === 'active' ? '字段已启用' : '字段已停用')
    emit('changed')
  } catch {
    // 请求层已提示错误。
  }
}

async function removeField(row) {
  if (deletingId.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除自定义字段「${row.label}」(${row.code}) 吗？已有 BOM 值的字段会被后端拒绝删除，可改为停用。`,
      '删除自定义字段',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '返回' },
    )
  } catch {
    return
  }
  deletingId.value = row.id
  try {
    await bomCustomApi.deleteField(row.id)
    ElMessage.success('自定义字段已删除')
    emit('changed')
  } catch {
    // 后端返回 409（已有值）时由请求层提示。
  } finally {
    deletingId.value = null
  }
}
</script>

<template>
  <el-dialog
    v-model="visible"
    title="BOM 企业自定义字段管理"
    width="1080px"
    append-to-body
    class="custom-fields-dialog"
  >
    <div class="custom-fields-body" data-test="custom-fields-dialog">
      <div class="custom-fields-toolbar">
        <el-button type="primary" data-test="custom-field-new" @click="startCreate">新增字段</el-button>
        <span class="custom-fields-tip">
          字段编码创建后不可修改，且不能与 BOM 核心字段同名；普通员工不可见的字段，后端响应与视图都会过滤。
        </span>
      </div>
      <el-table :data="fields" size="small" border max-height="460" empty-text="暂无自定义字段">
        <el-table-column prop="code" label="字段编码" min-width="130" />
        <el-table-column prop="label" label="字段名称" min-width="130" />
        <el-table-column prop="field_type_label" label="类型" width="92" />
        <el-table-column label="必填/可编辑" width="105">
          <template #default="{ row }">
            <span>{{ row.required ? '必填' : '选填' }} / {{ row.editable ? '可编辑' : '只读' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="员工可见" width="88">
          <template #default="{ row }">{{ row.visible_to_staff ? '是' : '否（仅管理）' }}</template>
        </el-table-column>
        <el-table-column label="可见角色" min-width="110">
          <template #default="{ row }">
            {{ row.visible_roles && row.visible_roles.length ? row.visible_roles.join('、') : '全部角色' }}
          </template>
        </el-table-column>
        <el-table-column label="状态" width="76">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">
              {{ row.status === 'active' ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="172" fixed="right">
          <template #default="{ row }">
            <el-button link size="small" :data-test="`field-edit-${row.code}`" @click="startEdit(row)">编辑</el-button>
            <el-button link size="small" :data-test="`field-toggle-${row.code}`" @click="toggleField(row)">
              {{ row.status === 'active' ? '停用' : '启用' }}
            </el-button>
            <el-button
              link
              size="small"
              type="danger"
              :loading="deletingId === row.id"
              :data-test="`field-delete-${row.code}`"
              @click="removeField(row)"
            >删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </el-dialog>

  <el-dialog
    v-model="formVisible"
    :title="form.id ? `编辑自定义字段：${form.code}` : '新增 BOM 自定义字段'"
    width="760px"
    append-to-body
    class="custom-field-form-dialog"
  >
    <el-form label-width="108px" class="custom-field-form" data-test="custom-field-form">
      <el-form-item label="字段编码" required>
        <el-input
          v-model="form.code"
          data-test="field-code"
          :disabled="!!form.id"
          placeholder="小写字母开头，如 vendor_code；创建后不可修改"
          maxlength="48"
        />
      </el-form-item>
      <el-form-item label="字段名称" required>
        <el-input v-model="form.label" data-test="field-label" placeholder="显示列名，如 供应商编码" maxlength="80" />
      </el-form-item>
      <el-form-item label="字段类型" required>
        <el-select v-model="form.field_type" data-test="field-type" style="width: 220px">
          <el-option v-for="item in typeOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="isSelectType" label="选项" required>
        <el-input
          v-model="form.optionsText"
          data-test="field-options"
          type="textarea"
          :rows="2"
          placeholder="多个选项用逗号或换行分隔，例如：A, B, C"
        />
      </el-form-item>
      <el-form-item label="默认值">
        <el-select v-if="form.field_type === 'bool'" v-model="form.defaultValue" data-test="field-default" style="width: 220px">
          <el-option label="无默认值" value="" />
          <el-option label="是（true）" :value="true" />
          <el-option label="否（false）" :value="false" />
        </el-select>
        <el-input
          v-else
          v-model="form.defaultValue"
          data-test="field-default"
          :placeholder="form.field_type === 'date' ? 'YYYY-MM-DD' : isSelectType ? '填写上方某个选项；留空表示无默认' : '新建行时带出的默认值'"
          maxlength="200"
        />
      </el-form-item>
      <el-form-item label="字段说明">
        <el-input v-model="form.description" data-test="field-description" type="textarea" :rows="2" maxlength="300" />
      </el-form-item>
      <el-form-item label="字段规则">
        <div class="field-switches">
          <el-checkbox v-model="form.required" data-test="field-required">必填</el-checkbox>
          <el-checkbox v-model="form.editable" data-test="field-editable">可编辑</el-checkbox>
          <el-checkbox v-model="form.filterable" data-test="field-filterable">可筛选</el-checkbox>
          <el-checkbox v-model="form.exportable" data-test="field-exportable">可导出</el-checkbox>
          <el-checkbox v-model="form.importable" data-test="field-importable">可导入</el-checkbox>
          <el-checkbox v-model="form.visible_to_staff" data-test="field-visible-staff">普通员工可见</el-checkbox>
        </div>
      </el-form-item>
      <el-form-item label="可见角色">
        <el-select
          v-model="form.visible_roles"
          data-test="field-visible-roles"
          multiple
          collapse-tags
          placeholder="留空 = 所有有 BOM 查看权限的角色"
          style="width: 100%"
        >
          <el-option
            v-for="role in roleOptions"
            :key="role.value || role.role_key"
            :label="role.label || role.name || role.value || role.role_key"
            :value="role.value || role.role_key"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="业务范围">
        <el-input v-model="form.business_scope" data-test="field-business-scope" placeholder="默认 bom_items（BOM 子件明细）" maxlength="60" />
      </el-form-item>
      <el-form-item label="排序">
        <el-input-number v-model="form.sort_order" :min="-9999" :max="99999" controls-position="right" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="formVisible = false">取消</el-button>
      <el-button type="primary" :loading="saving" data-test="field-save" @click="saveField">保存字段</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.custom-fields-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.custom-fields-tip { color: #909399; font-size: 12px; line-height: 1.5; }
.field-switches { display: flex; flex-wrap: wrap; gap: 2px 14px; }
.custom-field-form { padding-right: 8px; }
</style>
