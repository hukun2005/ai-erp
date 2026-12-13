# AI-ERP 4.0 组件与能力报告

覆盖本轮新增/升级的组件：设计令牌与状态字典、`StatusTag`、`ProTable`（专业表格）、多页签、侧栏收藏、`MyWorkbench`、`AiContextPanel`、`CommandPalette`（全局搜索）。

## 1. ProTable（专业表格）

文件：`frontend/src/components/ProTable.vue`

| 要求 | 实现 | 说明 |
| --- | --- | --- |
| 紧凑 / 标准 / 宽松 | ✅ | 三档密度，写入 `localStorage`，与设计令牌联动 |
| 固定表头 | ✅ | 传入 `height` 后表头 sticky，表体滚动 |
| 冻结列 | ✅ | 列设置中选择左/右固定；物料代码、仓库默认左固定 |
| 列宽调整 | ✅ | 列设置输入宽度（60–600px） |
| 列顺序调整 | ✅ | 上移/下移 |
| 列显示隐藏 | ✅ | 勾选；隐藏列写回个人视图 |
| 多字段排序 | ✅ | 列头快速排序 + 列设置叠加（`field:asc,field2:desc`），服务端执行 |
| 多条件筛选 / 快速搜索 | ✅ | 页面工具栏（仓库/物料组/批次/状态/日期/关键字） |
| 分页 | ✅ | 服务端分页，20/50/100/200 |
| 服务端排序与筛选 | ✅ | 后端 `sort_by`、筛选参数，前端不拉全量 |
| 批量选择 / 批量操作 | ✅ | 选中条数条 + `batch-actions` 插槽（库存批量冻结等） |
| 分组 | ✅ | `groupBy` 对当前页分组并插入小标题与条数；不改变服务端分页口径 |
| 数量与金额汇总 | ✅ | 页面 `summary`（行级金额相加、订单级金额按订单去重） |
| Excel 导入导出 | 部分 | 导出沿用各页服务端导出（同筛选/排序/字段权限）；导入走「数据交换 / 智能文档导入」，表格不重复做导入 |
| 保存个人视图 / 共享视图 | ✅ / 部分 | 个人默认视图 ✅；共享视图由视图中心维护（`level_type`），表格内未单独放入口 |
| 权限控制 | ✅ | 成本/金额字段按权限脱敏，接口返回 `None` + `cost_masked`，前端显示「无权限」 |
| 加载 / 错误 / 空状态 | ✅ | 加载遮罩、错误告警 + 重试、`el-empty` |
| 大数据量虚拟滚动 | ✖ | 未接入 `el-table-v2`；当前依靠服务端分页控制单页数据量 |
| 数字格式 | ✅ | `money` 2 位、`quantity/number` 最多 4 位、`percent` 2 位；负数标红；空值显示「—」 |

限制（诚实说明）：
1. 分组只作用于当前页，跨页分组统计以后端 `group_by` 为准，本轮未加。
2. 虚拟滚动未实现，超大结果集请用筛选 + 分页 + 导出。
3. 共享视图的创建/编辑入口仍在「个性化与显示配置」，表格不重复实现。

## 2. 状态字典与 StatusTag

- `constants/status.js`：八态、模块映射、`statusMeta()`、`statusOptionsFor()`。
- `components/StatusTag.vue`：颜色 + 文字双通道，`module` 决定映射，`size` 控制大小。
- ProTable 状态列自动使用 `StatusTag`，页面不再各自写 `el-tag` 颜色。

## 3. 多页签与页面状态

文件：`frontend/src/stores/tabs.js`、`layouts/MainLayout.vue`

- 打开页面即生成页签，保存 `fullPath`，筛选 query 不丢。
- 切换页签使用 `<keep-alive :max="10">` 保留页面状态（筛选、分页、展开行）。
- 关闭页签时该路径缓存版本 +1，下次打开是干净页面，不会看到旧数据。
- 支持「刷新当前页 / 关闭其他 / 关闭全部」，固定首页签不可关闭。
- 最多 12 个页签，超出时自动淘汰最早的非固定页签。

## 4. 侧栏收藏

文件：`utils/nav.js`、`components/SideNav.vue`

- 每个菜单悬停出现星标，点击收藏/取消；上限 8 个，超出淘汰最早。
- 「收藏」区在侧栏顶部，仅显示当前账号仍有权限的页面。
- 收藏状态存 `localStorage`，刷新与重启后保留。

## 5. 我的工作台

文件：`views/MyWorkbench.vue`，路由 `/my-workbench`

| 区块 | 数据来源 |
| --- | --- |
| 我的待审批 | `GET /api/approvals/pending` |
| 未读消息 | `GET /api/inbox`、`/api/inbox/unread-count` |
| 风险事项 | `GET /api/risk-radar` |
| AI 建议 | `GET /api/ai/insights` |
| 最近访问 | 当前打开的页签 |

- 逐模块容错：单个接口失败只提示模块名，不拖垮整页。
- 所有数字可点击进入对应列表，不在前端硬编码统计。

## 6. AI 页面上下文助手

文件：`components/AiContextPanel.vue`，路由通过 `meta.aiContext` 声明：

`quotations / sales-orders → sales`、`purchase-orders / purchase-settlement → purchase`、`inventory / pro-inventory → inventory`、`production / production-center → production`、`boms / bom-workspace → bom`、`finance / receivables / payables → finance`、`quality → quality`。

- 打开时读取风险雷达与未读消息（均受后端权限控制）。
- 同时展示该页面的「排查清单」，清单是通用方法，明确与业务数据分开。
- **只读**：没有直接改单/审批按钮；高风险动作必须回到业务页面走审批。
- AI 模型未接入时不生成推测结论，只展示规则与真实数据。

## 7. 全局搜索（CommandPalette）

- 支持物料、客户、供应商、销售/采购订单、入库单、生产工单、批次。
- 分类分组、最近搜索（≤6 条）、最近访问、快捷操作。
- 只返回当前角色有权限的类别；`path/query` 由后端给出，前端不猜路由。
- 快捷键：`Ctrl/⌘ + K` 打开，`/` 快速搜索，↑↓ 选择，Enter 跳转。

## 8. 复用而非重建

| 能力 | 复用的既有模块 |
| --- | --- |
| 列配置 / 视图 | 动态视图中心 `/api/view-config/*` |
| 字段权限 | 字段目录 `/api/field-registry/*` |
| 打印 | 打印中心 / 单据模板 |
| OCR | 智能单据中心、智能文档导入 |
| 审批 / 消息 / 风险 | 既有 `/api/approvals`、`/api/inbox`、`/api/risk-radar` |
