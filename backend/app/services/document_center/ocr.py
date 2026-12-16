"""可替换的图片 / 扫描件识别服务。

引擎按可用性选择，不绑定某一家付费 API：
1. pdf_text：PDF 文本层（离线，真实可用）；
2. vision：已配置的视觉大模型（可选，走 OpenAI 兼容接口）；
3. tesseract：本机安装 pytesseract + Tesseract 时启用；
4. office_text：DOCX / XLSX 文本提取（用于识别中心统一入口）。
没有可用引擎时明确返回 unsupported，不伪造识别结果。
"""
from __future__ import annotations

import base64
import io
import json
import re
from typing import Dict, List, Optional, Tuple

import httpx
from PIL import Image, ImageOps, ImageStat

from ...ai_models import router as ai_task_router
from ...config import settings

DATE_RE = re.compile(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")
DOC_NO_RE = re.compile(r"(?:单号|单据编号|订单号|发票号|编号|NO\.?)[:：\s]*([A-Za-z0-9][A-Za-z0-9\-_/]{3,39})", re.I)
MONEY_RE = re.compile(r"(?:合计|总计|金额|价税合计|应收|应付)[:：\s]*[¥￥]?\s*([\d,]+(?:\.\d{1,2})?)")
PARTNER_RE = re.compile(r"(?:客户名称|供应商名称|客户|供应商|往来单位|购货单位|收货单位)[:：\s]*([^\n\r：:]{2,40})")
WAREHOUSE_RE = re.compile(r"(?:仓库|入库仓库|出库仓库|发货仓库)[:：\s]*([^\n\r：:]{2,30})")
REMARK_RE = re.compile(r"(?:备注|说明)[:：\s]*([^\n\r]{2,80})")
ITEM_LINE_RE = re.compile(
    r"^\s*(?:\d+[.、]\s*)?([^\d\s][^\s]{1,30})\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*$"
)

FIELD_META = {
    "doc_no": ("单据编号", "doc.doc_no", "text"),
    "date": ("单据日期", "doc.date", "date"),
    "partner_name": ("往来单位", "partner.name", "text"),
    "total_amount": ("合计金额", "totals.total_amount", "money"),
    "warehouse_name": ("仓库", "doc.warehouse_name", "text"),
    "remark": ("备注", "doc.remark", "text"),
}


def available_engines() -> List[dict]:
    engines = [
        {"key": "pdf_text", "label": "PDF 文本层", "available": True, "offline": True},
        {
            "key": "vision",
            "label": f"视觉模型（{settings.VISION_MODEL}）",
            "available": bool(settings.VISION_API_KEY),
            "offline": False,
        },
    ]
    try:
        import pytesseract  # noqa: F401

        pytesseract.get_tesseract_version()
        engines.append({"key": "tesseract", "label": "Tesseract OCR", "available": True, "offline": True})
    except Exception:  # noqa: BLE001
        engines.append({"key": "tesseract", "label": "Tesseract OCR", "available": False, "offline": True})
    return engines


def preprocess_image(data: bytes) -> Tuple[Image.Image, dict]:
    """方向纠正、灰度/对比度优化、轻量倾斜校正与质量评估。"""
    image = Image.open(io.BytesIO(data))
    image.load()
    exif_orientation = image.getexif().get(274, 1) if hasattr(image, "getexif") else 1
    image = ImageOps.exif_transpose(image).convert("RGB")
    gray = image.convert("L")
    small = gray.copy()
    small.thumbnail((900, 900))
    best_angle = 0.0
    try:
        import numpy as np

        array = np.asarray(small, dtype="float32")
        base_score = _projection_score(array)
        for angle in (-8, -6, -4, -2, 2, 4, 6, 8):
            rotated = small.rotate(angle, expand=False, fillcolor=255)
            score = _projection_score(np.asarray(rotated, dtype="float32"))
            if score > base_score * 1.06:
                base_score = score
                best_angle = float(angle)
        if best_angle:
            image = image.rotate(best_angle, expand=True, fillcolor=(255, 255, 255))
            gray = image.convert("L")
            small = gray.copy()
            small.thumbnail((900, 900))
            array = np.asarray(small, dtype="float32")
        laplacian = (
            -4 * array[1:-1, 1:-1]
            + array[:-2, 1:-1]
            + array[2:, 1:-1]
            + array[1:-1, :-2]
            + array[1:-1, 2:]
        )
        blur_score = float(laplacian.var())
    except Exception:  # noqa: BLE001
        blur_score = 0.0
    # 对比度增强只用于 OCR，不改变原图文件
    enhanced = ImageOps.autocontrast(image, cutoff=1)
    stat = ImageStat.Stat(gray)
    quality = {
        "width": image.width,
        "height": image.height,
        "orientation_fixed": exif_orientation not in (None, 1),
        "deskew_angle": best_angle,
        "blur_score": round(blur_score, 1),
        "blurry": blur_score < 60,
        "contrast": round(stat.stddev[0] if stat.stddev else 0, 1),
        "low_contrast": (stat.stddev[0] if stat.stddev else 0) < 38,
    }
    return enhanced, quality


def _projection_score(array) -> float:
    import numpy as np

    dark = (array < 150).astype("float32")
    rows = dark.mean(axis=1)
    return float(np.var(rows) * 1000 + rows.max() * 10)


def _encode_image(image: Image.Image, max_edge: int = 2000) -> str:
    copy = image.copy()
    copy.thumbnail((max_edge, max_edge))
    buffer = io.BytesIO()
    copy.save(buffer, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _extract_fields(text: str, engine: str, page: int = 1) -> Tuple[List[dict], List[dict]]:
    fields: List[dict] = []
    items: List[dict] = []

    def add(key: str, value: str, confidence: float, raw: str):
        if not value:
            return
        label, source, field_type = FIELD_META[key]
        fields.append(
            {
                "key": key,
                "label": label,
                "source": source,
                "type": field_type,
                "raw_text": raw.strip(),
                "value": value.strip(),
                "confidence": round(confidence, 2),
                "page": page,
                "engine": engine,
                "status": "matched" if confidence >= 0.75 else "needs_review",
                "inferred": False,
            }
        )

    match = DOC_NO_RE.search(text)
    if match:
        add("doc_no", match.group(1), 0.88, match.group(0))
    match = DATE_RE.search(text)
    if match:
        add("date", f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}", 0.86, match.group(0))
    match = PARTNER_RE.search(text)
    if match:
        add("partner_name", match.group(1), 0.72, match.group(0))
    match = WAREHOUSE_RE.search(text)
    if match:
        add("warehouse_name", match.group(1), 0.7, match.group(0))
    match = REMARK_RE.search(text)
    if match:
        add("remark", match.group(1), 0.65, match.group(0))
    matches = MONEY_RE.findall(text)
    if matches:
        raw = matches[-1].replace(",", "")
        try:
            add("total_amount", f"{float(raw):.2f}", 0.78, matches[-1])
        except ValueError:
            pass

    for line in text.splitlines():
        match = ITEM_LINE_RE.match(line.strip())
        if not match:
            continue
        name, quantity, unit_price, amount = match.groups()
        items.append(
            {
                "name": {"raw_text": name, "value": name, "confidence": 0.45},
                "quantity": {"raw_text": quantity, "value": float(quantity), "confidence": 0.4},
                "unit_price": {"raw_text": unit_price, "value": float(unit_price), "confidence": 0.4},
                "amount": {"raw_text": amount, "value": float(amount), "confidence": 0.4},
                "inferred": True,
                "status": "needs_review",
            }
        )
    return fields, items


def _pdf_text(data: bytes) -> Tuple[str, List[dict]]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    texts = []
    pages = []
    for index, page in enumerate(reader.pages[:50]):
        text = page.extract_text() or ""
        if text.strip():
            texts.append(text)
            pages.append({"page": index + 1, "text": text[:5000]})
    return "\n".join(texts), pages


def _office_text(data: bytes, source_format: str) -> str:
    if source_format == "docx":
        from docx import Document

        document = Document(io.BytesIO(data))
        parts = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                parts.append(" ".join(cell.text for cell in row.cells))
        return "\n".join(parts)
    if source_format == "xlsx":
        import openpyxl

        workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        parts = []
        for sheet in workbook.worksheets[:5]:
            for row in sheet.iter_rows(max_row=200, max_col=30, values_only=True):
                parts.append(" ".join(str(value) for value in row if value is not None))
        return "\n".join(parts)
    return ""


def _vision_recognize(image: Image.Image) -> Tuple[str, List[dict], str]:
    """优先走 AI 模型网关；没有可用网关模型时才回落到 .env 视觉通道。"""
    use_router = ai_task_router.detached_available("ai.vision.ocr")
    if not use_router and not settings.VISION_API_KEY:
        raise RuntimeError("未配置视觉识别模型")
    prompt = (
        "识别这张企业单据图片。只输出 JSON："
        '{"doc_type":"inbound|purchase|sales|other","raw_text":"原文",'
        '"fields":{"doc_no":"","date":"","partner_name":"","total_amount":"","warehouse_name":"","remark":""},'
        '"items":[{"name":"","quantity":0,"unit_price":0,"amount":0}],'
        '"confidence":{"doc_no":0.0,"items":0.0}}。'
        "看不清或不存在就留空，绝对不要编造商品、数量、金额或客户。"
    )
    payload = {
        "model": settings.VISION_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": _encode_image(image)}},
                ],
            }
        ],
        "temperature": 0.1,
    }
    if use_router:
        data = ai_task_router.run_openai_payload_detached("ai.vision.ocr", payload)
        if data is None:
            raise RuntimeError("AI 模型调用失败，请在 AI 模型接入中心检查视觉模型与调用记录")
    else:
        url = settings.VISION_BASE_URL.rstrip("/") + "/chat/completions"
        with httpx.Client(timeout=settings.VISION_TIMEOUT_SECONDS) as client:
            response = client.post(
                url, headers={"Authorization": f"Bearer {settings.VISION_API_KEY}"}, json=payload
            )
            response.raise_for_status()
            data = response.json()
    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    content = content.strip().strip("`")
    if content.startswith("json"):
        content = content[4:].strip()
    parsed = json.loads(content)
    text = str(parsed.get("raw_text") or "")
    fields = []
    for key, value in (parsed.get("fields") or {}).items():
        if not value or key not in FIELD_META:
            continue
        label, source, field_type = FIELD_META[key]
        confidence = float((parsed.get("confidence") or {}).get(key, 0.6))
        fields.append(
            {
                "key": key, "label": label, "source": source, "type": field_type,
                "raw_text": str(value), "value": str(value), "confidence": round(confidence, 2),
                "page": 1, "engine": "vision", "status": "matched" if confidence >= 0.75 else "needs_review",
                "inferred": False,
            }
        )
    items = []
    for item in parsed.get("items") or []:
        if not item.get("name"):
            continue
        items.append(
            {
                "name": {"raw_text": item.get("name", ""), "value": item.get("name", ""), "confidence": 0.65},
                "quantity": {"raw_text": str(item.get("quantity", "")), "value": item.get("quantity", 0), "confidence": 0.6},
                "unit_price": {"raw_text": str(item.get("unit_price", "")), "value": item.get("unit_price", 0), "confidence": 0.6},
                "amount": {"raw_text": str(item.get("amount", "")), "value": item.get("amount", 0), "confidence": 0.6},
                "inferred": True,
                "status": "needs_review",
            }
        )
    return text, fields, items


