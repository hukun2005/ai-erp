"""Word / Excel / CSV 解析引擎。

输出统一的「片段（segment）」结构：表头 + 数据行 + 上下文键值。
解析器只负责把文件忠实读出来，不做业务猜测；公式、合并单元格、隐藏行列、
空白行等特殊情况都以 warning 的形式保留，避免静默丢数据。
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ...config import settings
from . import security

try:  # python-docx 已是现有依赖；缺失时给出可读提示而不是 ImportError 堆栈
    import docx  # type: ignore
except Exception:  # pragma: no cover - 依赖缺失属于部署问题
    docx = None  # type: ignore

try:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
except Exception:  # pragma: no cover
    load_workbook = None  # type: ignore
    get_column_letter = None  # type: ignore


MAX_ROWS = lambda: settings.DOC_IMPORT_MAX_ROWS  # noqa: E731
MAX_COLS = lambda: settings.DOC_IMPORT_MAX_COLS  # noqa: E731


class ParseError(ValueError):
    """解析失败，message 直接展示给用户。"""


def _display(value) -> str:
    """把单元格值转成稳定的展示字符串；日期不带时区、金额不丢精度。"""
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dt.time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return ("%.10f" % value).rstrip("0").rstrip(".")
    text = str(value)
    return text.strip()


def _is_empty(value) -> bool:
    return _display(value) == ""


def _text_like(value) -> bool:
    if value is None or isinstance(value, (int, float)):
        return False
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return False
    text = _display(value)
    return bool(text) and not re.fullmatch(r"[-+]?[\d,]+(\.\d+)?%?", text)


LABEL_RE = re.compile(r"^([^：:]{1,24})[：:]\s*(.*)$")
LABEL_CELL_RE = re.compile(r"^([^：:]{1,24})[：:]\s*$")
PLACEHOLDER_HEADER_RE = re.compile(r"^(?:col|column|列|字段|field)\s*\d+$", re.IGNORECASE)

# 表尾单据元数据常见标签：用于把「建立人员/审核日期/最后更新人员」等信息
# 从 BOM 明细中分离出来，同时兼容没有冒号的相邻单元格写法。
METADATA_LABEL_HINTS = {
    "建立人员", "创建人员", "制单人", "制单人员", "创建人",
    "建立日期", "创建日期", "制单日期",
    "审核人员", "审核人", "审核员",
    "审核日期", "审核时间",
    "最后更新人员", "最后修改人员", "最后更新人", "最后修改人", "更新人员",
    "最后更新日期", "最后修改日期", "更新日期", "最后更新时间",
    "制表人", "制表日期", "打印人", "打印日期",
}
TOTAL_ROW_LABELS = ("合计", "小计", "总计", "总额", "total", "subtotal")


def _metadata_label_key(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).strip("：:").lower()


def _label_key_valid(key: str) -> bool:
    key = str(key or "").strip()
    if not key or len(key) > 24:
        return False
    # 排除「10:30」「2024-01-01 10」这类时间/日期被误识别成标签
    return bool(re.search(r"[A-Za-z\u4e00-\u9fff]", key))


def _split_label_cell(cell) -> Tuple[Optional[str], Optional[str]]:
    """把单元格拆成 (标签, 同一单元格内的值)；不是标签时返回 (None, None)。"""
    text = str(cell or "").strip()
    if not text:
        return None, None
    match = LABEL_RE.match(text)
    if match and _label_key_valid(match.group(1)):
        return match.group(1).strip(), match.group(2).strip()
    if _metadata_label_key(text) in METADATA_LABEL_HINTS:
        return text.rstrip("：:").strip(), ""
    return None, None


def _is_total_like_row(row: List[str]) -> bool:
    cells = [str(cell or "").strip() for cell in row if str(cell or "").strip()]
    if not cells:
        return False
    first = cells[0].lower()
    return first in TOTAL_ROW_LABELS or first.startswith(("合计", "总计", "小计"))


def looks_like_metadata_row(row: List[str]) -> bool:
    """判断一行是否是表尾元数据（标签/值组合），而不是 BOM 明细或合计行。"""
    cells = [str(cell or "").strip() for cell in row if str(cell or "").strip()]
    if not cells or len(cells) > 8 or _is_total_like_row(cells):
        return False
    first_label, _ = _split_label_cell(cells[0])
    if first_label is None:
        return False
    label_cells = 0
    known_cells = 0
    for cell in cells:
        label, _inline = _split_label_cell(cell)
        if label is not None:
            label_cells += 1
            if _metadata_label_key(label) in METADATA_LABEL_HINTS:
                known_cells += 1
    if known_cells:
        return label_cells >= max(1, int(len(cells) * 0.25))
    # 未知标签：至少一半单元格是「标签: 值」或「标签:」形式，避免把带冒号的备注列当元数据
    return label_cells >= max(1, int(len(cells) * 0.5))


def _extract_metadata_pairs(rows: List[List[str]]) -> Dict[str, str]:
    """从表头/表尾单元格提取「标签：值」，支持相邻单元格、同格、横向多组、纵向排列与合并单元格。"""
    pairs: Dict[str, str] = {}
    for row in rows:
        cells = [str(cell or "").strip() for cell in row]
        index = 0
        while index < len(cells):
            cell = cells[index]
            if not cell:
                index += 1
                continue
            label, inline = _split_label_cell(cell)
            if label is None:
                index += 1
                continue
            if inline:
                pairs.setdefault(label, inline)
                index += 1
                continue
            cursor = index + 1
            while cursor < len(cells) and not cells[cursor]:
                cursor += 1
            if cursor < len(cells):
                next_label, _next_inline = _split_label_cell(cells[cursor])
                if next_label is None:
                    pairs.setdefault(label, cells[cursor])
                    index = cursor + 1
                    continue
            index += 1
    return pairs


def _extract_trailing_metadata(rows: List[List[str]]) -> Tuple[List[List[str]], Dict[str, str]]:
    """从明细表尾部剥离元数据行，并提取标签/值对（含合计行里的合计数量/合计金额）。

    合计行保留在 rows 中，由任务层统一排除并展示，避免改变解析层既有行数语义。
    """
    footer_rows: List[List[str]] = []
    total_rows: List[List[str]] = []
    cut = len(rows)
    while cut > 0:
        row = rows[cut - 1]
        if looks_like_metadata_row(row):
            footer_rows.insert(0, row)
            cut -= 1
        elif _is_total_like_row(row):
            total_rows.insert(0, row)
            cut -= 1
        else:
            break
    if not footer_rows and not total_rows:
        return rows, {}
    kept_tail = [
        row for row in rows[cut:] if not looks_like_metadata_row(row)
    ]
    pairs = _extract_metadata_pairs(footer_rows + total_rows)
    return rows[:cut] + kept_tail, pairs


def extract_context(lines: List[str]) -> Dict[str, str]:
    """从正文/说明文字里提取「标签：值」，用于单据表头。"""
    context: Dict[str, str] = {}
    for line in lines:
        text = (line or "").strip()
        if not text or len(text) > 200:
            continue
        match = LABEL_RE.match(text)
        if match:
            key = match.group(1).strip()
            value = match.group(2).strip()
            if key and value and key not in context:
                context[key] = value
    return context


def _context_with_title(lines: List[str]) -> Dict[str, str]:
    """表头区上下文：保留标签/值对，同时把无冒号的标题行放进「标题」供分类识别。"""
    pairs = extract_context(lines)
    for line in lines:
        text = str(line or "").strip()
        if not text:
            continue
        if LABEL_RE.match(text):
            continue
        pairs.setdefault("标题", text[:120])
        break
    return pairs


def context_from_cells(rows: List[List[str]]) -> Dict[str, str]:
    """从表头区的单元格还原「标签：值」。

    单据模板常把标签和取值放在相邻两个单元格（「BOM单编号:」+「BOM000285」），
    按整行拼接会把后面的标签一起吃进值里，所以这里按单元格配对读取。
    """
    return _extract_metadata_pairs(rows)


# ---------------- Word ----------------
def _cell_text(cell) -> str:
    parts = [p.text.strip() for p in cell.paragraphs if p.text.strip()]
    for table in cell.tables:
        for row in table.rows:
            parts.append(" ".join(_cell_text(c) for c in row.cells if _cell_text(c)))
    return " ".join(parts).strip()


def _word_table_rows(table) -> Tuple[List[List[str]], List[str]]:
    """读取表格；合并单元格只在左上角保留值，其余位置留空并记录警告。"""
    warnings: List[str] = []
    rows: List[List[str]] = []
    for row in table.rows:
        values: List[str] = []
        seen = set()
        for cell in row.cells:
            token = id(cell._tc)
            if token in seen:
                values.append("")
                continue
            seen.add(token)
            values.append(_cell_text(cell))
        if any(v for v in values):
            rows.append(values)
    if any(any(not v for v in row) for row in rows):
        warnings.append("表格存在合并单元格或空白单元格，合并内容只保留在左上角")
    return rows, warnings


def _looks_like_header(row: List[str]) -> bool:
    cells = [c for c in row if c]
    if len(cells) < 2:
        return False
    text_cells = [c for c in cells if not re.fullmatch(r"[-+]?[\d,.]+%?", c)]
    return len(text_cells) >= max(2, int(len(cells) * 0.6))


def _dedupe_headers(headers: List[str]) -> List[str]:
    result: List[str] = []
    used: Dict[str, int] = {}
    for index, name in enumerate(headers, start=1):
        text = (name or "").strip() or ("列%d" % index)
        if text in used:
            used[text] += 1
            text = "%s(%d)" % (text, used[text])
        else:
            used[text] = 1
        result.append(text)
    return result


def parse_docx(content: bytes) -> dict:
    if docx is None:
        raise ParseError("服务器未安装 python-docx，无法解析 Word 文件")
    try:
        document = docx.Document(io.BytesIO(content))
    except Exception as exc:  # noqa: BLE001
        raise ParseError("Word 文件无法打开：%s" % exc) from exc

    warnings: List[str] = []
    lines: List[str] = []
    for paragraph in document.paragraphs:
        text = (paragraph.text or "").strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style is not None else ""
        if "list" in style or text.startswith(("•", "-", "·")):
            text = re.sub(r"^[•\-·]\s*", "", text)
        lines.append(text)

    for section in document.sections:
        for part in (section.header, section.footer):
            try:
                for paragraph in part.paragraphs:
                    text = (paragraph.text or "").strip()
                    if text and text not in lines:
                        lines.append(text)
            except Exception:  # noqa: BLE001 页眉页脚异常不影响正文
                warnings.append("页眉/页脚读取失败，已跳过")

    context = extract_context(lines)
    segments: List[dict] = []

    table_index = 0
    pending_lines: List[str] = []

    def flush_text() -> None:
        if pending_lines:
            segments.append(
                {
                    "source": "正文",
                    "kind": "text",
                    "headers": [],
                    "rows": [],
                    "lines": list(pending_lines),
                    "context": dict(context),
                    "warnings": [],
                }
            )
            pending_lines.clear()

    # 按文档顺序读取段落和表格：表格前的说明文字会成为该表格的上下文
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in document.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            paragraph = Paragraph(child, document)
            text = (paragraph.text or "").strip()
            if text:
                pending_lines.append(text)
        elif tag == "tbl":
            table_index += 1
            table = Table(child, document)
            rows, table_warnings = _word_table_rows(table)
            if not rows:
                continue
            local_context = dict(context)
            local_context.update(extract_context(pending_lines))
            if pending_lines:
                flush_text()

            # 两列表格且左列全是标签 → 视为表头信息，不当成数据表
            if len(rows[0]) == 2 and all(_looks_like_label_row(row) for row in rows[: min(5, len(rows))]):
                pairs = extract_context(["%s：%s" % (row[0], row[1]) for row in rows if len(row) >= 2])
                local_context.update(pairs)
                segments.append(
                    {
                        "source": "表格%d（表头信息）" % table_index,
                        "kind": "text",
                        "headers": [],
                        "rows": [],
                        "lines": ["%s：%s" % (k, v) for k, v in pairs.items()],
                        "context": local_context,
                        "warnings": table_warnings,
                    }
                )
                continue

            header = rows[0]
            data_rows = rows[1:]
            if not _looks_like_header(header):
                header = ["列%d" % i for i in range(1, len(header) + 1)]
                data_rows = rows
                table_warnings.append("未识别到明确的表头，已按列序号生成字段名")
            headers = _dedupe_headers(header)
            data_rows, metadata_context = _extract_trailing_metadata(data_rows)
            footer_count = len(rows) - 1 - len(data_rows)
            segments.append(
                {
                    "source": "表格%d" % table_index,
                    "kind": "table",
                    "headers": headers,
                    "rows": data_rows,
                    "lines": [],
                    "context": local_context,
                    "metadata_context": metadata_context,
                    "layout": {
                        "header_row": 1,
                        "detail_start_row": 2,
                        "detail_end_row": 1 + len(data_rows),
                        "footer_start_row": 2 + len(data_rows) if footer_count > 0 else 0,
                        "footer_rows": max(footer_count, 0),
                    },
                    "warnings": table_warnings,
                }
            )

    if pending_lines:
        flush_text()

    # 纯文字单据：没有表格时，用键值对生成一行，交给字段映射处理
    has_table = any(segment["kind"] == "table" and segment["rows"] for segment in segments)
    if not has_table and context:
        segments.append(
            {
                "source": "正文信息",
                "kind": "table",
                "headers": list(context.keys()),
                "rows": [list(context.values())],
                "lines": [],
                "context": dict(context),
                "warnings": ["文档没有表格，已按「标签：值」提取为单行数据"],
            }
        )

    properties = {}
    try:
        core = document.core_properties
        properties = {
            "title": core.title or "",
            "author": core.author or "",
            "created": _display(core.created),
            "modified": _display(core.modified),
        }
    except Exception:  # noqa: BLE001
        properties = {}

    return {
        "kind": "word",
        "metadata": properties,
        "warnings": warnings,
        "segments": segments,
    }


def _looks_like_label_row(row: List[str]) -> bool:
    if len(row) < 2:
        return False
    left, right = row[0].strip(), row[1].strip()
    if not left or not right:
        return False
    return len(left) <= 20 and not re.fullmatch(r"[-+]?[\d,.]+", left)


def convert_doc_to_docx(path: Path) -> bytes:
    """用本机 LibreOffice 转换旧版 .doc；没有转换器时给出明确指引。"""
    converter = security.resolve_doc_converter()
    if not converter:
        raise ParseError(
            "无法解析旧版 .doc：系统未检测到 LibreOffice。请将文件另存为 .docx 后上传，"
            "或在服务器安装 LibreOffice 并配置 DOC_CONVERTER 指向 soffice。"
        )
    outdir = Path(tempfile.mkdtemp(prefix="doc_import_"))
    try:
        command = [
            converter,
            "--headless",
            "--norestore",
            "--convert-to",
            "docx",
            "--outdir",
            str(outdir),
            str(path),
        ]
        try:
            subprocess.run(command, check=True, timeout=90, capture_output=True)
        except subprocess.TimeoutExpired as exc:
            raise ParseError("旧版 .doc 转换超时，请转存为 .docx 后重试") from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ParseError("旧版 .doc 转换失败，请转存为 .docx 后重试：%s" % exc) from exc
        outputs = list(outdir.glob("*.docx"))
        if not outputs:
            raise ParseError("旧版 .doc 转换未生成有效文件，请转存为 .docx 后重试")
        return outputs[0].read_bytes()
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


# ---------------- Excel ----------------
def _format_number_like(value, number_format: str):
    """number_format 是 0 填充（如 000000）时保留前导零，避免编码被吃掉。"""
    fmt = (number_format or "").strip()
    if value is None or not fmt:
        return value
    if re.fullmatch(r"0+", fmt) and isinstance(value, (int, float)):
        try:
            return str(int(value)).zfill(len(fmt))
        except (TypeError, ValueError):
            return value
    return value


def _value_of(cell, cached_cell, warnings: List[str], row_no: int, col_no: int):
    raw = cell.value
    cached = cached_cell.value if cached_cell is not None else None
    if isinstance(raw, str) and raw.startswith("="):
        if cached is None:
            if len(warnings) < 20:
                warnings.append("第 %d 行第 %d 列公式没有缓存结果，已保留公式文本并标记待处理" % (row_no, col_no))
            return None
        return _format_number_like(cached, cell.number_format)
    return _format_number_like(raw, cell.number_format)


def _merge_map(sheet) -> Dict[Tuple[int, int], Tuple[int, int]]:
    mapping: Dict[Tuple[int, int], Tuple[int, int]] = {}
    for merged in getattr(sheet, "merged_cells", []).ranges:
        anchor = (merged.min_row, merged.min_col)
        for row in range(merged.min_row, merged.max_row + 1):
            for col in range(merged.min_col, merged.max_col + 1):
                if (row, col) != anchor:
                    mapping[(row, col)] = anchor
    return mapping


def _is_placeholder_header(cells: List[str]) -> bool:
    """「Col 1 / 列1」这类占位表头不是真实列名。"""
    if len(cells) < 2:
        return False
    hits = sum(1 for cell in cells if PLACEHOLDER_HEADER_RE.match(str(cell).strip()))
    return hits >= max(2, int(len(cells) * 0.6))


def _is_label_row(cells: List[str]) -> bool:
    """「BOM单组别: / S2剃须刀 / BOM单编号: / BOM000285」是表头信息区，不是列名。"""
    if len(cells) < 2:
        return False
    labels = sum(1 for cell in cells if re.search(r"[：:]\s*$", str(cell).strip()))
    return labels >= max(2, int(len(cells) * 0.5))


def _detect_header(
    rows: List[List[str]], max_scan: int = 12, header_merge: bool = False
) -> Tuple[int, List[str], List[str]]:
    """在前若干行中找表头；支持两行表头纵向拼接。返回 (表头行号, 表头, 警告)。"""
    warnings: List[str] = []
    limit = min(max_scan, len(rows))
    chosen = -1
    for index in range(limit):
        row = rows[index]
        cells = [c for c in row if c]
        if len(cells) < 2:
            continue
        if _is_placeholder_header(cells):
            warnings.append("已跳过「%s」等占位表头行，按后续真实表头识别" % cells[0][:20])
            continue
        if _is_label_row(cells):
            warnings.append("已跳过表头信息区（「%s」等标签行）" % cells[0][:20])
            continue
        text_cells = [c for c in cells if not re.fullmatch(r"[-+]?[\d,.]+%?", c)]
        if len(text_cells) >= max(2, int(len(cells) * 0.6)):
            chosen = index
            break
    if chosen < 0:
        width = max((len(row) for row in rows), default=0)
        return 0, ["列%d" % i for i in range(1, width + 1)], ["未识别到明确表头，已按列序号生成字段名"]

    header = list(rows[chosen])
    # 只看有效内容范围内的空位：末尾整列为空不算「表头有空位」，否则会把首条数据并进表头
    content_width = len(header)
    while content_width and header[content_width - 1] == "":
        content_width -= 1
    has_blank = any(c == "" for c in header[:content_width])
    if chosen + 2 < len(rows) and (header_merge or has_blank):
        next_row = rows[chosen + 1]
        next_cells = [c for c in next_row if c]
        next_text = [c for c in next_cells if not re.fullmatch(r"[-+]?[\d,.]+%?", c)]
        if next_cells and len(next_text) >= max(2, int(len(next_cells) * 0.6)):
            merged: List[str] = []
            for left, right in zip(header, next_row + [""] * len(header)):
                if left and right and left != right:
                    merged.append("%s/%s" % (left, right))
                else:
                    merged.append(left or right)
            header = merged
            chosen += 1
            warnings.append("检测到多行表头，已合并为「上级/下级」字段名")
    width = max(len(header), max((len(row) for row in rows), default=0))
    header = (header + [""] * width)[:width]
    return chosen, _dedupe_headers(header), warnings


def _infer_column_types(rows: List[List[str]], width: int) -> Dict[str, str]:
    types: Dict[str, str] = {}
    for col in range(width):
        values = [row[col] for row in rows if col < len(row) and row[col] != ""]
        sample = values[:200]
        if not sample:
            types[str(col)] = "empty"
            continue
        numeric = 0
        dates = 0
        for value in sample:
            if re.fullmatch(r"[-+]?\d+(\.\d+)?", value):
                numeric += 1
            elif re.fullmatch(r"\d{4}[-/年]\d{1,2}([-/月]\d{1,2}日?)?", value):
                dates += 1
        if dates >= max(2, int(len(sample) * 0.6)):
            types[str(col)] = "date"
        elif numeric >= max(2, int(len(sample) * 0.7)):
            types[str(col)] = "number"
        else:
            types[str(col)] = "text"
    return types


def parse_xlsx(content: bytes) -> dict:
    if load_workbook is None or get_column_letter is None:
        raise ParseError("服务器未安装 openpyxl，无法解析 Excel 文件")
    try:
        workbook = load_workbook(io.BytesIO(content), data_only=False)
        cached_book = load_workbook(io.BytesIO(content), data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ParseError("Excel 文件无法打开：%s" % exc) from exc

    if len(workbook.worksheets) > settings.DOC_IMPORT_MAX_SHEETS:
        raise ParseError(
            "工作表数量超过 %d 个，请拆分文件后上传" % settings.DOC_IMPORT_MAX_SHEETS
        )

    warnings: List[str] = []
    segments: List[dict] = []

    for sheet in workbook.worksheets:
        cached_sheet = cached_book[sheet.title]
        merges = _merge_map(sheet)
        hidden_rows = 0
        hidden_cols = 0
        formula_missing = 0
        row_limit = min(sheet.max_row or 0, MAX_ROWS() + 60)
        col_limit = min(sheet.max_column or 0, MAX_COLS())
        if (sheet.max_row or 0) > MAX_ROWS() + 60:
            warnings.append(
                "工作表「%s」超过 %d 行，仅读取前 %d 行" % (sheet.title, MAX_ROWS(), MAX_ROWS())
            )
        if (sheet.max_column or 0) > MAX_COLS():
            warnings.append(
                "工作表「%s」超过 %d 列，仅读取前 %d 列" % (sheet.title, MAX_COLS(), MAX_COLS())
            )

        matrix: List[List[str]] = []
        hidden_columns: List[str] = []
        for row_no in range(1, row_limit + 1):
            if getattr(sheet.row_dimensions[row_no], "hidden", False):
                hidden_rows += 1
                continue
            values: List[str] = []
            for col_no in range(1, col_limit + 1):
                if getattr(sheet.column_dimensions[get_column_letter(col_no)], "hidden", False):
                    if row_no == 1:
                        hidden_cols += 1
                        hidden_columns.append(get_column_letter(col_no))
                    values.append("")
                    continue
                if (row_no, col_no) in merges:
                    values.append("")
                    continue
                cell = sheet.cell(row=row_no, column=col_no)
                cached_cell = cached_sheet.cell(row=row_no, column=col_no)
                value = _value_of(cell, cached_cell, warnings, row_no, col_no)
                if isinstance(cell.value, str) and cell.value.startswith("=") and value is None:
                    formula_missing += 1
                values.append(_display(value))
            if any(v for v in values):
                matrix.append(values)

        if not matrix:
            continue
        header_merge = any(
            merged.max_row > merged.min_row and merged.min_row <= 5
            for merged in getattr(sheet, "merged_cells", []).ranges
        )
        header_index, headers, header_warnings = _detect_header(matrix, header_merge=header_merge)
        width = max(len(headers), max((len(row) for row in matrix), default=0))
        headers = (headers + ["列%d" % i for i in range(len(headers) + 1, width + 1)])[:width]
        data_rows, metadata_context = _extract_trailing_metadata(matrix[header_index + 1 :])
        # 去掉表头之前可能存在的标题行，但保留为上下文
        context = context_from_cells(matrix[:header_index]) or extract_context(
            [" ".join(c for c in row if c) for row in matrix[:header_index]]
        )
        if "标题" not in context:
            for pre_row in matrix[:header_index]:
                pre_text = " ".join(str(cell) for cell in pre_row if str(cell).strip())
                if pre_text and not LABEL_RE.match(pre_text):
                    context["标题"] = pre_text[:120]
                    break
        if not data_rows:
            warnings.append("工作表「%s」只有表头，没有数据行" % sheet.title)
        if len(data_rows) > MAX_ROWS():
            data_rows = data_rows[: MAX_ROWS()]
            warnings.append("工作表「%s」数据超过 %d 行，仅导入前 %d 行" % (sheet.title, MAX_ROWS(), MAX_ROWS()))
        if hidden_rows:
            warnings.append("工作表「%s」有 %d 个隐藏行未读取" % (sheet.title, hidden_rows))
        if hidden_cols:
            warnings.append("工作表「%s」有 %d 个隐藏列未读取" % (sheet.title, hidden_cols))
        if formula_missing:
            warnings.append(
                "工作表「%s」有 %d 个公式没有缓存结果，已标记为待处理，未直接使用公式文本"
                % (sheet.title, formula_missing)
            )

        footer_rows = len(matrix[header_index + 1 :]) - len(data_rows)
        segments.append(
            {
                "source": sheet.title,
                "kind": "table",
                "headers": headers,
                "rows": data_rows,
                "lines": [],
                "context": context,
                "metadata_context": metadata_context,
                "warnings": header_warnings,
                "column_types": _infer_column_types(data_rows, width),
                "header_row": header_index + 1,
                "layout": {
                    "header_row": header_index + 1,
                    "detail_start_row": header_index + 2,
                    "detail_end_row": header_index + 1 + len(data_rows),
                    "footer_start_row": header_index + 2 + len(data_rows) if footer_rows > 0 else 0,
                    "footer_rows": max(footer_rows, 0),
                    "merged_range_count": len(getattr(sheet, "merged_cells", []).ranges),
                    "hidden_rows": hidden_rows,
                    "hidden_columns": hidden_columns,
                },
            }
        )

    if not segments:
        raise ParseError("Excel 中没有可读取的数据表")

    return {"kind": "excel", "metadata": {}, "warnings": warnings, "segments": segments}


def parse_xls(content: bytes) -> dict:
    """旧版 .xls 使用 xlrd（纯 Python，仅支持 .xls，不影响其他解析器）。"""
    try:
        import xlrd  # type: ignore
    except Exception as exc:  # pragma: no cover - 依赖缺失属于部署问题
        raise ParseError(
            "当前环境未安装 xlrd，无法解析旧版 .xls，请另存为 .xlsx 后上传"
        ) from exc
    try:
        book = xlrd.open_workbook(file_contents=content)
    except Exception as exc:  # noqa: BLE001
        raise ParseError("旧版 Excel 文件无法打开：%s" % exc) from exc
    if book.nsheets > settings.DOC_IMPORT_MAX_SHEETS:
        raise ParseError("工作表数量超过 %d 个，请拆分文件后上传" % settings.DOC_IMPORT_MAX_SHEETS)

    warnings = ["旧版 .xls 由 xlrd 读取，公式只保留计算结果（如有）"]
    segments = []
    for sheet in book.sheets():
        matrix: List[List[str]] = []
        for row_no in range(min(sheet.nrows, MAX_ROWS() + 20)):
            values = []
            for col_no in range(min(sheet.ncols, MAX_COLS())):
                cell = sheet.cell(row_no, col_no)
                value = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value = xlrd.xldate_as_datetime(value, book.datemode)
                    except Exception:  # noqa: BLE001
                        pass
                values.append(_display(value))
            if any(v for v in values):
                matrix.append(values)
        if not matrix:
            continue
        header_index, headers, header_warnings = _detect_header(matrix)
        width = max(len(headers), max((len(row) for row in matrix), default=0))
        headers = (headers + ["列%d" % i for i in range(len(headers) + 1, width + 1)])[:width]
        rows, metadata_context = _extract_trailing_metadata(matrix[header_index + 1 :])
        if len(rows) > MAX_ROWS():
            rows = rows[: MAX_ROWS()]
            warnings.append("工作表「%s」超过 %d 行，仅读取前 %d 行" % (sheet.name, MAX_ROWS(), MAX_ROWS()))
        segments.append(
            {
                "source": sheet.name,
                "kind": "table",
                "headers": headers,
                "rows": rows,
                "lines": [],
                "context": _context_with_title(
                    [" ".join(c for c in row if c) for row in matrix[:header_index]]
                ),
                "metadata_context": metadata_context,
                "warnings": header_warnings,
            }
        )
    if not segments:
        raise ParseError("Excel 中没有可读取的数据表")
    return {"kind": "excel", "metadata": {}, "warnings": warnings, "segments": segments}


def parse_csv(content: bytes) -> dict:
    text = security.decode_csv(content)
    sample = text[:8192]
    delimiter = ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    matrix: List[List[str]] = []
    warnings: List[str] = []
    for index, row in enumerate(reader):
        if index > MAX_ROWS() + 20:
            warnings.append("CSV 超过 %d 行，仅读取前 %d 行" % (MAX_ROWS(), MAX_ROWS()))
            break
        values = [(cell or "").strip() for cell in row[: MAX_COLS()]]
        if any(values):
            matrix.append(values)
    if not matrix:
        raise ParseError("CSV 中没有可读取的数据")

    header_index, headers, header_warnings = _detect_header(matrix)
    width = max(len(headers), max((len(row) for row in matrix), default=0))
    headers = (headers + ["列%d" % i for i in range(len(headers) + 1, width + 1)])[:width]
    rows, metadata_context = _extract_trailing_metadata(matrix[header_index + 1 :])
    footer_rows = len(matrix[header_index + 1 :]) - len(rows)
    if len(rows) > MAX_ROWS():
        rows = rows[: MAX_ROWS()]
        warnings.append("CSV 数据超过 %d 行，仅导入前 %d 行" % (MAX_ROWS(), MAX_ROWS()))
    return {
        "kind": "csv",
        "metadata": {"delimiter": delimiter},
        "warnings": warnings,
        "segments": [
            {
                "source": "CSV",
                "kind": "table",
                "headers": headers,
                "rows": rows,
                "lines": [],
                "context": _context_with_title(
                    [" ".join(c for c in row if c) for row in matrix[:header_index]]
                ),
                "metadata_context": metadata_context,
                "layout": {
                    "header_row": header_index + 1,
                    "detail_start_row": header_index + 2,
                    "detail_end_row": header_index + 1 + len(rows),
                    "footer_start_row": header_index + 2 + len(rows) if footer_rows > 0 else 0,
                    "footer_rows": max(footer_rows, 0),
                },
                "warnings": header_warnings,
            }
        ],
    }


def parse_document(path: Path, file_type: str) -> dict:
    """按真实类型解析；.doc 先尝试本地转换，不支持的场景明确报错。"""
    if file_type == "doc":
        content = convert_doc_to_docx(path)
        result = parse_docx(content)
        result["warnings"].insert(0, "旧版 .doc 已通过 LibreOffice 转换为 .docx 后解析")
        return result

    content = path.read_bytes()
    if file_type == "docx":
        return parse_docx(content)
    if file_type == "xlsx":
        return parse_xlsx(content)
    if file_type == "xls":
        return parse_xls(content)
    if file_type == "csv":
        return parse_csv(content)
    raise ParseError("不支持的文件类型：%s" % file_type)


def summarize_segments(document: dict, limit: int = 6) -> List[dict]:
    """给 AI 的精简结构：只发表头、少量样例行与上下文，不发送整表。"""
    summary = []
    for segment in (document.get("segments") or [])[:limit]:
        rows = segment.get("rows") or []
        summary.append(
            {
                "source": segment.get("source", ""),
                "headers": (segment.get("headers") or [])[:30],
                "samples": rows[:5],
                "context": dict(list((segment.get("context") or {}).items())[:12]),
            }
        )
    return summary


def document_text(document: dict, limit: int = 4000) -> str:
    parts: List[str] = []
    for segment in document.get("segments") or []:
        parts.extend(segment.get("lines") or [])
        parts.extend(segment.get("headers") or [])
    return " ".join(parts)[:limit]


def guess_extension(filename: str) -> str:
    return security.EXTENSIONS.get(security.extension_of(filename), "")


def temp_path(content: bytes, filename: str) -> Path:
    suffix = Path(security.safe_filename(filename)).suffix or ".dat"
    handle, name = tempfile.mkstemp(prefix="doc_import_", suffix=suffix)
    with os.fdopen(handle, "wb") as stream:
        stream.write(content)
    return Path(name)
