"""升级前数据库备份测试。

背景：桌面端升级只替换程序文件，用户数据库留在数据目录；如果新版结构迁移在
老库上失败，必须有一份升级前的完整副本可以人工回退（对应任务书"数据库升级前
自动备份、升级失败可以恢复"）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from app import database


def _make_db(path: Path, rows: int = 3) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, name TEXT)")
        conn.executemany("INSERT INTO demo (name) VALUES (?)", [(f"row-{i}",) for i in range(rows)])
        conn.commit()
    finally:
        conn.close()


def test_backup_created_when_version_changes(tmp_path, monkeypatch):
    db_path = tmp_path / "erp.db"
    _make_db(db_path, rows=5)
    monkeypatch.setattr(database, "_sqlite_db_path", lambda: db_path)

    target = database.backup_before_upgrade("9.9.9", data_dir=tmp_path)

    assert target is not None and target.is_file()
    assert target.parent == tmp_path / "backups"
    # 备份必须是可用的完整库，不是空文件
    conn = sqlite3.connect(str(target))
    try:
        assert conn.execute("SELECT COUNT(*) FROM demo").fetchone()[0] == 5
    finally:
        conn.close()
    assert (tmp_path / ".schema-version").read_text(encoding="utf-8").strip() == "9.9.9"


def test_same_version_does_not_backup_again(tmp_path, monkeypatch):
    db_path = tmp_path / "erp.db"
    _make_db(db_path)
    monkeypatch.setattr(database, "_sqlite_db_path", lambda: db_path)

    assert database.backup_before_upgrade("1.0.0", data_dir=tmp_path) is not None
    # 同一版本重复启动不应不断增加备份
    assert database.backup_before_upgrade("1.0.0", data_dir=tmp_path) is None
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_no_database_no_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "_sqlite_db_path", lambda: tmp_path / "missing.db")
    assert database.backup_before_upgrade("1.0.0", data_dir=tmp_path) is None
    assert not (tmp_path / "backups").exists()
