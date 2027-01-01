"""PostgreSQL 正式环境备份与恢复服务。

- 备份：pg_dump 自定义格式（-Fc，含结构+数据，可选择性恢复）+ 附件目录 zip + SHA-256 清单；
- 保留策略：按 PG_BACKUP_KEEP_DAYS（默认 30 天）清理过期备份；
- 安全：备份文件权限仅当前用户可读写，支持 BACKUP_MIRROR_DIR 异盘/异地镜像；
- 恢复：恢复前先生成安全备份；pg_restore --clean --if-exists --single-transaction 恢复数据库，
  可选同时恢复附件 zip；恢复失败事务回滚，原库不受影响；
- 所有函数仅接受 PostgreSQL 连接，SQLite 请使用原有 backup.py。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import is_postgres_url, settings

BACKUP_SUBDIR = "pg"
MANIFEST_SUFFIX = ".manifest.json"


class PgBackupError(RuntimeError):
    pass


def _require_postgres() -> None:
    if not is_postgres_url():
        raise PgBackupError("当前数据库不是 PostgreSQL，请使用 SQLite 备份服务或配置 DATABASE_URL 为 PostgreSQL")


def _pg_cli_url() -> str:
    url = settings.DATABASE_URL.strip()
    return url.replace("postgresql+psycopg2://", "postgresql://", 1).replace(
        "postgresql+psycopg://", "postgresql://", 1
    )


def _tool(name: str) -> str:
    bin_dir = (settings.PG_BIN_DIR or "").strip()
    if bin_dir:
        for candidate in (Path(bin_dir) / name, Path(bin_dir) / f"{name}.exe"):
            if candidate.exists():
                return str(candidate)
        # 显式配置了 PG_BIN_DIR 却找不到工具时直接报错，避免静默回退到 PATH 中版本不匹配的客户端
        raise PgBackupError(f"PG_BIN_DIR={bin_dir} 中未找到 PostgreSQL 客户端工具 {name}")
    found = shutil.which(name)
    if found:
        return found
    # Windows 下 pg_dump 实际文件名带 .exe，shutil.which 一般能找到；找不到时给出明确提示
    raise PgBackupError(
        f"未找到 PostgreSQL 客户端工具 {name}，请安装 PostgreSQL 客户端或设置 PG_BIN_DIR 指向 bin 目录"
    )


def _backup_root() -> Path:
    root = Path(settings.BACKUP_DIR).expanduser() / BACKUP_SUBDIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_pg_backup_name(name: str) -> str:
    """拒绝包含路径分隔符或 .. 的备份名，防止越权读取/删除备份目录外文件。"""
    value = (name or "").strip()
    if not value or "/" in value or "\\" in value or ".." in value:
        raise PgBackupError(f"非法的备份名称：{name}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(cmd: List[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    # 避免交互式密码提示挂起：密码应写在 DATABASE_URL 中
    env.setdefault("PGCONNECT_TIMEOUT", "15")
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError as exc:
        raise PgBackupError(f"无法执行命令 {cmd[0]}：{exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise PgBackupError(f"命令执行超时：{cmd[0]}") from exc
    if result.returncode != 0:
        raise PgBackupError(
            f"命令失败（{cmd[0]}，exit={result.returncode}）：{(result.stderr or result.stdout).strip()[:500]}"
        )
    return result


def _zip_uploads(target: Path) -> int:
    uploads = Path(settings.UPLOAD_DIR)
    count = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        if uploads.exists():
            for file in sorted(uploads.rglob("*")):
                if file.is_file():
                    archive.write(file, file.relative_to(uploads).as_posix())
                    count += 1
    return count


def _prune(root: Path) -> List[str]:
    cutoff = dt.datetime.now() - dt.timedelta(days=max(1, int(settings.PG_BACKUP_KEEP_DAYS)))
    removed: List[str] = []
    for manifest in sorted(root.glob(f"pg-backup-*{MANIFEST_SUFFIX}")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            created = dt.datetime.fromisoformat(data["created_at"])
        except Exception:  # noqa: BLE001
            continue
        if created >= cutoff:
            continue
        for item in (manifest, manifest.with_name(manifest.name.replace(MANIFEST_SUFFIX, ".dump")),
                     manifest.with_name(manifest.name.replace(MANIFEST_SUFFIX, "-uploads.zip"))):
            if item.exists():
                item.unlink()
                removed.append(item.name)
    return removed


def create_pg_backup(note: str = "", include_uploads: bool = True) -> Dict[str, Any]:
    """执行一次 PostgreSQL 完整备份并返回清单信息。"""
    _require_postgres()
    root = _backup_root()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    base = f"pg-backup-{stamp}"
    dump_path = root / f"{base}.dump"
    uploads_path = root / f"{base}-uploads.zip"
    manifest_path = root / f"{base}{MANIFEST_SUFFIX}"

    _run(
        [
            _tool("pg_dump"),
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            f"--file={dump_path}",
            _pg_cli_url(),
        ]
    )
    try:
        os.chmod(dump_path, 0o600)
    except OSError:
        pass

    file_count = 0
    if include_uploads:
        file_count = _zip_uploads(uploads_path)
        try:
            os.chmod(uploads_path, 0o600)
        except OSError:
            pass
    elif uploads_path.exists():
        uploads_path.unlink()

    manifest: Dict[str, Any] = {
        "format": "pg-backup-v1",
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "note": note,
        "database": settings.DATABASE_URL.split("@")[-1] if "@" in settings.DATABASE_URL else "postgresql",
        "dump": {
            "name": dump_path.name,
            "size_bytes": dump_path.stat().st_size,
            "sha256": _sha256(dump_path),
        },
        "uploads": {
            "name": uploads_path.name if include_uploads else "",
            "size_bytes": uploads_path.stat().st_size if include_uploads and uploads_path.exists() else 0,
            "sha256": _sha256(uploads_path) if include_uploads and uploads_path.exists() else "",
            "file_count": file_count,
        },
        "retention_days": int(settings.PG_BACKUP_KEEP_DAYS),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    mirror = (settings.BACKUP_MIRROR_DIR or "").strip()
    if mirror:
        mirror_dir = Path(mirror).expanduser() / BACKUP_SUBDIR
        mirror_dir.mkdir(parents=True, exist_ok=True)
        for item in (dump_path, uploads_path, manifest_path):
            if item.exists():
                shutil.copy2(item, mirror_dir / item.name)

    manifest["pruned"] = _prune(root)
    manifest["name"] = base
    return manifest


def list_pg_backups() -> List[Dict[str, Any]]:
    root = _backup_root()
    items: List[Dict[str, Any]] = []
    for manifest in sorted(root.glob(f"pg-backup-*{MANIFEST_SUFFIX}"), reverse=True):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        data["name"] = manifest.name[: -len(MANIFEST_SUFFIX)]
        data["exists"] = (root / data["dump"]["name"]).exists()
        items.append(data)
    return items


def verify_pg_backup(name: str) -> Dict[str, Any]:
    """校验备份文件存在、SHA-256 匹配且 pg_restore 能解析目录。"""
    name = safe_pg_backup_name(name)
    root = _backup_root()
    manifest_path = root / f"{name}{MANIFEST_SUFFIX}"
    if not manifest_path.exists():
        raise PgBackupError(f"备份不存在：{name}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    dump_path = root / manifest["dump"]["name"]
    problems: List[str] = []
    if not dump_path.exists():
        problems.append("dump 文件缺失")
    elif _sha256(dump_path) != manifest["dump"]["sha256"]:
        problems.append("dump SHA-256 不匹配")
    uploads_info = manifest.get("uploads") or {}
    if uploads_info.get("name"):
        uploads_path = root / uploads_info["name"]
        if not uploads_path.exists():
            problems.append("附件备份文件缺失")
        elif _sha256(uploads_path) != uploads_info.get("sha256"):
            problems.append("附件备份 SHA-256 不匹配")
    if not problems:
        listing = _run([_tool("pg_restore"), "--list", str(dump_path)])
        if "Table data" not in listing.stdout and "TABLE DATA" not in listing.stdout.upper():
            problems.append("pg_restore 无法解析备份目录")
    return {"name": name, "verified": not problems, "problems": problems, "manifest": manifest}


def restore_pg_backup(name: str, with_uploads: bool = True, create_safety_backup: bool = True) -> Dict[str, Any]:
    """从备份恢复 PostgreSQL（--clean --if-exists --single-transaction），可选恢复附件。

    恢复前默认先生成一份安全备份；pg_restore 在单事务中执行，失败自动回滚，不破坏现有数据。
    """
    _require_postgres()
    verified = verify_pg_backup(name)
    if not verified["verified"]:
        raise PgBackupError(f"备份校验失败，拒绝恢复：{'; '.join(verified['problems'])}")
    root = _backup_root()
    manifest = verified["manifest"]
    dump_path = root / manifest["dump"]["name"]

    safety = None
    if create_safety_backup:
        safety = create_pg_backup(note=f"恢复 {name} 前自动安全备份", include_uploads=False)

    try:
        _run(
            [
                _tool("pg_restore"),
                "--clean",
                "--if-exists",
                "--no-owner",
                "--no-privileges",
                "--single-transaction",
                "--exit-on-error",
                f"--dbname={_pg_cli_url()}",
                str(dump_path),
            ]
        )
    except PgBackupError as exc:
        message = str(exc)
        if "unrecognized configuration parameter" in message or "server version mismatch" in message:
            raise PgBackupError(
                f"{message}；请确认 pg_dump/pg_restore 客户端主版本与 PostgreSQL 服务端一致（通过 PG_BIN_DIR 指定）"
            ) from exc
        raise

    restored_files = 0
    uploads_info = manifest.get("uploads") or {}
    if with_uploads and uploads_info.get("name"):
        uploads_path = root / uploads_info["name"]
        uploads_dir = Path(settings.UPLOAD_DIR)
        uploads_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(uploads_path) as archive:
            for member in archive.namelist():
                target = (uploads_dir / member).resolve()
                if not str(target).startswith(str(uploads_dir.resolve())):
                    raise PgBackupError(f"附件备份包含非法路径：{member}")
            archive.extractall(uploads_dir)
            restored_files = len([m for m in archive.namelist() if not m.endswith("/")])

    return {
        "restored": name,
        "uploads_restored": restored_files,
        "safety_backup": safety["name"] if safety else None,
        "verified": True,
    }


def pg_backup_status() -> Dict[str, Any]:
    backups = list_pg_backups()
    latest = backups[0] if backups else None
    return {
        "enabled": is_postgres_url(),
        "backup_dir": str(_backup_root()),
        "retention_days": int(settings.PG_BACKUP_KEEP_DAYS),
        "count": len(backups),
        "latest": latest,
    }


def last_pg_backup_at() -> Optional[dt.datetime]:
    """返回最近一次 PostgreSQL 备份的创建时间（无备份返回 None）。"""
    backups = list_pg_backups()
    if not backups:
        return None
    try:
        return dt.datetime.fromisoformat(backups[0]["created_at"])
    except (KeyError, ValueError):
        return None


def pg_backup_dump_path(name: str) -> Path:
    """返回指定备份的 dump 文件路径，用于下载。"""
    name = safe_pg_backup_name(name)
    root = _backup_root()
    manifest_path = root / f"{name}{MANIFEST_SUFFIX}"
    if not manifest_path.exists():
        raise PgBackupError(f"备份不存在：{name}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    path = root / manifest["dump"]["name"]
    if not path.exists():
        raise PgBackupError(f"备份文件缺失：{name}")
    return path


def delete_pg_backup(name: str) -> None:
    """删除指定备份的清单、dump 与附件 zip（不触碰当前数据库）。"""
    name = safe_pg_backup_name(name)
    root = _backup_root()
    manifest_path = root / f"{name}{MANIFEST_SUFFIX}"
    if not manifest_path.exists():
        raise PgBackupError(f"备份不存在：{name}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for item_name in (
        manifest_path.name,
        (manifest.get("dump") or {}).get("name", ""),
        (manifest.get("uploads") or {}).get("name", ""),
    ):
        if not item_name:
            continue
        target = root / item_name
        if target.exists():
            target.unlink()
