# AI-ERP 4.0 设计系统

来源文件：`frontend/src/styles/tokens.css`、`frontend/src/styles/main.css`、`frontend/src/constants/status.js`、`frontend/src/components/StatusTag.vue`、`frontend/src/stores/ui.js`。

## 1. 使用方式

```html
<!-- 主题：light / dark；密度：compact / standard / loose -->
<html data-theme="light" data-density="compact">
```

- `styles/tokens.css`：唯一的变量来源，页面不允许再写死颜色与圆角。
- `styles/main.css`：基础排版、页面骨架、通用卡片/工具条、状态徽标、Element Plus 统一覆盖。
- `stores/ui.js`：持久化主题与密度（localStorage），挂载前应用到 `<html>`，避免闪白。
- 旧变量（`--brand`、`--bg`、`--text`、`--border` 等）保留为令牌别名，存量 60 个页面不需要改动即可跟随深浅色。

## 2. 令牌清单

### 2.1 字体
| 令牌 | 值 | 用途 |
| --- | --- | --- |
| `--erp-font-sans` | Inter / PingFang SC / Microsoft YaHei | 正文与界面 |
| `--erp-font-mono` | JetBrains Mono / Cascadia Mono / Consolas | 单据号、物料代码 |
| `--erp-font-size-xs`…`3xl` | 11 / 12 / 13 / 14 / 16 / 20 / 24 / 28 px | 字号阶梯 |
| `--erp-font-weight-*` | 400 / 500 / 600 / 700 | 字重 |
| `--erp-line-height-*` | 1.25 / 1.5 / 1.7 | 行高 |

数字列统一 `font-variant-numeric: tabular-nums`，金额/数量右对齐。

### 2.2 色彩
| 语义 | 令牌 | 浅色 | 深色 |
| --- | --- | --- | --- |
| 主色 | `--erp-primary` | `#2563EB` | `#60A5FA` |
| 辅助 | `--erp-accent` | `#7C3AED` | 同 |
| 成功 | `--erp-success` | `#15803D` | `#4ADE80` |
| 警告 | `--erp-warning` | `#B45309` | `#FBBF24` |
| 危险 | `--erp-danger` | `#B91C1C` | `#F87171` |
| 信息 | `--erp-info` | `#0E7490` | `#22D3EE` |
| 中性 | `--erp-neutral` | `#475569` | `#94A3B8` |

每个语义色配套 `-soft`（浅底）与 `-border`（描边），状态徽标只用这三件套，保证深浅色下对比度一致。

背景/文本：`--erp-bg-body`、`--erp-bg-canvas`、`--erp-bg-subtle`、`--erp-bg-hover`；`--erp-text-primary/secondary/tertiary/disabled`；`--erp-border-strong/base/subtle`。

### 2.3 间距 / 圆角 / 阴影
- 间距：`--erp-space-1`…`10` = 4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 px。
- 圆角：`xs 4`、`sm 6`、`md 8`、`lg 12`、`xl 16`、`pill 999`。
- 阴影：`xs`（卡片）、`sm`（悬浮）、`md`（浮层）、`lg`（抽屉/弹窗）。
- 焦点：`--erp-focus-ring`，键盘可达。

### 2.4 布局
| 令牌 | 值 |
| --- | --- |
| `--erp-sidebar-width` | 224px |
| `--erp-sidebar-width-collapsed` | 64px |
| `--erp-topbar-height` | 56px |
| `--erp-tabs-height` | 38px |
| `--erp-page-padding` | 20px（窄屏 12px） |

### 2.5 密度
| 模式 | 表格字号 | 单元格上下内边距 | 行高 | Element 组件高度 |
| --- | --- | --- | --- | --- |
| compact（默认） | 13px | 6px | 36px | 30px |
| standard | 13.5px | 9px | 44px | 32px |
| loose | 14px | 12px | 52px | 36px |

## 3. 状态系统（八态）

| 标准态 | 中文 | 色调 | 说明 |
| --- | --- | --- | --- |
| draft | 草稿 | neutral | 已创建未提交 |
| pending | 待审核 | warning | 等待审批 |
| approved | 已审核 | info | 审批通过，未开始执行 |
| running | 执行中 | primary | 已下达/已确认，正在执行 |
| partial | 部分完成 | warning | 部分收货、部分完工、部分付款 |
| completed | 已完成 | success | 业务闭环 |
| cancelled | 已取消 | neutral | 主动终止或作废 |
| exception | 异常 | danger | 驳回、超时、失败、逾期 |

规则：
1. **状态必须同时有文字**，`StatusTag` 不接受只传颜色的用法。
2. 模块状态码在 `constants/status.js` 的 `MODULE_STATUS` 中映射到八态；未登记的码按原始中文显示，颜色落到 neutral，**不猜测语义**。
3. 同一语义在所有模块颜色一致；模块特有文案（如「已入库」「已签收」）保留原文，颜色仍按标准态。
4. 新增模块状态时只改映射表，不新增颜色。

## 4. 组件规范

| 组件 | 规范 |
| --- | --- |
| 状态徽标 `StatusTag` | 圆角胶囊、6px 圆点 + 文字、22px 高（small 20px）；三档色调自动适配深浅色 |
| 卡片 | `--erp-bg-canvas` + 1px `--erp-border-base` + `--erp-radius-lg` + `--erp-shadow-xs` |
| 工具条 | `.erp-toolbar`：筛选、快速搜索、密度、列设置、刷新、主操作；换行不溢出 |
| 表格 | 表头 `--erp-table-header-bg`、数字右对齐、负数标红、代码列等宽字体、空/错/加载三态 |
| 弹窗 / 抽屉 | 统一 `--erp-radius-lg`，标题半粗，遮罩 `--erp-bg-mask` |
| 按钮 | 主按钮 `--erp-primary`，hover/active 有明确层级；危险操作二次确认 |

## 5. 响应式

| 断点 | 行为 |
| --- | --- |
| ≥1200px | 固定侧栏（可折叠 64px）、完整数据表格、页签栏 |
| 900–1200px | 侧栏收窄/收起，工具栏换行，表格保留横向滚动 |
| <900px | 侧栏抽屉；页面内边距 12px；高密度表格不压缩，关键页面使用卡片/详情视图 |

移动端优先支持：审批、待办、查询、扫码、拍照上传、质检与库存查询（沿用既有页面能力）。

## 6. 可访问性

- 状态不只靠颜色：徽标始终带文字。
- 键盘：`Ctrl/⌘ + K` 打开全局搜索，`/` 快速搜索，`Esc` 关闭浮层；焦点环使用 `--erp-focus-ring`。
- 尊重 `prefers-reduced-motion`，动画降级为 0.01ms。
- 图标按钮均带 `aria-label` 或 `title`。
