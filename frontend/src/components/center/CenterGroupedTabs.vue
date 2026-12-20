<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowDown, Check } from '@element-plus/icons-vue'

const props = defineProps({
  tabs: { type: Array, required: true },
  groups: { type: Array, required: true },
  modelValue: { type: String, required: true },
  ariaLabel: { type: String, default: '功能标签' },
})
const emit = defineEmits(['update:modelValue'])

const rootEl = ref(null)
const openGroup = ref('')
const triggerEls = {}
const itemEls = {}

const pinnedTabs = computed(() => props.tabs.filter((tab) => tab.pinned))
const groupedTabs = computed(() =>
  props.groups
    .map((group) => ({
      ...group,
      items: props.tabs.filter((tab) => !tab.pinned && tab.group === group.key),
    }))
    .filter((group) => group.items.length),
)
const activeTab = computed(() => props.tabs.find((tab) => tab.name === props.modelValue) || null)
const activeGroup = computed(() => (activeTab.value?.pinned ? '' : activeTab.value?.group || ''))

function isGroupActive(group) {
  return activeGroup.value === group.key
}

function select(name) {
  openGroup.value = ''
  if (name !== props.modelValue) emit('update:modelValue', name)
}

function toggleGroup(key) {
  openGroup.value = openGroup.value === key ? '' : key
}

function onDocumentPointer(event) {
  if (!openGroup.value) return
  if (rootEl.value && !rootEl.value.contains(event.target)) openGroup.value = ''
}

onMounted(() => document.addEventListener('pointerdown', onDocumentPointer, true))
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocumentPointer, true)
  for (const key of Object.keys(itemEls)) delete itemEls[key]
})

function itemKey(groupKey, name) {
  return `${groupKey}:${name}`
}

function setItemEl(groupKey, name, el) {
  const key = itemKey(groupKey, name)
  if (el) itemEls[key] = el
  else delete itemEls[key]
}

async function openAndFocus(group) {
  openGroup.value = group.key
  await nextTick()
  const target = group.items.find((item) => item.name === props.modelValue) || group.items[0]
  if (target) itemEls[itemKey(group.key, target.name)]?.focus()
}

function onTriggerKeydown(event, group) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    openAndFocus(group)
  } else if (event.key === 'Escape' && openGroup.value === group.key) {
    event.preventDefault()
    openGroup.value = ''
  }
}

async function closeAndRestoreFocus(groupKey) {
  openGroup.value = ''
  await nextTick()
  triggerEls[groupKey]?.focus()
}

function onItemClick(event, group, item) {
  select(item.name)
  // 键盘激活后把焦点还给分组触发按钮，鼠标点击则保持自然焦点。
  if (event.detail === 0) closeAndRestoreFocus(group.key)
}

function onMenuKeydown(event, group) {
  const nodes = group.items.map((item) => itemEls[itemKey(group.key, item.name)]).filter(Boolean)
  const index = nodes.indexOf(document.activeElement)
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    nodes[(index + 1 + nodes.length) % nodes.length]?.focus()
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    nodes[(index - 1 + nodes.length) % nodes.length]?.focus()
  } else if (event.key === 'Home') {
    event.preventDefault()
    nodes[0]?.focus()
  } else if (event.key === 'End') {
    event.preventDefault()
    nodes[nodes.length - 1]?.focus()
  } else if (event.key === 'Escape') {
    event.preventDefault()
    closeAndRestoreFocus(group.key)
  } else if (event.key === 'Tab') {
    openGroup.value = ''
  }
}

watch(
  () => props.modelValue,
  () => {
    openGroup.value = ''
  },
)
</script>

