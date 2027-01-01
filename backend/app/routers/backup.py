from __future__ import annotations
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from ..config import is_postgres_url
from ..deps import require_perm
from ..services import backup, pg_backup

router = APIRouter(prefix="/api/backups", tags=["数据备份"])


def _is_pg() -> bool:
    return is_postgres_url()


@router.get("", dependencies=[Depends(require_perm("user:manage"))])
def list_backups():
    if _is_pg():
        return {"items": pg_backup.list_pg_backups()}
    return {"items": backup.list_backups()}


@router.post("", dependencies=[Depends(require_perm("user:manage"))])
def create_backup():
    if _is_pg():
        try:
            return pg_backup.create_pg_backup(note="手工备份")
        except pg_backup.PgBackupError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
    return backup.create_backup()


@router.get("/status", dependencies=[Depends(require_perm("user:manage"))])
def backup_status():
    """备份健康状态：最近备份时间、失败原因、镜像配置与保留数量。"""
    if _is_pg():
        return pg_backup.pg_backup_status()
    return backup.backup_status()


@router.get("/{name}/verify", dependencies=[Depends(require_perm("user:manage"))])
def verify_backup(name: str):
    """校验备份文件、数据库完整性与 SHA-256；不修改任何运行数据。"""
    if _is_pg():
        try:
            return pg_backup.verify_pg_backup(name)
        except pg_backup.PgBackupError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    try:
        return backup.verify_backup(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{name}/download", dependencies=[Depends(require_perm("user:manage"))])
def download_backup(name: str):
    if _is_pg():
        try:
            path = pg_backup.pg_backup_dump_path(name)
        except pg_backup.PgBackupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return FileResponse(path, filename=path.name, media_type="application/octet-stream")
    try:
        path = backup._safe_name(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return FileResponse(path, filename=name, media_type="application/zip")


@router.post("/{name}/restore", dependencies=[Depends(require_perm("user:manage"))])
def restore_backup(name: str, payload: Optional[dict] = None):
    if not (payload or {}).get("confirm"):
        raise HTTPException(status_code=400, detail="恢复会覆盖当前全部数据，请显式确认（confirm=true）")
    if _is_pg():
        try:
            return {"restored": pg_backup.restore_pg_backup(name)}
        except pg_backup.PgBackupError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    try:
        return {"restored": backup.restore_backup(name)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/{name}", dependencies=[Depends(require_perm("user:manage"))])
def delete_backup(name: str):
    if _is_pg():
        try:
            pg_backup.delete_pg_backup(name)
        except pg_backup.PgBackupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return {"ok": True}
    try:
        backup.delete_backup(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"ok": True}
