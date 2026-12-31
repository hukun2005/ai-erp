/**
 * 工作台待办聚合规则：
 * - 只聚合显式声明相同 dedupeKey 的待办（同一实际业务事件、同一动作阶段）；
 * - 不同业务对象、不同状态/审批节点/动作、不同任务类型不会仅因名称相近被合并；
 * - 合并后保留各业务中心来源标签，点击仍进入主入口，权限裁剪在聚合前完成。
 */
export function workbenchTaskIdentity(item) {
  if (item?.dedupeKey) return String(item.dedupeKey)
  return [
    item?.objectType || '',
    item?.objectId ?? '',
    item?.taskType || item?.key || '',
    item?.status || '',
    item?.action || '',
    item?.node || '',
  ].join(':')
}

export function dedupeWorkbenchTasks(entries = []) {
  const merged = new Map()
  for (const item of entries) {
    const identity = workbenchTaskIdentity(item)
    const sources = [...(item.relatedSources || [])]
    const existing = merged.get(identity)
    if (!existing) {
      merged.set(identity, {
        ...item,
        identity,
        relatedSources: sources,
        sourceKeys: [item.key],
      })
      continue
    }
    existing.relatedSources = [...new Set([...existing.relatedSources, ...sources])]
    existing.sourceKeys = [...new Set([...existing.sourceKeys, item.key])]
    // 同一任务优先保留主入口，计数以较大值兜底避免来源间轻微延迟导致少报
    if (Number.isFinite(Number(item.__count)) && Number(item.__count) > Number(existing.__count || 0)) {
      existing.__count = Number(item.__count)
    }
  }
  return [...merged.values()]
}