def recognize(data: bytes, filename: str, source_format: str) -> dict:
    """返回统一识别结果；调用方负责落库与匹配。"""
    warnings: List[str] = []
    errors: List[str] = []
    quality: dict = {}
    if source_format == "pdf":
        text, pages = _pdf_text(data)
        if text.strip():
            fields, items = _extract_fields(text, "pdf_text")
            if not fields:
                warnings.append("PDF 文本层存在，但未识别到标准单据字段，请人工核对。")
            return {
                "engine": "pdf_text", "raw_text": text[:20000], "pages": pages,
                "fields": fields, "items": items, "quality": {},
                "status": "succeeded" if fields else "partial",
                "warnings": warnings, "errors": [], "requires_authorization": True,
            }
        warnings.append("PDF 没有文本层（可能是扫描件），需要视觉模型或 Tesseract OCR。")
        return {
            "engine": "pdf_text", "raw_text": "", "pages": [], "fields": [], "items": [],
            "quality": {}, "status": "unsupported", "warnings": warnings,
            "errors": ["扫描版 PDF 需要配置视觉识别模型或本地 OCR 引擎"], "requires_authorization": True,
        }

    if source_format in ("docx", "xlsx"):
        text = _office_text(data, source_format)
        fields, items = _extract_fields(text, "office_text")
        if not text.strip():
            return {
                "engine": "office_text", "raw_text": "", "pages": [], "fields": [], "items": [],
                "quality": {}, "status": "unsupported", "warnings": ["文档没有可提取文本"],
                "errors": [], "requires_authorization": True,
            }
        return {
            "engine": "office_text", "raw_text": text[:20000], "pages": [],
            "fields": fields, "items": items, "quality": {},
            "status": "succeeded" if fields else "partial", "warnings": warnings,
            "errors": [], "requires_authorization": True,
        }

    # 图片：优先视觉模型，其次 Tesseract
    try:
        image, quality = preprocess_image(data)
    except Exception as exc:  # noqa: BLE001
        return {
            "engine": "", "raw_text": "", "pages": [], "fields": [], "items": [],
            "quality": {}, "status": "failed", "warnings": [],
            "errors": [f"图片预处理失败：{exc}"], "requires_authorization": True,
        }
    if quality.get("blurry"):
        warnings.append("图片清晰度偏低，识别结果需要重点复核。")
    if quality.get("low_contrast"):
        warnings.append("图片对比度偏低，建议重新扫描。")

    if settings.VISION_API_KEY or ai_task_router.detached_available("ai.vision.ocr"):
        try:
            text, fields, items = _vision_recognize(image)
            return {
                "engine": "vision", "raw_text": text[:20000], "pages": [],
                "fields": fields, "items": items, "quality": quality,
                "status": "succeeded" if fields else "partial",
                "warnings": warnings, "errors": [], "requires_authorization": True,
            }
        except Exception as exc:  # noqa: BLE001 视觉模型失败继续尝试本地 OCR
            errors.append(f"视觉模型识别失败：{exc}")

    try:
        import pytesseract

        pytesseract.get_tesseract_version()
        text = pytesseract.image_to_string(image, lang="chi_sim+eng")
        fields, items = _extract_fields(text, "tesseract")
        return {
            "engine": "tesseract", "raw_text": text[:20000], "pages": [],
            "fields": fields, "items": items, "quality": quality,
            "status": "succeeded" if fields else "partial",
            "warnings": warnings, "errors": errors, "requires_authorization": True,
        }
    except Exception as exc:  # noqa: BLE001
        errors.append(f"本地 OCR 不可用：{exc}")

    return {
        "engine": "", "raw_text": "", "pages": [], "fields": [], "items": [],
        "quality": quality, "status": "unsupported", "warnings": warnings,
        "errors": errors + ["当前没有可用的图片 OCR 引擎，请配置视觉模型或安装 Tesseract。"],
        "requires_authorization": True,
    }