<template>
  <nav ref="rootEl" class="cgt" :aria-label="ariaLabel">
    <div class="cgt-row">
      <button
        v-for="tab in pinnedTabs"
        :key="tab.name"
        type="button"
        class="cgt-tab cgt-pinned"
        :class="{ 'is-active': modelValue === tab.name }"
        :aria-current="modelValue === tab.name ? 'page' : undefined"
        :data-tab-name="tab.name"
        @click="select(tab.name)"
      >
        {{ tab.label }}
      </button>
      <span v-if="pinnedTabs.length && groupedTabs.length" class="cgt-divider" aria-hidden="true"></span>
      <div v-for="group in groupedTabs" :key="group.key" class="cgt-group" :data-group-name="group.key">
        <button
          :ref="(el) => (triggerEls[group.key] = el)"
          type="button"
          class="cgt-tab cgt-group-trigger"
          :class="{ 'is-active': isGroupActive(group), 'is-open': openGroup === group.key }"
          aria-haspopup="menu"
          :aria-expanded="openGroup === group.key ? 'true' : 'false'"
          :aria-controls="`cgt-menu-${group.key}`"
          :title="group.hint || group.label"
          :data-group-trigger="group.key"
          @click="toggleGroup(group.key)"
          @keydown="onTriggerKeydown($event, group)"
        >
          <span>{{ group.label }}</span>
          <span v-if="isGroupActive(group)" class="cgt-active-child">{{ activeTab?.label }}</span>
          <el-icon class="cgt-caret"><ArrowDown /></el-icon>
        </button>
        <ul
          v-show="openGroup === group.key"
          :id="`cgt-menu-${group.key}`"
          class="cgt-menu"
          role="menu"
          :aria-label="group.label"
          :data-group-menu="group.key"
          @keydown="onMenuKeydown($event, group)"
        >
          <li v-if="group.hint" class="cgt-menu-hint" role="presentation">{{ group.hint }}</li>
          <li v-for="item in group.items" :key="item.name" role="none">
            <button
              :ref="(el) => setItemEl(group.key, item.name, el)"
              type="button"
              role="menuitemradio"
              :aria-checked="modelValue === item.name ? 'true' : 'false'"
              class="cgt-item"
              :class="{ 'is-active': modelValue === item.name }"
              :data-tab-name="item.name"
              tabindex="-1"
              @click="onItemClick($event, group, item)"
            >
              <span class="cgt-item-label">{{ item.label }}</span>
              <el-icon v-if="modelValue === item.name" class="cgt-item-check"><Check /></el-icon>
            </button>
          </li>
        </ul>
      </div>
    </div>
  </nav>
</template>

<style scoped>
.cgt {
  position: relative;
  min-width: 0;
}
.cgt-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  row-gap: 8px;
  padding: 4px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  background: var(--erp-bg-canvas);
}
.cgt-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: var(--erp-radius-md);
  background: transparent;
  color: var(--erp-text-secondary);
  font-family: inherit;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
}
.cgt-tab:hover {
  background: var(--erp-bg-hover);
  color: var(--erp-text-primary);
}
.cgt-tab.is-active {
  border-color: var(--erp-primary-border);
  background: var(--erp-primary-soft);
  color: var(--erp-primary);
  font-weight: 600;
}
.cgt-tab:focus-visible {
  outline: 2px solid var(--erp-primary);
  outline-offset: 2px;
}
.cgt-divider {
  width: 1px;
  height: 18px;
  margin: 0 2px;
  background: var(--erp-border-base);
}
.cgt-group {
  position: relative;
}
.cgt-group-trigger.is-open {
  background: var(--erp-bg-hover);
  color: var(--erp-text-primary);
}
.cgt-active-child {
  font-size: 12px;
  font-weight: 600;
  color: var(--erp-primary);
}
.cgt-caret {
  font-size: 12px;
  transition: transform 0.16s ease;
}
.cgt-group-trigger.is-open .cgt-caret {
  transform: rotate(180deg);
}
.cgt-menu {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 30;
  min-width: 216px;
  max-width: min(320px, calc(100vw - 32px));
  max-height: min(60vh, 360px);
  margin: 0;
  padding: 6px;
  overflow-y: auto;
  list-style: none;
  background: var(--erp-bg-canvas);
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  box-shadow: var(--erp-shadow-lg);
}
.cgt-menu-hint {
  padding: 4px 10px 6px;
  color: var(--erp-text-tertiary);
  font-size: 12px;
}
.cgt-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: var(--erp-radius-md);
  background: transparent;
  color: var(--erp-text-primary);
  font-family: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.cgt-item:hover {
  background: var(--erp-bg-hover);
}
.cgt-item.is-active {
  background: var(--erp-primary-soft);
  color: var(--erp-primary);
  font-weight: 600;
}
.cgt-item:focus-visible {
  outline: 2px solid var(--erp-primary);
  outline-offset: -2px;
}
.cgt-item-check {
  color: var(--erp-primary);
  font-size: 13px;
}
@media (max-width: 720px) {
  .cgt-group {
    position: static;
  }
  .cgt-menu {
    right: 0;
    left: 0;
    min-width: 0;
    max-width: none;
  }
  .cgt-active-child {
    display: none;
  }
}
@media (prefers-reduced-motion: reduce) {
  .cgt-caret {
    transition: none;
  }
}
</style>
