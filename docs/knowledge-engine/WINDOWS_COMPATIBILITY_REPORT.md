# WINDOWS_COMPATIBILITY_REPORT

## 1. 目标平台

- Windows 7 SP1 x64（受限，见第 4 节）
- Windows 10 x64
- Windows 11 x64

## 2. 代码层兼容

- 后端全部保持 Python 3.8 兼容语法：`from __future__ import annotations`、`Optional/List/Dict`、无 `X | None`、无 `match`、无 `dict1 | dict2`。
- `python scripts/check_py38_compat.py` 通过（退出码 0）。
- 新增依赖：无。未引入 numpy / pandas / scikit-learn 等重型库，产能计算仅用 `math` 标准库。
- 新增前端依赖：无，仅使用 Element Plus 现有组件。

## 3. 数据与运行

- 新增 7 张表由 `Base.metadata.create_all` 自动创建，不依赖迁移工具，SQLite 老库直接升级。
- 日期计算全部使用 `datetime`，不依赖时区数据库或系统区域格式；工作日历使用 `YYYY-MM-DD` 字符串比较。
- 数值统一 4 位小数，避免浮点误差；不使用平台相关的本地化格式。

## 4. Windows 7 说明

- 生产协同前端沿用原有 Vite 构建产物，Windows 7 浏览器（Chrome 108 及以下）兼容性由既有 CI job 校验；该 job 不阻塞本次合并。
- 后端 Python 3.8 job 在 CI 中执行语法兼容检查（约 20 分钟），不阻塞合并判断，但本地已通过。

## 5. 构建验证

- 后端：`python -m pytest tests -q`（见 E2E 报告）。
- 前端：`npm run build` 成功，产物正常。
- Python 3.8 兼容：`check_py38_compat.py` 退出码 0。

## 6. 已知限制

- 无设备 PLC / 工业网关接口，产能只能来自 ERP 与人工记录。
- 单租户架构，没有租户表；多企业部署需数据库级隔离。
- 浏览器端性能依赖数据量，样本/模型列表默认限制 500 条并支持筛选。
