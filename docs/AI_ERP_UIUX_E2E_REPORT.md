# AI-ERP 4.0 E2E 验收报告

## 1. 环境

- 前端：`cd frontend && npm run dev -- --port 5173`（Vite 开发服务）
- 后端：`cd backend && .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000`
- 账号：`admin / admin123`
- 浏览器：内置浏览器自动化（Chromium），逐项截图留档于 `docs/uiux-screenshots/`

## 2. 实机验收项

| # | 场景 | 结果 | 证据 |
| --- | --- | --- | --- |
| 1 | 登录 admin 进入经营看板 | PASS | `after-dashboard-light.jpg` |
| 2 | 侧栏显示 12 个一级分组（质量分组在阶段三合并后出现） | PASS | `after-dashboard-light.jpg`；未合并 #38 前为 11 组，属于依赖未到位，非缺陷 |
| 3 | 顶栏主题切换，`html[data-theme]` 变为 `dark`，页面深色且文字可读 | PASS | `after-workbench-light.jpg`、`after-workbench-dark.jpg` |
| 4 | 我的工作台展示待审批/未读消息/风险/AI 建议/最近访问 | PASS | `after-workbench-light.jpg` |
| 5 | 专业库存明细按仓库分组，出现分组标题行 | PASS | `inventory_grouped.jpg` |
| 6 | 库存页右下角 AI 助手按钮打开只读面板，提示「只读分析」 | PASS | `ai_panel_open.jpg` |
| 7 | 无权限页面不出现在侧栏/搜索 | 由 `meta.perm` 过滤 + 后端 403 保证 | 代码路径 `utils/nav.js`、`backend/app/deps.py` |

说明：第 3 次验证时库存表格最初无数据，原因是本地后端进程仍在旧代码（未重启加载 `pro-data` 路由），重启后接口恢复 `200`；这属于本地环境问题，不是代码缺陷，已在报告中如实记录。

## 3. 后端接口测试

- 新增：`backend/tests/test_global_search.py`（4 个用例）
  - 空关键字不返回分组
  - 商品与批次命中并返回正确跳转参数
  - 生产工单命中并带状态中文
  - 销售角色看不到生产工单（权限过滤）
- 运行：`cd backend && .venv\Scripts\python.exe -m pytest -q tests/test_global_search.py` → **4 passed**
- 全量回归：由 PR 的 GitHub Actions 执行（`backend tests` 与 Windows/Python 3.8 作业），结果见交付报告。

## 4. 未执行项（不伪造）

1. **Playwright 套件**：仓库有 `frontend/e2e` 基础用例，但本地未启动完整 E2E 流程，CI 也未配置 E2E 作业；本轮使用浏览器自动化逐项验证代替。
2. **移动端真机**：未做 iOS/Android 真机验证，仅按断点做了 CSS 降级。
3. **权限矩阵全组合**：只验证了管理员与销售角色的搜索差异，未穷举全部角色 × 页面。

## 5. 建议补充的自动化用例

- 登录 → 打开 3 个页签 → 切换 → 关闭 → 断言筛选 query 保留。
- 深色模式下进入库存/采购/BOM 页，断言表头与金额对比度。
- 无 `quality:view` 角色登录，断言侧栏无「质量管理」、直接访问 `/quality` 被拦截。
- 库存分组切换后断言分组标题数量等于当前页仓库数。
