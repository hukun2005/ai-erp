# PRO ERP UI/UX 与移动端（PR-10 / G-15）

- 基线：main `3c2e854`（PR-09 合并后）
- 分支：`feat/pro-erp-ui-ux-mobile`
- 目标（G-15）：页内标签、统一单据详情抽屉、移动端高频场景可用

---

## 1. 交付内容

| 能力 | 组件/文件 | 说明 |
|---|---|---|
| 统一单据详情抽屉 | `frontend/src/components/DocDetailDrawer.vue` | 一个抽屉渲染任意已登记单据；手机端自动全屏 |
| 详情配置注册表 | `frontend/src/utils/docDetailRegistry.js` | 声明式登记 9 种单据的数据源、摘要字段、明细列与金额汇总 |
| 页内标签 | `frontend/src/components/PageTabs.vue` | 二级视图切换 + 数量徽标 + 可选 URL 同步 |
| 手机底部快捷导航 | `frontend/src/components/MobileTabBar.vue` | 待办 / 审批 / 库存 / 领料 / 采购 / 销售 6 个高频入口 |
| 响应式断点 | `frontend/src/composables/useBreakpoint.js` | 全站共享一个 resize 监听：<=768 手机、769–1200 平板、>1200 桌面 |
| 表格手机卡片视图 | `frontend/src/components/ProTable.vue` | 手机端把表格行渲染为卡片，不压缩金额列 |
| 全局移动端样式 | `frontend/src/styles/main.css` | 页面边距、弹层宽度、分页换行、标签换行 |

---

## 2. 页面接入情况（有证据）

| 页面 | 改动 | 证据 |
|---|---|---|
| 待办审批 `Approvals.vue` | 单据类型筛选改为页内标签（带待办数量徽标）；新增「详情」按钮打开统一抽屉 | 标签数量来自后端 `pending.stats`，不是前端估算 |
| 采购申请 `Requisitions.vue` | 详情抽屉换为 `DocDetailDrawer`（`purchase_requisition`） | 删除原 40 行自定义抽屉 |
| 库存调拨 `Transfers.vue` | 详情抽屉换为 `DocDetailDrawer`（`transfer`） | 原详情字段全部保留在注册表 |
| 库存调整 `StockAdjustments.vue` | 详情抽屉换为 `DocDetailDrawer`（`stock_adjustment`） | 原详情字段全部保留在注册表 |
| 主框架 `MainLayout.vue` | 手机端隐藏桌面多页签、显示底部快捷导航、顶栏精简 | `isMobile` 断点 768 |

统一抽屉在审批中心额外覆盖：销售订单、采购订单、销售出库、销售退货、采购退货、盘点单（审批中心原本只能看列表摘要，现在可直接看单据详情）。

---

## 3. 交互契约（可验证）

1. **详情一致性**：同一张单据在业务页与审批中心打开的字段、明细列、金额口径完全相同，均来自同一份注册表配置。
2. **状态双通道**：状态用 `StatusTag`（文字 + 颜色）渲染，不依赖颜色单独表达。
3. **手机高频入口**：底部导航只渲染当前账号有权限的入口；无权限入口不出现（与桌面导航同一 `hasPerm` 口径）。
4. **不溢出**：手机 390×844 下页面横向滚动宽度不超过视口 1px。
5. **页内标签**：切换后可通过 `?type=xxx` 恢复；数量徽标为 0 时不显示，避免噪音。

---

## 4. 验收证据

- 前端构建：`cd frontend && npm run build` → **成功**（2429 modules，无报错）。
- 端到端（真实后端，无 mock）：`frontend/e2e/mobile-layout.spec.js`
  - `底部快捷导航固定显示，6 个高频入口可切换且无横向溢出`
  - `窄屏导航抽屉可打开与关闭`
- 断言点：`.mobile-tabbar` 可见、桌面 `.page-tabs` 不存在、`/inventory`、`/approvals` 可切换、`.page-tabs-inline` 可见、`scrollWidth - innerWidth <= 1`。

---

## 5. 未完成与限制（如实登记，不声称全量完成）

| 事项 | 现状 | 计划 |
|---|---|---|
| 其余单据页（销售订单、采购订单、入库、出库、盘点、报价等）仍保留各自详情抽屉 | 这些页面有页面专属交互（信用特批、发货进度、盘点实盘录入、扫码），直接替换会丢功能 | 逐页评估后迁移；统一抽屉已支持 `prefetched` 与 `footer` 插槽，可渐进接入 |
| 移动端只验证了 390×844 | 未覆盖平板横屏与小屏安卓机型 | 后续补 375×667、768×1024 两档 |
| 移动端表格（非 `ProTable` 页面）仍是横向滚动 | 全局样式保证不压缩金额列 | 视使用频率决定是否补卡片视图 |
| 字段权限联动脱敏（PR-09 §6） | 未在本 PR 处理 | 与字段配置联动单独 PR |

> 结论：G-15 的「统一抽屉 + 页内标签 + 手机高频导航」三项能力已落地并有构建与 E2E 证据；「全量页面迁移」未完成，按上表逐页推进，不计入本 PR 完成项。
