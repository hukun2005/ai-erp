# SQLite → PostgreSQL 数据迁移报告

- 生成时间：2027-01-01T21:33:23
- 结果：PASS（校验通过）
- 源库：`C:\Users\hukun\Documents\Trae-CN\temp_20261226_02\ai-erp\backend\erp.db`（5509120 字节，表 201 张，记录 2059 行）
- 目标库：`ai_erp_migrated2` @ `127.0.0.1:55432`（Alembic 2e367ef6b145）

## 源库备份

- 备份文件：`C:\Users\hukun\AppData\Local\Temp\pg16\sqlite-backup\sqlite-backup-20270101-213316.db`
- SHA-256：`5a274d88bfe94f6828e6299d472629d6e20bbcc46e2a12d19bc65de03b2b2c1f`
- 完整性：ok

## 校验结果

- 逐表校验：201 张表
- 外键孤儿：0 项
- 不一致问题：0 项

## 业务一致性校验

| 检查项 | 源库 | 目标库 | 结果 |
|---|---|---|---|
| stock_balance_total | {'balance': 2999.0, 'logs': 2999.0} | {'balance': 2999.0, 'logs': 2999.0} | 通过 |
| voucher_totals | {'count': 0, 'debit': 0.0, 'credit': 0.0} | {'count': 0, 'debit': 0.0, 'credit': 0.0} | 通过 |
| users | {'count': 6, 'distinct_username': 6} | {'count': 6, 'distinct_username': 6} | 通过 |
