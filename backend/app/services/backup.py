"""数据备份与恢复（企业级灾备）。

- 备份：SQLite online backup 一致性快照 + uploads 附件目录 + manifest.json（SHA-256/版本）；
  先写临时 ZIP 再原子替换，避免半成品备份。
- 恢复：严格校验 ZIP 成员（防路径穿越/符号链接/重复/超大）、校验 SHA-256 与数据库完整性，
  恢复前自动创建安全快照；数据库与附件任一失败都会回滚到恢复前状态。
- 维护状态：恢复期间通过 `is_maintenance()` 阻止新的业务写入（main.py 中间件返回 503）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..config import DATA_DIR, settings
from ..database import engine

BACKUP_FORMAT_VERSION = 2
MANIFEST_NAME = "manifest.json"
# 单个备份解压后的上限，防止恶意 ZIP 造成磁盘/内存耗尽
MAX_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024

_restore_lock = threading.Lock()
_maintenance = {"active": False, "reason": ""}
_last_status: Dict[str, str] = {"name": "", "error": "", "mirror_error": "", "at": ""}
logger = logging.getLogger("erp.backup")


def last_backup_error() -> str:
    """最近一次备份失败原因（供运维告警/状态接口观察，成功后清空）。"""
    return _last_status.get("error", "")


def backup_status() -> dict:
    return {
        "last_backup_at": last_backup_at().strftime("%Y-%m-%d %H:%M:%S") if last_backup_at() else None,
        "last_error": _last_status.get("error", ""),
        "mirror_error": _last_status.get("mirror_error", ""),
        "last_backup_name": _last_status.get("name", ""),
        "mirror_dir": getattr(settings, "BACKUP_MIRROR_DIR", ""),
        "retention_count": int(getattr(settings, "BACKUP_RETENTION_COUNT", 30) or 0),
        "maintenance": is_maintenance(),
    }


def is_maintenance() -> bool:
    """恢复期间返回 True，业务写请求应被拒绝（503）。"""
    return bool(_maintenance["active"])


def maintenance_reason() -> str:
    return _maintenance["reason"]


def _set_maintenance(active: bool, reason: str = "") -> None:
    _maintenance["active"] = active
    _maintenance["reason"] = reason if active else ""


def backup_dir() -> Path:
    path = DATA_DIR / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _db_path() -> Path:
    url = settings.DATABASE_URL
    if url.startswith("sqlite:///"):
        raw = url[len("sqlite:///"):]
        if raw:
            return Path(raw)
    return DATA_DIR / "erp.db"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def last_backup_at() -> Optional[datetime]:
    files = sorted(backup_dir().glob("*.zip"), key=lambda p: p.stat().st_mtime)
    if not files:
        return None
    return datetime.fromtimestamp(files[-1].stat().st_mtime)


def _read_manifest(path: Path) -> Optional[dict]:
    try:
        with zipfile.ZipFile(path) as zf:
            if MANIFEST_NAME not in zf.namelist():
                return None
            return json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
    except Exception:  # noqa: BLE001 历史损坏备份不应导致列表接口崩溃
        return None


def list_backups() -> List[dict]:
    rows = []
    for path in sorted(backup_dir().glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        stat = path.stat()
        manifest = _read_manifest(path) or {}
        rows.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "sha256": _sha256_file(path),
                "format_version": manifest.get("format_version", 1),
                "app_version": manifest.get("app_version", ""),
                "db_sha256": manifest.get("db_sha256", ""),
                "has_manifest": bool(manifest),
            }
        )
    return rows


def _snapshot_db(target: Path) -> None:
    """把运行库一致性快照写入 target（sqlite online backup）。"""
    db_src = _db_path()
    if not db_src.is_file():
        return
    dest = sqlite3.connect(str(target))
    try:
        with dest:
            src = sqlite3.connect(str(db_src))
            try:
                src.backup(dest)
            finally:
                src.close()
    finally:
        dest.close()


def _unique_backup_path(now: datetime) -> Path:
    base = f"backup_{now.strftime('%Y%m%d_%H%M%S')}"
    candidate = backup_dir() / f"{base}.zip"
    seq = 1
    while candidate.exists():
        seq += 1
        candidate = backup_dir() / f"{base}_{seq}.zip"
    return candidate


def create_backup() -> dict:
    now = datetime.now()
    target = _unique_backup_path(now)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        db_copy = tmp_dir / "erp.db"
        _snapshot_db(db_copy)

        upload_files: List[dict] = []
        if settings.UPLOAD_DIR.is_dir():
            for file in sorted(settings.UPLOAD_DIR.rglob("*")):
                if file.is_file():
                    rel = file.relative_to(settings.UPLOAD_DIR).as_posix()
                    upload_files.append(
                        {
                            "name": f"uploads/{rel}",
                            "size": file.stat().st_size,
                            "sha256": _sha256_file(file),
                        }
                    )

        manifest = {
            "format_version": BACKUP_FORMAT_VERSION,
            "created_at": now.isoformat(timespec="seconds"),
            "app_version": getattr(settings, "VERSION", ""),
            "db_file": "erp.db",
            "db_sha256": _sha256_file(db_copy) if db_copy.is_file() else "",
            "db_size": db_copy.stat().st_size if db_copy.is_file() else 0,
            "uploads": upload_files,
            "file_count": len(upload_files),
        }

        # 先写同目录临时文件再原子替换，进程中断不会留下半个 ZIP
        temp_zip = target.with_suffix(".zip.tmp")
        try:
            with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                if db_copy.is_file():
                    zf.write(db_copy, "erp.db")
                if settings.UPLOAD_DIR.is_dir():
                    for file in sorted(settings.UPLOAD_DIR.rglob("*")):
                        if file.is_file():
                            zf.write(file, f"uploads/{file.relative_to(settings.UPLOAD_DIR).as_posix()}")
                zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
            os.replace(temp_zip, target)
        finally:
            if temp_zip.exists():
                temp_zip.unlink()

    archive_sha = _sha256_file(target)
    mirror_error = ""
    try:
        _mirror_backup(target, archive_sha)
    except Exception as exc:  # noqa: BLE001 镜像失败不影响主备份，但必须记录告警
        mirror_error = str(exc)
        logger.error("备份镜像复制失败（主备份已成功）：%s", exc)
    try:
        prune_backups(int(getattr(settings, "BACKUP_RETENTION_COUNT", 30) or 0))
    except Exception:  # noqa: BLE001 保留策略失败不破坏已生成备份
        logger.exception("备份保留策略清理失败")
    _last_status.update(
        {"name": target.name, "error": "", "mirror_error": mirror_error, "at": now.isoformat()}
    )
    return {
        "name": target.name,
        "size": target.stat().st_size,
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "sha256": archive_sha,
        "format_version": BACKUP_FORMAT_VERSION,
        "db_sha256": manifest["db_sha256"],
        "file_count": manifest["file_count"],
        "mirrored": not mirror_error,
        "mirror_error": mirror_error,
    }


def _mirror_target(path: Path) -> Optional[Path]:
    mirror = (getattr(settings, "BACKUP_MIRROR_DIR", "") or "").strip()
    if not mirror:
        return None
    target_dir = Path(mirror)
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / path.name


def _mirror_backup(path: Path, sha256_value: str) -> None:
    target = _mirror_target(path)
    if target is None:
        return
    temp = target.with_suffix(".zip.tmp")
    shutil.copy2(path, temp)
    os.replace(temp, target)
    (target.parent / f"{target.name}.sha256").write_text(
        f"{sha256_value}  {target.name}\n", encoding="utf-8"
    )


def prune_backups(keep: int) -> int:
    """只保留最近 keep 个备份（按修改时间），同步清理镜像与 .sha256 旁文件。"""
    if keep <= 0:
        return 0
    files = sorted(
        backup_dir().glob("*.zip"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True
    )
    removed = 0
    for old in files[keep:]:
        sidecar = old.parent / f"{old.name}.sha256"
        if sidecar.exists():
            sidecar.unlink()
        mirror = _mirror_target(old)
        if mirror is not None and mirror.exists():
            mirror.unlink()
            mirror_sidecar = mirror.parent / f"{mirror.name}.sha256"
            if mirror_sidecar.exists():
                mirror_sidecar.unlink()
        old.unlink()
        removed += 1
    return removed


def _safe_name(name: str) -> Path:
    path = (backup_dir() / name).resolve()
    if not name.endswith(".zip") or path.parent != backup_dir().resolve() or not path.is_file():
        raise ValueError("备份文件不存在")
    return path


def _validate_members(zf: zipfile.ZipFile) -> List[zipfile.ZipInfo]:
    """校验 ZIP 成员路径与类型，拒绝路径穿越、绝对路径、符号链接、重复与超大文件。"""
    infos = zf.infolist()
    seen: set[str] = set()
    total = 0
    for info in infos:
        raw = info.filename
        if not raw or "\x00" in raw:
            raise ValueError("备份包含非法文件名")
        if raw.startswith("/") or raw.startswith("\\") or "\\" in raw:
            raise ValueError(f"备份包含不安全路径：{raw}")
        if len(raw) > 1 and raw[1] == ":":
            raise ValueError(f"备份包含绝对路径：{raw}")
        parts = raw.split("/")
        if any(part in ("..", ".", "") for part in parts[:-1]) or parts[-1] in ("..", "."):
            raise ValueError(f"备份包含路径穿越：{raw}")
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise ValueError(f"备份包含符号链接：{raw}")
        if raw in seen:
            raise ValueError(f"备份包含重复成员：{raw}")
        seen.add(raw)
        total += int(info.file_size or 0)
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("备份解压后体积超过安全上限")
        if raw not in ("erp.db", MANIFEST_NAME) and not raw.startswith("uploads/"):
            raise ValueError(f"备份包含未知成员：{raw}")
    return infos


def _check_sqlite_integrity(db_file: Path) -> None:
    if not db_file.is_file() or db_file.stat().st_size == 0:
        raise ValueError("备份中缺少数据库文件")
    try:
        conn = sqlite3.connect(str(db_file))
    except sqlite3.Error as exc:
        raise ValueError(f"备份数据库无法打开：{exc}") from exc
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()
        if not result or str(result[0]).lower() != "ok":
            raise ValueError(f"备份数据库完整性校验失败：{result[0] if result else 'unknown'}")
        tables = conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()
        if not tables or int(tables[0] or 0) == 0:
            raise ValueError("备份数据库不包含任何数据表")
    except sqlite3.Error as exc:
        raise ValueError(f"备份数据库损坏：{exc}") from exc
    finally:
        conn.close()


def verify_backup(name: str) -> dict:
    """校验备份完整性：ZIP 结构、成员路径、数据库 SHA-256/完整性、附件哈希。"""
    path = _safe_name(name)
    archive_sha = _sha256_file(path)
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError("备份文件不是有效的 ZIP") from exc
    with zf:
        _validate_members(zf)
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"备份 ZIP 校验失败：{bad}")
        names = set(zf.namelist())
        if "erp.db" not in names:
            raise ValueError("备份中缺少数据库文件")
        manifest = None
        if MANIFEST_NAME in names:
            try:
                manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"备份清单损坏：{exc}") from exc

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_file = tmp_dir / "erp.db"
            with zf.open("erp.db") as src, db_file.open("wb") as dest:
                shutil.copyfileobj(src, dest)
            _check_sqlite_integrity(db_file)
            db_sha = _sha256_file(db_file)
            if manifest:
                expected = manifest.get("db_sha256") or ""
                if expected and expected != db_sha:
                    raise ValueError("备份数据库 SHA-256 校验失败，文件可能被篡改或损坏")
                for entry in manifest.get("uploads") or []:
                    member = entry.get("name") or ""
                    if member not in names:
                        raise ValueError(f"备份缺少清单中的附件：{member}")
                    digest = hashlib.sha256()
                    with zf.open(member) as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            digest.update(chunk)
                    if digest.hexdigest() != entry.get("sha256"):
                        raise ValueError(f"附件 SHA-256 校验失败：{member}")

    return {
        "name": name,
        "verified": True,
        "archive_sha256": archive_sha,
        "db_sha256": db_sha,
        "has_manifest": bool(manifest),
        "format_version": (manifest or {}).get("format_version", 1),
        "app_version": (manifest or {}).get("app_version", ""),
        "created_at": (manifest or {}).get("created_at", ""),
    }


def _safe_extract(zf: zipfile.ZipFile, target_dir: Path) -> None:
    """只解压已通过成员校验的文件，拒绝任何目录外写入。"""
    root = target_dir.resolve()
    for info in _validate_members(zf):
        destination = (root / info.filename).resolve()
        if root != destination and root not in destination.parents:
            raise ValueError(f"备份成员路径越界：{info.filename}")
        if info.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, destination.open("wb") as dest:
            shutil.copyfileobj(src, dest)


def _install_uploads(source: Path, target: Path) -> None:
    """用备份附件目录替换当前附件目录；先复制到临时目录再切换，减少半完成状态。"""
    staging = target.parent / f".{target.name}.restore-{os.getpid()}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        for child in source.iterdir():
            if child.is_dir():
                shutil.copytree(child, staging / child.name)
            else:
                shutil.copy2(child, staging / child.name)
    old = target.parent / f".{target.name}.old-{os.getpid()}"
    if old.exists():
        shutil.rmtree(old)
    had_target = target.exists()
    try:
        if had_target:
            os.replace(target, old)
        os.replace(staging, target)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if had_target and old.exists() and not target.exists():
            os.replace(old, target)
        raise
    finally:
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)


def _restore_db_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source))
    try:
        dest = sqlite3.connect(str(target))
        try:
            src.backup(dest)
        finally:
            dest.close()
    finally:
        src.close()


def restore_backup(name: str) -> str:
    """从备份恢复数据库与附件；任何步骤失败自动回滚到恢复前状态。"""
    path = _safe_name(name)
    if not _restore_lock.acquire(blocking=False):
        raise ValueError("已有恢复任务正在执行，请稍后重试")
    _set_maintenance(True, f"正在从备份 {name} 恢复数据")
    pre_snapshot = ""
    rollback_dir: Optional[Path] = None
    try:
        # 1) 恢复前完整校验（不通过直接拒绝，不碰运行库）
        verify_backup(name)

        # 2) 创建恢复前安全快照（既是灾备留存，也是失败回滚依据）
        pre = create_backup()
        pre_snapshot = pre["name"]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with zipfile.ZipFile(path) as zf:
                _safe_extract(zf, tmp_dir)
            db_file = tmp_dir / "erp.db"
            _check_sqlite_integrity(db_file)

            # 3) 保存当前运行库与附件的回滚副本
            rollback_dir = Path(tempfile.mkdtemp(prefix="erp-restore-rollback-"))
            current_db = _db_path()
            rollback_db = rollback_dir / "erp.db"
            if current_db.is_file():
                _snapshot_db(rollback_db)
            rollback_uploads = rollback_dir / "uploads"
            rollback_uploads.mkdir(parents=True, exist_ok=True)
            if settings.UPLOAD_DIR.is_dir():
                shutil.copytree(settings.UPLOAD_DIR, rollback_uploads, dirs_exist_ok=True)

            try:
                # 4) 恢复数据库与附件（先数据库后附件；失败统一回滚）
                _restore_db_file(db_file, current_db)
                engine.dispose()
                uploads_source = tmp_dir / "uploads"
                _install_uploads(uploads_source, settings.UPLOAD_DIR)
            except Exception as exc:  # noqa: BLE001
                # 自动回滚到恢复前状态
                try:
                    if rollback_db.is_file():
                        _restore_db_file(rollback_db, current_db)
                    _install_uploads(rollback_uploads, settings.UPLOAD_DIR)
                    engine.dispose()
                except Exception:  # noqa: BLE001
                    raise ValueError(
                        f"恢复失败且自动回滚失败：{exc}；恢复前快照 {pre_snapshot} 可人工恢复"
                    ) from exc
                raise ValueError(
                    f"恢复失败，已自动回滚到恢复前状态（恢复前快照 {pre_snapshot}）：{exc}"
                ) from exc
        return name
    finally:
        if rollback_dir is not None and rollback_dir.exists():
            shutil.rmtree(rollback_dir, ignore_errors=True)
        _set_maintenance(False)
        _restore_lock.release()


def delete_backup(name: str) -> None:
    path = _safe_name(name)
    sidecar = path.parent / f"{path.name}.sha256"
    if sidecar.exists():
        sidecar.unlink()
    mirror = _mirror_target(path)
    if mirror is not None and mirror.exists():
        mirror.unlink()
        mirror_sidecar = mirror.parent / f"{mirror.name}.sha256"
        if mirror_sidecar.exists():
            mirror_sidecar.unlink()
    path.unlink()
