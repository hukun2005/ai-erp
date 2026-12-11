"""备份与恢复验收：真实 SQLite online backup + zip 打包 + 写回恢复。

不依赖 Windows GUI，直接验证「升级/恢复前数据库能备份、备份能完整恢复」这一核心能力。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.services import backup


class _EngineStub:
    def __init__(self):
        self.disposed = 0

    def dispose(self):
        self.disposed += 1


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_file = data_dir / "erp.db"
    uploads = data_dir / "uploads"
    uploads.mkdir()

    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO customers (name) VALUES ('升级前客户')")
    conn.commit()
    conn.close()

    engine = _EngineStub()
    monkeypatch.setattr(backup, "DATA_DIR", data_dir)
    monkeypatch.setattr(backup, "_db_path", lambda: db_file)
    monkeypatch.setattr(backup, "engine", engine)
    monkeypatch.setattr(
        backup.settings, "UPLOAD_DIR", uploads, raising=False
    )
    return {"db": db_file, "uploads": uploads, "engine": engine, "data_dir": data_dir}


def _names(db_file):
    conn = sqlite3.connect(str(db_file))
    try:
        return [row[0] for row in conn.execute("SELECT name FROM customers ORDER BY id")]
    finally:
        conn.close()


def test_backup_and_restore_roundtrip(env):
    (env["uploads"] / "photo.txt").write_text("原始附件", encoding="utf-8")

    info = backup.create_backup()
    assert info["name"].endswith(".zip")
    assert info["size"] > 0
    assert backup.list_backups()[0]["name"] == info["name"]

    # 模拟升级/误操作：写入新数据并改坏附件
    conn = sqlite3.connect(str(env["db"]))
    conn.execute("INSERT INTO customers (name) VALUES ('升级后客户')")
    conn.commit()
    conn.close()
    (env["uploads"] / "photo.txt").write_text("被改坏的附件", encoding="utf-8")
    (env["uploads"] / "extra.txt").write_text("多余文件", encoding="utf-8")
    assert _names(env["db"]) == ["升级前客户", "升级后客户"]

    backup.restore_backup(info["name"])

    # 数据库恢复到备份时点，上传目录整体替换
    assert _names(env["db"]) == ["升级前客户"]
    assert (env["uploads"] / "photo.txt").read_text(encoding="utf-8") == "原始附件"
    assert not (env["uploads"] / "extra.txt").exists()
    assert env["engine"].disposed == 1


def test_restore_rejects_unknown_or_unsafe_name(env):
    backup.create_backup()
    with pytest.raises(ValueError):
        backup.restore_backup("../../../etc/passwd")
    with pytest.raises(ValueError):
        backup.restore_backup("not-exists.zip")


def test_delete_backup_removes_file(env):
    info = backup.create_backup()
    backup.delete_backup(info["name"])
    assert backup.list_backups() == []
