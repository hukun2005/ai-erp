"""模板文件安全校验。

模板来自企业外部，先做扩展名、大小、压缩包炸弹、宏、路径穿越、加密 PDF
与图片像素上限检查，再交给解析器。任何失败都返回可读的中文原因。
"""
from __future__ import annotations

import io
import zipfile
from pathlib import PurePosixPath
from typing import Tuple

from PIL import Image

from ...config import settings

FORMAT_BY_EXT = {
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".xls": "xls",
    ".pdf": "pdf",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".tif": "image",
    ".tiff": "image",
}
REJECTED_EXT = {".docm", ".dotm", ".xlsm", ".xltm", ".exe", ".bat", ".cmd", ".js", ".vbs", ".scr", ".msi"}
MAX_TEMPLATE_BYTES = 20 * 1024 * 1024
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ZIP_RATIO = 200
MAX_PDF_PAGES = 200
MAX_IMAGE_PIXELS = 80_000_000


class TemplateValidationError(ValueError):
    """模板校验失败；路由层转为 400。"""


def _check_zip(data: bytes, filename: str) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise TemplateValidationError("文件内部条目过多，疑似压缩炸弹，已拒绝处理")
            total = sum(info.file_size for info in infos)
            if total > MAX_ZIP_UNCOMPRESSED:
                raise TemplateValidationError("文件解压后体积过大，疑似压缩炸弹，已拒绝处理")
            compressed = sum(max(info.compress_size, 1) for info in infos)
            if total / compressed > MAX_ZIP_RATIO:
                raise TemplateValidationError("文件压缩比异常，疑似压缩炸弹，已拒绝处理")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in PurePosixPath(name).parts:
                    raise TemplateValidationError("文件内部包含非法路径，已拒绝处理")
    except zipfile.BadZipFile as exc:
        raise TemplateValidationError("文件已损坏或不是有效的 Office 文档") from exc


def validate_upload(data: bytes, filename: str) -> Tuple[str, str]:
    """返回 (source_format, 安全扩展名)；不通过时抛 TemplateValidationError。"""
    ext = PurePosixPath((filename or "").replace("\\", "/")).suffix.lower()
    if ext in REJECTED_EXT:
        raise TemplateValidationError("出于安全考虑，不支持含宏的 Office 文件，请另存为 .docx / .xlsx")
    if ext not in FORMAT_BY_EXT:
        raise TemplateValidationError(
            "仅支持 DOCX、XLSX、XLS、PDF、JPG、JPEG、PNG、TIFF 格式的单据模板"
        )
    if not data:
        raise TemplateValidationError("文件内容为空")
    limit = max(MAX_TEMPLATE_BYTES, settings.MAX_UPLOAD_MB * 1024 * 1024)
    if len(data) > limit:
        raise TemplateValidationError(f"模板文件不能超过 {limit // (1024 * 1024)}MB")

    source_format = FORMAT_BY_EXT[ext]
    if source_format in ("docx", "xlsx"):
        _check_zip(data, filename)
    elif ext == ".xls":
        try:
            import xlrd  # noqa: F401
        except ImportError as exc:
            raise TemplateValidationError("当前环境缺少 XLS 解析组件，请另存为 .xlsx 后上传") from exc
    elif source_format == "pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise TemplateValidationError("不支持加密 PDF，请先解除密码保护")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise TemplateValidationError(f"PDF 页数过多（超过 {MAX_PDF_PAGES} 页），请拆分后上传")
            if not reader.pages:
                raise TemplateValidationError("PDF 没有可用页面")
        except TemplateValidationError:
            raise
        except Exception as exc:  # noqa: BLE001 第三方解析异常统一转成可读提示
            raise TemplateValidationError("PDF 文件无法解析或已损坏") from exc
    else:
        try:
            with Image.open(io.BytesIO(data)) as image:
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                if width * height > MAX_IMAGE_PIXELS:
                    raise TemplateValidationError("图片像素过大，请压缩后上传")
                if image.format and image.format.upper() not in ("JPEG", "PNG", "TIFF"):
                    raise TemplateValidationError("图片格式不受支持")
        except TemplateValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TemplateValidationError("图片无法解析或已损坏") from exc
    return source_format, ext
