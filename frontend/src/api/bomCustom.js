import http from './http'

/**
 * BOM 企业自定义字段与表格列视图接口。
 * 统一走既有 axios 客户端（鉴权、错误提示、401/403 处理与其它业务接口一致）。
 */
export const bomCustomApi = {
  fields: (params = {}) => http.get('/bom-custom/fields', { params }),
  createField: (data) => http.post('/bom-custom/fields', data),
  updateField: (id, data) => http.put(`/bom-custom/fields/${id}`, data),
  deleteField: (id) => http.delete(`/bom-custom/fields/${id}`),
  values: (bomId) => http.get(`/bom-custom/values/${bomId}`),
  saveValues: (bomId, data) => http.put(`/bom-custom/values/${bomId}`, data),
  views: () => http.get('/bom-custom/views'),
  createView: (data) => http.post('/bom-custom/views', data),
  updateView: (id, data) => http.put(`/bom-custom/views/${id}`, data),
  deleteView: (id) => http.delete(`/bom-custom/views/${id}`),
  duplicateView: (id) => http.post(`/bom-custom/views/${id}/duplicate`),
  setDefaultView: (id, isDefault = true) => http.post(`/bom-custom/views/${id}/default`, { is_default: isDefault }),
}
