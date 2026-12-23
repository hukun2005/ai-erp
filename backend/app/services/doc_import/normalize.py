"""数据清洗与类型归一化。

只做「格式标准化」：去空格、货币符号、千分位、统一日期写法、单位写法。
任何会改变业务含义的操作（改金额、改数量、换币种、合并主体）一律不做，
并且每次转换都保留原始值与处理后值，供预览与追溯。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Dict, List, Tuple

from . import registry

_MONEY_CLEAN_RE = re.compile(r"[¥￥$€£,，\s]|RMB|CNY|人民币|元", re.IGNORECASE)
_UNIT_TAIL_RE = re.compile(r"(件|个|台|套|箱|包|瓶|米|公斤|kg|g|吨|t|只|支|盒|袋|卷|张)$", re.IGNORECASE)
_DATE_PATTERNS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y.%m.%d",
    "%Y年%m月%d日",
    "%Y年%m月%d",
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%d/%m/%Y",
    "%Y%m%d",
)


def _text(value) -> str:
    return str(value if value is not None else "").strip()


def clean_text(value: str, max_length: int = 200) -> str:
    text = re.sub(r"\s+", " ", _text(value)).strip()
    return text[:max_length]


def normalize_money(value) -> float:
    """金额：去掉币种与千分位，支持「1.2万」「(1,200)」等常见写法。"""
    text = _text(value)
    if not text:
        return 0.0
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    multiplier = 1.0
    if "亿" in text:
        multiplier = 100000000.0
    elif "万" in text:
        multiplier = 10000.0
    text = text.replace("亿", "").replace("万", "")
    text = _MONEY_CLEAN_RE.sub("", text)
    percent = text.endswith("%")
    text = text.rstrip("%")
    try:
        number = float(text) * multiplier
    except ValueError as exc:
        raise ValueError("金额格式不合法：%s" % _text(value)) from exc
    if percent:
        number = number / 100.0
    return round(-number if negative else number, 2)


def normalize_int(value) -> int:
    text = _text(value)
    if not text:
        return 0
    text = _UNIT_TAIL_RE.sub("", text)
    text = text.replace(",", "").replace("，", "").strip()
    try:
        number = float(text)
    except ValueError as exc:
        raise ValueError("数量格式不合法：%s" % _text(value)) from exc
    if abs(number - round(number)) > 1e-6:
        raise ValueError("数量必须是整数：%s" % _text(value))
    return int(round(number))


def normalize_number(value, digits: int = 6) -> float:
    """非金额的小数（BOM 用量、损耗率）：不做 2 位小数舍入，避免 0.0005 变 0。"""
    text = _text(value).replace(",", "").replace("，", "")
    if not text:
        return 0.0
    try:
        return round(float(text), digits)
    except ValueError as exc:
        raise ValueError("数值格式不合法：%s" % _text(value)) from exc


def normalize_date(value) -> str:
    """统一为 yyyy-mm-dd；无法确定格式时明确报错，不猜测。"""
    text = _text(value)
    if not text:
        return ""
    if re.fullmatch(r"\d{5}(\.\d+)?", text):
        try:
            serial = float(text)
            if 20000 <= serial <= 80000:
                return (dt.datetime(1899, 12, 30) + dt.timedelta(days=serial)).strftime("%Y-%m-%d")
        except ValueError:
            pass
    for pattern in _DATE_PATTERNS:
        try:
            return dt.datetime.strptime(text, pattern).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # 兼容 2026-1-5 / 2026.1.5 这类不补零写法
    match = re.match(r"^(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})日?$", text)
    if match:
        year, month, day = (int(part) for part in match.groups())
        try:
            return dt.date(year, month, day).isoformat()
        except ValueError as exc:
            raise ValueError("日期不合法：%s" % text) from exc
    raise ValueError("日期格式无法识别：%s" % text)


def normalize_datetime(value) -> str:
    """统一日期时间：只有日期返回 yyyy-mm-dd，带时间返回 yyyy-mm-dd HH:MM:SS。"""
    text = _text(value)
    if not text:
        return ""
    if re.fullmatch(r"\d{5}(\.\d+)?", text):
        try:
            serial = float(text)
            if 20000 <= serial <= 80000:
                moment = dt.datetime(1899, 12, 30) + dt.timedelta(days=serial)
                if moment.hour == 0 and moment.minute == 0 and moment.second == 0:
                    return moment.strftime("%Y-%m-%d")
                return moment.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    for pattern in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
        "%Y年%m月%d日 %H:%M:%S",
        "%Y年%m月%d日 %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
    ):
        try:
            moment = dt.datetime.strptime(text, pattern)
            if moment.hour == 0 and moment.minute == 0 and moment.second == 0:
                return moment.strftime("%Y-%m-%d")
            return moment.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    match = re.match(
        r"^(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})日?[ T]+(\d{1,2})[:：](\d{1,2})(?:[:：](\d{1,2}))?$",
        text,
    )
    if match:
        year, month, day, hour, minute, second = match.groups()
        try:
            moment = dt.datetime(
                int(year), int(month), int(day), int(hour), int(minute), int(second or 0)
            )
        except ValueError as exc:
            raise ValueError("日期时间不合法：%s" % text) from exc
        if moment.hour == 0 and moment.minute == 0 and moment.second == 0:
            return moment.strftime("%Y-%m-%d")
        return moment.strftime("%Y-%m-%d %H:%M:%S")
    return normalize_date(text)


def normalize_phone(value) -> str:
    """保留前导零与区号，只去掉分隔符，绝不转成科学计数法。"""
    text = _text(value)
    if not text:
        return ""
    text = re.sub(r"[（(]\s*\+?86\s*[）)]", "", text)
    text = re.sub(r"[\s\-—–]", "", text)
    return text[:30]


def normalize_product_type(value) -> str:
    text = _text(value).lower()
    if not text:
        return "finished_good"
    if any(word in text for word in ("原料", "原材料", "raw")):
        return "raw_material"
    if any(word in text for word in ("成品", "产品", "finished", "good")):
        return "finished_good"
    raise ValueError("物料类型只能填写「原料」或「成品」")


def normalize_level(value) -> str:
    text = _text(value).upper()
    if not text:
        return "C"
    mapping = {"一级": "A", "二级": "B", "三级": "C", "1": "A", "2": "B", "3": "C"}
    text = mapping.get(text, text)
    if text not in ("A", "B", "C"):
        raise ValueError("客户等级只能是 A/B/C")
    return text


def normalize_field(module: str, field: str, value) -> Tuple[object, str]:
    """返回 (归一化值, 说明)；说明为空表示值未变化。"""
    meta = registry.module_meta(module).get("fields", {}).get(field, {})
    field_type = meta.get("type", "text")
    original = _text(value)
    if original == "":
        return ("", "")

    if field_type == "number":
        number = normalize_number(value)
        return (number, "" if original == str(number) else "%s → %s" % (original, number))
    if field_type == "float":
        number = normalize_money(value)
        return (number, "" if original == str(number) else "%s → %s" % (original, number))
    if field_type == "int":
        number = normalize_int(value)
        return (number, "" if original == str(number) else "%s → %s" % (original, number))
    if field_type == "date":
        text = normalize_date(value)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field_type == "datetime":
        text = normalize_datetime(value)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "phone" or field.endswith(".phone"):
        text = normalize_phone(value)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "product_type":
        text = normalize_product_type(value)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "level":
        text = normalize_level(value)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "email":
        text = clean_text(value, 100)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "address":
        text = clean_text(value, 200)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "remark":
        text = clean_text(value, 500)
        return (text, "" if original == text else "%s → %s" % (original, text))
    if field == "item.remark":
        text = clean_text(value, 200)
        return (text, "" if original == text else "%s → %s" % (original, text))
    text = clean_text(value, 100)
    return (text, "" if original == text else "%s → %s" % (original, text))


def normalize_row(module: str, mapped: Dict[str, str]) -> Tuple[Dict[str, object], List[dict]]:
    """归一化整行；单个字段失败不中断其他字段。"""
    normalized: Dict[str, object] = {}
    notes: List[dict] = []
    for field, value in mapped.items():
        try:
            field_type = (
                registry.module_meta(module).get("fields", {}).get(field, {}).get("type", "text")
            )
            if field_type != "text":
                result, note = normalize_field(module, field, value)
            elif field.endswith(".phone"):
                result, note = normalize_phone(value), ""
                if str(value).strip() != result:
                    note = "%s → %s" % (str(value).strip(), result)
            else:
                result, note = normalize_field(module, field, value)
            normalized[field] = result
            if note:
                notes.append(
                    {
                        "field": field,
                        "label": registry.field_label(module, field),
                        "detail": note,
                    }
                )
        except ValueError as exc:
            notes.append(
                {
                    "field": field,
                    "label": registry.field_label(module, field),
                    "detail": str(exc),
                    "error": True,
                }
            )
    return normalized, notes
