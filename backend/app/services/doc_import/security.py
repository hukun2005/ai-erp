"""上传文件安全校验与落盘。

文档内容一律视为不可信输入：扩展名只作提示，真实类型以文件头判断；
zip 容器先检查条目数与解压后总大小，避免解压炸弹；落盘使用随机文件名，
原始文件名只保存在数据库里，杜绝路径穿越。
"""
from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from pathlib import Path, PurePath
from typing import Optional, Tuple

from ...config import settings

ALLOWED_TYPES = ("docx", "doc", "xlsx", "xls", "csv")

EXTENSIONS = {
    ".docx": "docx",
    ".doc": "doc",
    ".xlsx": "xlsx",
    ".xls": "xls",
    ".csv": "csv",
}

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"

_SAFE_NAME_RE = re.compile(r"[^\w\u4e00-\u9fff.\-()（） ]+", re.UNICODE)


class DocumentRejected(ValueError):
    """文件被安全策略拒绝；message 可直接展示给用户。"""


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def safe_filename(filename: str) -> str:
    """只保留基本文件名并清理危险字符，绝不保留目录部分。"""
    name = PurePath(filename or "").name
    name = name.replace("\\", "").replace("/", "")
    name = _SAFE_NAME_RE.sub("_", name).strip(" .")
    if not name:
        name = "document"
    return name[:180]


def extension_of(filename: str) -> str:
    suffix = PurePath(filename or "").suffix.lower()
    return suffix


def _zip_entries_are_safe(content: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            infos = archive.infolist()
            if len(infos) > 5000:
                raise DocumentRejected("文件内部条目过多，已拒绝解析（疑似压缩炸弹）")
            total = sum(max(info.file_size, 0) for info in infos)
            limit = settings.DOC_IMPORT_MAX_UNZIPPED_MB * 1024 * 1024
            if total > limit:
                raise DocumentRejected(
                    "文件解压后超过 %dMB，已拒绝解析（疑似压缩炸弹）"
                    % settings.DOC_IMPORT_MAX_UNZIPPED_MB
                )
            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names:
                raise DocumentRejected("文件不是有效的 Office Open XML 文档")
    except zipfile.BadZipFile as exc:
        raise DocumentRejected("文件已损坏或不是有效的 Office 文档") from exc


def detect_type(filename: str, content: bytes) -> str:
    """同时校验扩展名与文件头，二者不一致直接拒绝。"""
    ext = extension_of(filename)
    declared = EXTENSIONS.get(ext)
    if not declared:
        raise DocumentRejected("仅支持 Word（.docx/.doc）、Excel（.xlsx/.xls）与 CSV 文件")

    if not content:
        raise DocumentRejected("文件内容为空")

    limit = settings.DOC_IMPORT_MAX_MB * 1024 * 1024
    if len(content) > limit:
        raise DocumentRejected(
            "单个文件不能超过 %dMB，请拆分后上传" % settings.DOC_IMPORT_MAX_MB
        )

    if declared in ("docx", "xlsx"):
        if not content.startswith(ZIP_MAGIC):
            # 加密的 docx/xlsx 也是 OLE 容器：给出明确提示，而不是笼统的「损坏」
            if content.startswith(OLE_MAGIC):
                raise DocumentRejected(
                    "文件已加密或为旧版格式：请先取消密码保护，旧版 .doc/.xls 请另存为新格式"
                )
            raise DocumentRejected("文件扩展名与实际内容不一致，已拒绝解析")
        _zip_entries_are_safe(content)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
        if declared == "docx" and "word/document.xml" not in names:
            raise DocumentRejected("该文件不是有效的 Word .docx 文档")
        if declared == "xlsx" and "xl/workbook.xml" not in names:
            raise DocumentRejected("该文件不是有效的 Excel .xlsx 文档")
        return declared

    if declared in ("doc", "xls"):
        if not content.startswith(OLE_MAGIC):
            raise DocumentRejected(
                "文件扩展名与实际内容不一致：.doc/.xls 必须是有效的旧版 Office 二进制文件"
            )
        return declared

    # CSV：必须是可解码文本，且不能含 NUL（UTF-16 文本的 NUL 属于正常编码）
    if b"\x00" in content[:4096] and not content.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise DocumentRejected("CSV 文件包含二进制内容，已拒绝解析")
    _decode_csv(content)
    return "csv"


def _decode_csv(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            text = content.decode(encoding)
            if text.strip():
                return text
        except (UnicodeDecodeError, ValueError):
            continue
    raise DocumentRejected("CSV 编码无法识别，请另存为 UTF-8 或 GBK 编码后重试")


def decode_csv(content: bytes) -> str:
    return _decode_csv(content)


def store_file(content: bytes, filename: str, file_type: str, batch_no: str) -> Tuple[str, str]:
    """落盘到 uploads/document_import/<batch>/<uuid>.<ext>，返回 (相对路径, sha256)。"""
    folder = Path(settings.UPLOAD_DIR) / "document_import" / batch_no
    folder.mkdir(parents=True, exist_ok=True)
    safe = safe_filename(filename)
    suffix = Path(safe).suffix.lower() or "." + file_type
    stored_name = uuid.uuid4().hex + suffix
    target = folder / stored_name
    resolved = target.resolve()
    # 双重保险：解析后的路径必须仍在导入目录下
    if folder.resolve() not in resolved.parents:
        raise DocumentRejected("文件名不合法")
    target.write_bytes(content)
    return target.relative_to(Path(settings.UPLOAD_DIR)).as_posix(), sha256_hex(content)


def absolute_path(relative: str) -> Path:
    root = Path(settings.UPLOAD_DIR).resolve()
    target = (root / relative).resolve()
    if root not in target.parents and target != root:
        raise DocumentRejected("文件路径不合法")
    return target


def resolve_doc_converter() -> Optional[str]:
    """旧版 .doc 转换器：优先环境变量，其次常见 LibreOffice 安装路径。"""
    import shutil

    configured = (settings.DOC_CONVERTER or "").strip()
    if configured:
        return configured
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None
