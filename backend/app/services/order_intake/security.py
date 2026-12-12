"""客户订单文件安全校验与落盘。

文档内容一律视为不可信输入：扩展名只作提示，真实类型以文件头判断；
Office 压缩包复用文档导入中心的 ZIP Bomb / OOXML 校验；宏文件（.docm/.xlsm）
直接拒绝，不执行、不解析；落盘文件名随机化，数据库只保留展示名。
"""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path, PurePath
from typing import Tuple

from ...config import settings
from ..doc_import import security as doc_security

# 允许的扩展名 → 内部类型
ALLOWED_EXTENSIONS = {
    ".docx": "docx",
    ".doc": "doc",
    ".xlsx": "xlsx",
    ".xls": "xls",
    ".csv": "csv",
    ".pdf": "pdf",
    ".jpg": "jpg",
    ".jpeg": "jpg",
    ".png": "png",
    ".tif": "tiff",
    ".tiff": "tiff",
}

# 宏文件与可执行脚本明确拒绝：即使扩展名改回 .docx，文件头校验也会拦住
BLOCKED_EXTENSIONS = {".docm", ".xlsm", ".xltm", ".dotm", ".pptm", ".exe", ".bat", ".cmd", ".js", ".vbs"}

MAGIC = {
    "pdf": (b"%PDF",),
    "jpg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "tiff": (b"II*\x00", b"MM\x00*", b"II+\x00"),
}

IMAGE_TYPES = ("jpg", "png", "tiff")


class OrderFileRejected(ValueError):
    """文件被安全策略拒绝；message 可直接展示给销售。"""


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def safe_filename(filename: str) -> str:
    return doc_security.safe_filename(filename)


def extension_of(filename: str) -> str:
    return PurePath(filename or "").suffix.lower()


def _max_bytes() -> int:
    return max(int(settings.ORDER_INTAKE_MAX_MB), 1) * 1024 * 1024


def detect_type(filename: str, content: bytes) -> str:
    """扩展名 + 文件头双检；不一致直接拒绝。"""
    ext = extension_of(filename)
    if ext in BLOCKED_EXTENSIONS:
        raise OrderFileRejected("不支持宏文件或可执行文件，请另存为普通 Office/PDF 后再上传")
    declared = ALLOWED_EXTENSIONS.get(ext)
    if not declared:
        raise OrderFileRejected("仅支持 PDF、Word、Excel、CSV、JPG/PNG/TIFF 图片")
    if not content:
        raise OrderFileRejected("文件内容为空")
    if len(content) > _max_bytes():
        raise OrderFileRejected("单个文件不能超过 %dMB，请拆分后上传" % settings.ORDER_INTAKE_MAX_MB)

    if declared in MAGIC:
        if not any(content.startswith(magic) for magic in MAGIC[declared]):
            raise OrderFileRejected("文件扩展名与实际内容不一致，已拒绝解析")
        return declared

    # Office / CSV 复用文档导入中心的字节级校验（含 ZIP Bomb 与 OOXML 结构）
    try:
        return doc_security.detect_type(filename, content)
    except doc_security.DocumentRejected as exc:
        raise OrderFileRejected(str(exc))


def store_file(content: bytes, filename: str, file_type: str, batch_no: str) -> Tuple[str, str]:
    """落盘到 uploads/order_intake/<batch>/<uuid>.<ext>，返回 (相对路径, sha256)。"""
    folder = Path(settings.UPLOAD_DIR) / "order_intake" / batch_no
    folder.mkdir(parents=True, exist_ok=True)
    safe = safe_filename(filename)
    suffix = PurePath(safe).suffix.lower() or "." + file_type
    target = folder / (uuid.uuid4().hex + suffix)
    resolved = target.resolve()
    if folder.resolve() not in resolved.parents:
        raise OrderFileRejected("文件名不合法")
    target.write_bytes(content)
    return target.relative_to(Path(settings.UPLOAD_DIR)).as_posix(), sha256_hex(content)


def absolute_path(relative: str) -> Path:
    root = Path(settings.UPLOAD_DIR).resolve()
    target = (root / relative).resolve()
    if root not in target.parents and target != root:
        raise OrderFileRejected("文件路径不合法")
    return target
