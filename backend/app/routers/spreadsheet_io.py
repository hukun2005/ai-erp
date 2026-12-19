"""电子表格文件 IO：上传真实 .xlsx 供前端字段映射，下载当前网格列为 .xlsx。\n\n只做文件解析/生成，不直接写业务单据；字段映射与业务保存仍由各工作空间前端 + 既有业务 API 完成。\n"""
from __future__ import annotations

from datetime import date, datetime, time
from io import BytesIO
from typing import Any, Dict, List
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from pydantic import BaseModel, Field

from ..deps import require_perm

router = APIRouter(
    prefix="/api/spreadsheet-io",
    tags=["电子表格文件导入导出"],
)
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000
MAX_COLUMNS = 100


def _cell_text(value: Any) -> Any:
    """标准化读取值：日期/时间转 ISO 文本，其他标量保留，空值转空串。"""
    if value is None:
        return ""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    return str(value).strip()


class ExportColumn(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=120)


class ExportRequest(BaseModel):
    filename: str = Field(default="export.xlsx", max_length=120)
    sheet_name: str = Field(default="Sheet1", max_length=31)
    columns: List[ExportColumn] = Field(min_length=1, max_length=MAX_COLUMNS)
    rows: List[Dict[str, Any]] = Field(default_factory=list, max_length=MAX_ROWS)


def _safe_excel_text(value: Any) -> Any:
    """导出防公式注入：用户文本以 = + - @ 开头时加单引号，不改变数字。"""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


@router.post(
    "/parse",
    summary="读取上传的真实 XLSX 首个工作表（表头+数据）",
    dependencies=[Depends(require_perm("document:import"))],
)
async def parse_xlsx(file: UploadFile = File(...)):
    filename = file.filename or ""
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="仅支持上传真实 .xlsx 文件；请用 Excel 另存为 .xlsx")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 5MB 上限，请拆分后导入")
    try:
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="无法读取该 XLSX，请确认文件未损坏且不是改后缀的 CSV/文本")
    try:
        if not workbook.worksheets:
            raise HTTPException(status_code=400, detail="XLSX 不含工作表")
        sheet = workbook.worksheets[0]
        matrix: List[List[Any]] = []
        raw_rows = 0
        for row in sheet.iter_rows(values_only=True):
            raw_rows += 1
            if raw_rows > MAX_ROWS + 20:
                raise HTTPException(status_code=413, detail=f"工作表超过 {MAX_ROWS} 行上限，请拆分后导入")
            values = [_cell_text(value) for value in row[:MAX_COLUMNS]]
            while values and values[-1] == "":
                values.pop()
            if any(str(value).strip() for value in values):
                matrix.append(values)
        if len(matrix) < 2:
            raise HTTPException(status_code=400, detail="工作表至少需要一行表头和一行数据")
        if len(matrix) - 1 > MAX_ROWS:
            raise HTTPException(status_code=413, detail=f"工作表超过 {MAX_ROWS} 行数据上限，请拆分后导入")
        width = max(len(row) for row in matrix)
        if width > MAX_COLUMNS:
            raise HTTPException(status_code=413, detail=f"工作表超过 {MAX_COLUMNS} 列上限")
        headers = [str(value or "").strip() for value in matrix[0]] + [""] * (width - len(matrix[0]))
        # 空表头用“未命名列 N”显示，映射按列索引，不依赖表头唯一。
        headers = [header or f"未命名列 {index + 1}" for index, header in enumerate(headers)]
        rows = []
        for row in matrix[1:]:
            rows.append(row + [""] * (width - len(row)))
        return {
            "filename": filename,
            "sheet_name": sheet.title,
            "headers": headers,
            "rows": rows,
            "row_count": len(rows),
            "column_count": width,
        }
    finally:
        workbook.close()


@router.post(
    "/export",
    summary="按当前网格列映射导出真实 XLSX",
    dependencies=[Depends(require_perm("document:view"))],
)
def export_xlsx(payload: ExportRequest):
    workbook = Workbook()
    sheet = workbook.active
    # Excel 工作表名不允许 []:*?/\，再截断 31 字符。
    cleaned = "".join(ch for ch in (payload.sheet_name or "Sheet1") if ch not in "[]:*?/\\")[:31] or "Sheet1"
    sheet.title = cleaned
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    for col_index, column in enumerate(payload.columns, start=1):
        cell = sheet.cell(row=1, column=col_index, value=column.label)
        cell.font = Font(bold=True)
        cell.fill = header_fill
        width = max(12, min(45, len(column.label) * 2 + 2))
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"
    for row_index, row in enumerate(payload.rows, start=2):
        for col_index, column in enumerate(payload.columns, start=1):
            value = _safe_excel_text(row.get(column.key, ""))
            sheet.cell(row=row_index, column=col_index, value=value)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    stream.seek(0)
    raw_name = payload.filename if payload.filename.lower().endswith(".xlsx") else payload.filename + ".xlsx"
    disposition = "attachment; filename*=UTF-8''" + quote(raw_name, safe="")
    return StreamingResponse(
        stream,
        media_type=XLSX_MEDIA,
        headers={"Content-Disposition": disposition, "X-Spreadsheet-Rows": str(len(payload.rows))},
    )