def match_fields(db, fields: List[dict], items: List[dict], doc_type: str = "") -> dict:
    """把识别值匹配到 ERP 主数据；多候选只提示，不自动选中。"""
    from difflib import SequenceMatcher

    from sqlalchemy import select

    from ...models import Customer, Product, Supplier

    result = {"fields": {}, "items": [], "summary": {"matched": 0, "ambiguous": 0, "unmatched": 0}}

    def best(candidates, value: str):
        scored = []
        for row in candidates:
            score = SequenceMatcher(None, (value or "").lower(), (row.name or "").lower()).ratio()
            if value and value in (row.name or ""):
                score = max(score, 0.9)
            if score >= 0.55:
                scored.append((score, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:3]

    for field in fields:
        if field.get("key") != "partner_name":
            continue
        value = field.get("value", "")
        if not value:
            continue
        candidates = []
        if doc_type in ("sales_order", "outbound", "sales_return", "payment", "statement", "quotation", ""):
            candidates.extend(db.scalars(select(Customer)).all())
        if doc_type in ("purchase_order", "inbound", "purchase_return", "supplier_payment", "supplier_statement", ""):
            candidates.extend(db.scalars(select(Supplier)).all())
        matches = best(candidates, value)
        status = "unmatched"
        if len(matches) == 1 or (matches and matches[0][0] >= 0.85 and (len(matches) < 2 or matches[0][0] - matches[1][0] > 0.15)):
            status = "matched"
        elif len(matches) > 1:
            status = "ambiguous"
        result["fields"][field["key"]] = {
            "value": value,
            "status": status,
            "candidates": [
                {"id": row.id, "name": row.name, "type": "customer" if isinstance(row, Customer) else "supplier",
                 "confidence": round(score, 2)}
                for score, row in matches
            ],
        }
        result["summary"][status] += 1

    for item in items:
        name = (item.get("name") or {}).get("value", "")
        if not name:
            continue
        products = db.scalars(select(Product)).all()
        matches = best(products, name)
        status = "unmatched"
        if len(matches) == 1 or (matches and matches[0][0] >= 0.85 and (len(matches) < 2 or matches[0][0] - matches[1][0] > 0.15)):
            status = "matched"
        elif len(matches) > 1:
            status = "ambiguous"
        result["items"].append(
            {
                "name": name,
                "status": status,
                "candidates": [
                    {"id": row.id, "name": row.name, "sku": row.sku, "confidence": round(score, 2)}
                    for score, row in matches
                ],
            }
        )
        result["summary"][status] += 1
    return result
