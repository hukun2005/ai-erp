/**
 * 智能文档导入上传扩展：复用同一个 axios 实例与 multipart 上传协议。
 *
 * 不修改共享 api/index.js：仅在原 upload 基础上增加可选的入口预选业务类型
 * （module 表单字段，后端默认空字符串保持自动识别）与上传进度回调。
 */
import { documentImportApi } from '../api'
import http from '../api/http'

export function uploadDocumentImportFiles(files, options = {}) {
  const { allowDuplicate = false, module: targetModule = '', onProgress = null } = options
  if (!targetModule && typeof onProgress !== 'function') {
    return documentImportApi.upload(files, allowDuplicate)
  }
  const form = new FormData()
  for (const file of files) form.append('files', file)
  if (allowDuplicate) form.append('allow_duplicate', 'true')
  if (targetModule) form.append('module', targetModule)
  return http.post('/document-import/upload', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
    onUploadProgress: (event) => {
      if (typeof onProgress !== 'function' || !event.total) return
      onProgress(Math.min(99, Math.max(0, Math.round((event.loaded / event.total) * 100))))
    },
  })
}

/** 原文件下载 / 查看：沿用 document:view 权限与任务归属校验。 */
export function fetchDocumentImportOriginalFile(taskId) {
  return http.get(`/document-import/tasks/${taskId}/file`, {
    responseType: 'blob',
    timeout: 60000,
  })
}
