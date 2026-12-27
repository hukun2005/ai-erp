# 前端质量治理与 UI/UX 精修（8.0 补充）

## 1. ESLint 工具链

- 新增 `frontend/eslint.config.js`（ESLint 9 Flat Config）：
  - `@eslint/js` 推荐规则 + `eslint-plugin-vue` `flat/recommended`。
  - 聚焦正确性门禁：`no-unused-vars`（忽略 `_` 前缀与 catch 变量）、`no-undef`、`no-constant-binary-expression`、Vue 关键规则（`no-mutating-props`、`no-dupe-keys`、`no-template-shadow`、`require-explicit-emits` 等）。
  - 仅关闭纯格式类 Vue 规则（属性换行/缩进/自闭合等），不关闭正确性规则。
- `npm run lint` 已清零存量 98 个问题：移除未使用导入/死代码、修复 `Receivables.vue` 缺失 `ElMessageBox` 导入、修复 `ProTable.vue` 未声明 `export` emit、修复模板 `v-for` 变量遮蔽与电子表格组件 prop/computed 命名冲突、`Number(...) ?? 100` 常量空值表达式等。

## 2. TypeScript 检查工具链

- 新增 `typescript` + `vue-tsc` + `frontend/tsconfig.json`（`allowJs: true`、`checkJs: false`、`noEmit: true`、`skipLibCheck: true`），对 `.js/.vue/.ts` 执行 `vue-tsc --noEmit` 类型/模板检查。
- `npm run typecheck` 通过；渐进式迁移到 TS 时可直接将 `checkJs`/`strict` 逐目录开启。

## 3. CI 门禁

`.github/workflows/ci.yml` 前端 job 新增：
1. `npm run lint`
2. `npm run typecheck`
3. `npm run test:unit`
4. `npm run build`

## 4. 全局 UI/UX 精修

不新增业务中心、不改变业务架构与审批流程，仅做全局可用性与可访问性提升：

- **键盘无障碍**：`MainLayout.vue` 增加「跳到主要内容」跳转链接（仅聚焦显示），主内容区 `id="erp-main-content"` 可聚焦。
- **表单错误定位**：统一 `.el-form-item.is-error` 标签颜色/字重与输入框、文本域、选择器错误边框，错误字段更醒目。
- **空数据/加载一致性**：统一表格空数据最小高度与提示文字颜色/行高，减少空表格高度抖动。
- **移动端响应式**：
  - 操作区在窄屏换行并左对齐，PageHeader 操作区占满可用宽度；
  - 弹窗限制 88vh 高度并内部滚动，长表单不被撑出屏幕；
  - 抽屉在手机端全宽显示，消息框不超过 92vw；
  - 常规按钮触控目标 ≥36px，表格内小按钮 ≥32px，降低误触。
- **减少动效**：沿用既有 `prefers-reduced-motion` 规则。

## 5. 验证结果

- `npm run lint`：0 error / 0 warning
- `npm run typecheck`：通过（exit 0）
- `npm run test:unit`：18 pass / 0 fail
- `npm run build`：通过
- Playwright 全量 E2E 由 CI `e2e` job 在真实后端 + 真实浏览器回归。
