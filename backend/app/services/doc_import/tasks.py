"""导入任务编排：解析 → 分类 → 映射 → 清洗 → 匹配 → 校验。

一个上传文件识别出多个业务类型时，会拆成多条独立任务（共用 batch_no），
每条任务单独预览与提交；任何一条任务失败都不会影响其他任务已经完成的结果。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy import delete as sa_delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...config import settings
from ...database import SessionLocal
from ...models import DocumentImportRow, DocumentImportTask, User
from . import classifier, dedup, dispatcher, mapping, matching, normalize, parsers, registry, security, templates, validation

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED")


def _loads(text: str, default):
    try:
        value = json.loads(text or "")
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _append_audit(task: DocumentImportTask, action: str, detail: str, username: str) -> None:
    """记录人工修改/匹配/映射变更，供导入历史追溯。"""
    snapshot = _loads(task.mapping_json, {})
    if not isinstance(snapshot, dict):
        snapshot = {}
    log = snapshot.get("audit_log")
    if not isinstance(log, list):
        log = []
    log.append(
        {
            "action": action,
            "detail": detail,
            "username": username,
            "at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    snapshot["audit_log"] = log[-200:]
    task.mapping_json = _dumps(snapshot)


def gen_task_no() -> str:
    return "DI%s%s" % (dt.datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:6].upper())


def gen_batch_no() -> str:
    return "B%s%s" % (dt.datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:4].upper())


def duplicate_task(
    db: Session,
    sha256: str,
    username: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> Optional[DocumentImportTask]:
    """企业范围内按文件 SHA-256 查找历史任务（跨员工、跨时间，含取消/失败记录）。

    ``username`` 参数仅为兼容旧调用保留；实际范围由租户（企业）决定，
    返回给用户前必须再做数据权限过滤，不能绕过任务归属与 document:manage 权限。
    """
    if not sha256:
        return None
    tenant = tenant_id or "default"
    stmt = (
        select(DocumentImportTask)
        .where(DocumentImportTask.tenant_id == tenant)
        .where(DocumentImportTask.file_sha256 == sha256)
        .where(DocumentImportTask.status != "DUPLICATE")
    )
    primary = db.scalars(
        stmt.where(DocumentImportTask.dedup_lock_key.is_not(None))
        .order_by(DocumentImportTask.id.asc())
        .limit(1)
    ).first()
    if primary is not None:
        return primary
    return db.scalars(stmt.order_by(DocumentImportTask.id.asc()).limit(1)).first()


def create_task(
    db: Session,
    user: User,
    filename: str,
    content: bytes,
    batch_no: str,
    allow_duplicate: bool = False,
    target_module: str = "",
    tenant_id: Optional[str] = None,
) -> Tuple[DocumentImportTask, Optional[DocumentImportTask]]:
    """校验并落盘，返回 (新任务, 命中的历史任务)；历史任务非空且不允许重复时抛出 FileExistsError。

    并发保护：主任务携带唯一锁键 ``tenant:sha256``，依赖数据库唯一索引保证
    同一企业同一文件并发上传只会有一个请求成功创建主解析任务，其余请求转为
    历史重复提示或（显式允许重复时）关联到主任务的审计任务。
    """
    file_type = security.detect_type(filename, content)
    sha = security.sha256_hex(content)
    tenant = tenant_id or dedup.tenant_of(user)
    previous = duplicate_task(db, sha, user.username, tenant)
    if previous is not None and not allow_duplicate:
        raise FileExistsError(previous.task_no)
    relative, _ = security.store_file(content, filename, file_type, batch_no)
    options: Dict[str, object] = {}
    if target_module:
        options["target_module"] = target_module
    if allow_duplicate:
        options["allow_duplicate"] = True

    def _build_task(linked: Optional[DocumentImportTask], lock_key: Optional[str]) -> DocumentImportTask:
        return DocumentImportTask(
            task_no=gen_task_no(),
            batch_no=batch_no,
            tenant_id=tenant,
            username=user.username,
            role=user.role,
            filename=security.safe_filename(filename),
            stored_path=relative,
            file_sha256=sha,
            file_size=len(content),
            file_type=file_type,
            status="UPLOADED",
            options_json=_dumps(options) if options else "",
            duplicate_of=linked.id if linked is not None else None,
            dedup_lock_key=lock_key,
        )

    lock_key = None if previous is not None else ("%s:%s" % (tenant, sha))[:120]
    task = _build_task(previous, lock_key)
    savepoint = db.begin_nested()
    try:
        db.add(task)
        db.flush()
        savepoint.commit()
        return task, previous
    except IntegrityError:
        savepoint.rollback()
        # 并发竞态：另一个请求已抢先创建主任务，按历史重复处理，不创建第二个解析任务
        winner = duplicate_task(db, sha, user.username, tenant)
        if winner is None:
            raise
        if not allow_duplicate:
            raise FileExistsError(winner.task_no)
        linked = _build_task(winner, None)
        db.add(linked)
        db.flush()
        return linked, winner


def create_batch_duplicate_task(
    db: Session,
    user: User,
    filename: str,
    content: bytes,
    file_type: str,
    sha256: str,
    batch_no: str,
    primary: DocumentImportTask,
    tenant_id: str,
    target_module: str = "",
) -> DocumentImportTask:
    """同批次重复文件：保留审计记录与原始文件名/顺序，关联主任务，不再重复解析。"""
    options: Dict[str, object] = {}
    if target_module:
        options["target_module"] = target_module
    task = DocumentImportTask(
        task_no=gen_task_no(),
        batch_no=batch_no,
        tenant_id=tenant_id,
        username=user.username,
        role=user.role,
        filename=security.safe_filename(filename),
        stored_path=primary.stored_path,
        file_sha256=sha256,
        file_size=len(content),
        file_type=file_type,
        status="DUPLICATE",
        options_json=_dumps(options) if options else "",
        duplicate_of=primary.id,
        dedup_lock_key=None,
        module=primary.module or "",
        module_label=primary.module_label or "",
        error_message="同一批次内重复文件，已关联主任务 %s，不再重复解析" % primary.task_no,
        finished_at=dt.datetime.now(),
    )
    decision = dedup.batch_duplicate_decision(db, task, primary, viewer=None)
    task.dedup_state = dedup.LEVEL_DUPLICATE
    task.dedup_decision_json = _dumps(decision)
    task.content_fingerprint = primary.content_fingerprint or ""
    task.content_fp_version = primary.content_fp_version or ""
    db.add(task)
    db.flush()
    return task


def refresh_dedup(db: Session, task: DocumentImportTask) -> Optional[dict]:
    """行数据 / 映射 / 模块变化后刷新业务指纹与重复判定（供预览与提交前展示）。"""
    if task.status in ("UPLOADED", "PARSING", "CLASSIFYING", "MAPPING", "DUPLICATE"):
        return None
    dedup.apply_fingerprints(db, task, content_result=None)
    return dedup.evaluate_task_dedup(db, task, viewer=None)


def _segment_pairs(document: dict) -> List[Tuple[dict, dict]]:
    classification = document.get("classification") or {}
    results = classification.get("segments") or []
    pairs = []
    for item in results:
        index = item.get("index")
        if not isinstance(index, int) or index < 0 or index >= len(document.get("segments") or []):
            continue
        pairs.append((document["segments"][index], item))
    return pairs


def _map_context(db: Session, module: str, context: Dict[str, str]) -> Dict[str, str]:
    if not context or not module or not registry.module_meta(module).get("supported"):
        return {}
    if module in registry.CONTEXT_ALIASES:
        return mapping.map_context(module, context)
    headers = list(context.keys())
    result = mapping.map_headers(db, module, headers, use_llm=False)
    mapped: Dict[str, str] = {}
    for column in result["columns"]:
        target = column.get("target")
        if not target:
            continue
        value = str(context.get(column["source"]) or "").strip()
        if value:
            mapped[target] = value
    return mapped


def _row_confidence(columns: List[dict], mapped: Dict[str, str]) -> float:
    scores = [
        float(column.get("confidence") or 0)
        for column in columns
        if column.get("target") and column.get("target") in mapped
    ]
    return min(scores) if scores else 0.0


def _is_total_row(values: List[str]) -> bool:
    if not values:
        return False
    first = str(values[0] or "").strip()
    return first in ("合计", "小计", "总计", "总额", "total", "subtotal")


def _is_footer_row(values: List[str]) -> bool:
    """表尾的「建立人员: 田冲 / 审核日期: ...」是单据信息，不是数据行。"""
    return parsers.looks_like_metadata_row(values)


def _document_metadata(module: str, pairs: List[Tuple[dict, dict]]) -> dict:
    contexts = []
    for segment, _classification in pairs:
        source = str(segment.get("source") or "")
        if segment.get("metadata_context"):
            contexts.append((source, segment.get("metadata_context") or {}, True))
        if segment.get("context"):
            contexts.append((source, segment.get("context") or {}, False))
    return mapping.map_document_metadata(module, contexts)


def _merge_user_metadata(new_meta: dict, old_meta: dict) -> dict:
    """保留用户在预览页人工修正过的元数据值。"""
    old_fields = {
        str(item.get("key")): item for item in (old_meta or {}).get("fields") or [] if item.get("key")
    }
    for entry in new_meta.get("fields") or []:
        previous = old_fields.get(entry.get("key"))
        if previous and previous.get("source_type") == "user":
            entry["value"] = previous.get("value", "")
            entry["raw_value"] = previous.get("raw_value", entry["value"])
            entry["source_type"] = "user"
            entry["status"] = "recognized" if entry["value"] else "empty"
            entry["warning"] = ""
    return new_meta


def _build_rows(
    db: Session,
    task: DocumentImportTask,
    pairs: List[Tuple[dict, dict]],
    allow_llm: bool = True,
    snapshot_override: Optional[Dict[str, dict]] = None,
) -> Dict[str, dict]:
    """按片段生成预览行；返回按来源分组的映射快照。"""
    module = task.module
    snapshot: Dict[str, dict] = {}
    drafts: List[dict] = []

    for segment, _classification in pairs:
        source = segment.get("source") or "未命名"
        headers = [str(h) for h in segment.get("headers") or []]
        if not headers:
            continue
        template_info = {}
        if snapshot_override and source in snapshot_override:
            result = dict(snapshot_override[source])
            template_info = result.get("template") or {}
        elif module and registry.module_meta(module).get("supported"):
            result, template_info = templates.resolve_segment(
                db, module, task.file_type, segment, use_llm=allow_llm
            )
        else:
            result = {
                "module": module,
                "template_signature": mapping.template_signature(headers),
                "columns": [
                    {"source": header, "target": "", "label": "", "confidence": 0.0, "source_type": "unmapped"}
                    for header in headers
                ],
                "missing_required": [],
                "low_confidence": [],
                "warnings": [],
            }
        partner = templates.partner_info(module, segment)
        result["layout"] = templates.layout_of(segment)
        result["partner"] = partner
        result["template"] = template_info
        snapshot[source] = result
        context_mapped = _map_context(db, module, segment.get("context") or {})

        for index, raw_row in enumerate(segment.get("rows") or [], start=1):
            raw_values = [str(cell) for cell in raw_row]
            if _is_total_row(raw_values) or _is_footer_row(raw_values):
                reason = (
                    "合计行已自动排除，不参与导入"
                    if _is_total_row(raw_values)
                    else "表尾信息行已自动排除，不参与导入"
                )
                drafts.append(
                    {
                        "raw": raw_values,
                        "mapped": {},
                        "normalized": {},
                        "match": {},
                        "issues": [{"level": "warning", "field": "", "message": reason}],
                        "confidence": 0.0,
                        "status": "excluded",
                        "excluded": True,
                        "source": source,
                        "index": index,
                        "headers": headers,
                        "context": segment.get("context") or {},
                        "metadata_context": segment.get("metadata_context") or {},
                        "layout": segment.get("layout") or {},
                    }
                )
                continue

            mapped = mapping.apply_mapping(raw_values, result["columns"])
            for field, value in context_mapped.items():
                mapped.setdefault(field, value)
            normalized, notes = normalize.normalize_row(module, mapped) if module else (dict(mapped), [])
            normalize_errors = [
                {
                    "level": "error",
                    "field": note.get("field", ""),
                    "message": note.get("detail", ""),
                    "suggestion": "请检查该字段格式（日期建议 YYYY-MM-DD，数量/金额使用数字），在预览中仅修正错误字段即可",
                }
                for note in notes
                if note.get("error")
            ]
            match = matching.apply_match(module, normalized, db) if module else {}
            drafts.append(
                {
                    "raw": raw_values,
                    "mapped": mapped,
                    "normalized": normalized,
                    "match": match,
                    "issues": normalize_errors,
                    "normalize_notes": notes,
                    "confidence": _row_confidence(result["columns"], mapped),
                    "status": "pending",
                    "excluded": False,
                    "source": source,
                    "index": index,
                    "headers": headers,
                    "context": segment.get("context") or {},
                    "metadata_context": segment.get("metadata_context") or {},
                    "layout": segment.get("layout") or {},
                }
            )

    # 文件内重复检查：名称/编码/单号+商品
    duplicate_keys: Dict[str, int] = {}
    for position, draft in enumerate(drafts, start=1):
        if draft["excluded"] or not module:
            continue
        key = validation.duplicate_key(module, draft["normalized"])
        if key and key not in duplicate_keys:
            duplicate_keys[key] = position

    # 入库单按「入库单号」聚合为一张草稿：同一单号的行必须共享表头信息
    if module == "inbound":
        group_headers: Dict[str, tuple] = {}
        for draft in drafts:
            if draft["excluded"]:
                continue
            normalized = draft["normalized"]
            key = str(normalized.get("inbound_no") or "").strip() or "__TASK__"
            signature = tuple(
                str(normalized.get(field) or "").strip()
                for field in ("supplier_name", "warehouse_name", "purchase_order_no", "receipt_date")
            )
            if key not in group_headers:
                group_headers[key] = signature
            elif group_headers[key] != signature:
                draft["issues"].append(
                    {
                        "level": "error",
                        "field": "",
                        "message": "同一入库单号的表头信息（供应商/入库仓库/关联采购订单/入库日期）不一致，请拆分为不同入库单号",
                    }
                )

    allow_low = bool(task.options_json and _loads(task.options_json, {}).get("allow_low_confidence"))
    for position, draft in enumerate(drafts, start=1):
        if draft["status"] == "excluded":
            row = DocumentImportRow(
                task_id=task.id,
                row_no=position,
                source_location="%s 第 %d 行" % (draft["source"], draft["index"]),
                raw_json=_dumps(
                    {
                        "headers": draft["headers"],
                        "values": draft["raw"],
                        "context": draft["context"],
                        "metadata_context": draft.get("metadata_context") or {},
                        "layout": draft.get("layout") or {},
                        "source": draft["source"],
                        "index": draft["index"],
                    }
                ),
                mapped_json=_dumps(draft["mapped"]),
                normalized_json="{}",
                match_json="{}",
                issues_json=_dumps(draft["issues"]),
                confidence=0.0,
                status="excluded",
                excluded=True,
            )
            db.add(row)
            continue

        outcome = validation.validate_row(
            db,
            module,
            draft["normalized"],
            draft["match"],
            draft["confidence"],
            allow_low_confidence=allow_low,
            duplicate_keys=duplicate_keys,
            row_no=position,
        )
        issues = list(draft["issues"]) + list(outcome["issues"])
        notes = list(draft.get("normalize_notes") or [])
        if any(item.get("level") == "error" for item in issues + notes):
            status = "error"
        elif any(item.get("level") == "warning" for item in issues + notes):
            status = "warning"
        else:
            status = outcome["status"]
        row = DocumentImportRow(
            task_id=task.id,
            row_no=position,
            source_location="%s 第 %d 行" % (draft["source"], draft["index"]),
            raw_json=_dumps(
                {
                    "headers": draft["headers"],
                    "values": draft["raw"],
                    "context": draft["context"],
                    "metadata_context": draft.get("metadata_context") or {},
                    "layout": draft.get("layout") or {},
                    "source": draft["source"],
                    "index": draft["index"],
                }
            ),
            mapped_json=_dumps(draft["mapped"]),
            normalized_json=_dumps(draft["normalized"]),
            match_json=_dumps(draft["match"]),
            issues_json=_dumps(issues + notes),
            confidence=outcome["confidence"],
            status=status,
        )
        db.add(row)

    db.flush()
    return snapshot


def _task_parse_summary(task: DocumentImportTask, document: dict) -> dict:
    return {
        "file_type": task.file_type,
        "kind": document.get("kind"),
        "metadata": document.get("metadata") or {},
        "warnings": document.get("warnings") or [],
        "segments": [
            {
                "source": segment.get("source"),
                "headers": (segment.get("headers") or [])[:50],
                "row_count": len(segment.get("rows") or []),
                "warnings": segment.get("warnings") or [],
            }
            for segment in document.get("segments") or []
        ],
        "classification": document.get("classification") or {},
    }


def _content_duplicate_target(
    db: Session, task: DocumentImportTask, content_fp: dict
) -> Optional[DocumentImportTask]:
    """查找同企业内已解析的相同规范化内容任务（只向前看，保证最早上传者为主任务）。"""
    fingerprint = str(content_fp.get("fingerprint") or "")
    if not fingerprint:
        return None
    rows = db.scalars(
        select(DocumentImportTask)
        .where(DocumentImportTask.tenant_id == dedup.tenant_of(task))
        .where(DocumentImportTask.content_fingerprint == fingerprint)
        .where(DocumentImportTask.content_fp_version == str(content_fp.get("version") or ""))
        .where(DocumentImportTask.id < task.id)
        .where(DocumentImportTask.stored_path != task.stored_path)
        .where(DocumentImportTask.status != "DUPLICATE")
        .order_by(DocumentImportTask.id.asc())
        .limit(10)
    ).all()
    if not rows:
        return None
    rows.sort(key=lambda item: (0 if item.dedup_lock_key else 1, item.id))
    return rows[0]


def process_uploaded_task(db: Session, task: DocumentImportTask) -> List[DocumentImportTask]:
    """解析上传文件并按业务类型拆分任务；返回本批次全部任务。

    幂等保护：通过条件更新原子抢占 UPLOADED → PARSING，后台任务被重复投递
    或并发执行时只有一个执行者能继续解析，不会重复生成预览行或重复触发导入。
    """
    if task.status not in ("UPLOADED", "PARSING"):
        return [task]
    started = dt.datetime.now()
    claimed = db.execute(
        update(DocumentImportTask)
        .where(DocumentImportTask.id == task.id)
        .where(DocumentImportTask.status == "UPLOADED")
        .values(status="PARSING", started_at=started)
    )
    if claimed.rowcount != 1:
        db.expire(task, ["status", "started_at"])
        return [task]
    db.expire(task, ["status", "started_at"])
    task.status = "PARSING"
    task.started_at = started
    db.add(task)
    db.flush()

    options = _loads(task.options_json, {})
    allow_reimport = bool(options.get("allow_duplicate"))
    timings: Dict[str, float] = {}

    path = security.absolute_path(task.stored_path)
    t0 = time.perf_counter()
    document = parsers.parse_document(path, task.file_type)
    timings["parse_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    t0 = time.perf_counter()
    content_fp = dedup.compute_content_fingerprint(document, task.file_type)
    timings["content_fp_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    # 智能单据导入支持的 Word/Excel/CSV 均走结构化解析，无需 OCR；图片/PDF 不在此导入入口
    timings["ocr_ms"] = 0.0

    # 内容级去重：非显式允许重复时，命中历史相同内容直接标记重复，不再生成相同预览
    if content_fp.get("fingerprint") and not allow_reimport:
        duplicate_target = _content_duplicate_target(db, task, content_fp)
        if duplicate_target is not None:
            dedup.apply_fingerprints(
                db,
                task,
                content_result=content_fp,
                profile={"fingerprint": "", "key": "", "summary": {}},
            )
            decision = dedup.evaluate_task_dedup(db, task, viewer=None)
            historical = decision.get("historical") or {}
            task.duplicate_of = historical.get("id") or duplicate_target.id
            task.status = "DUPLICATE"
            task.module = task.module or duplicate_target.module
            task.module_label = task.module_label or duplicate_target.module_label
            task.finished_at = dt.datetime.now()
            task.error_message = "内容与历史任务 %s 重复，已跳过重复解析" % duplicate_target.task_no
            task.result_json = _dumps(
                {
                    "parse": {
                        "file_type": task.file_type,
                        "kind": document.get("kind"),
                        "warnings": document.get("warnings") or [],
                        "segments": [],
                    },
                    "classification": {"duplicate_of": task.duplicate_of},
                    "timings": timings,
                }
            )
            db.add(task)
            db.flush()
            logger.info("doc_import content duplicate task=%s -> %s timings=%s", task.task_no, duplicate_target.task_no, timings)
            return [task]

    task.status = "CLASSIFYING"
    db.add(task)
    db.flush()
    classification = classifier.classify_document(document)

    # 业务中心/单据入口预选的类型优先：仍完成解析与后续映射/校验，不跳过任何校验步骤。
    target_module = str(_loads(task.options_json, {}).get("target_module") or "").strip()
    if target_module and registry.is_supported(target_module):
        label = registry.MODULE_LABELS.get(target_module, target_module)
        for item in classification.get("segments") or []:
            item["module"] = target_module
            item["module_label"] = label
            item["source"] = "manual"
            item["supported"] = True
            item["reason"] = ""
        warnings = classification.get("warnings")
        if not isinstance(warnings, list):
            warnings = []
            classification["warnings"] = warnings
        warnings.append("已按入口上下文预选业务类型「%s」，未采用自动识别结果" % label)
        document["classification"] = classification
    else:
        target_module = ""

    pairs = _segment_pairs(document)
    grouped: Dict[str, List[Tuple[dict, dict]]] = {}
    for segment, item in pairs:
        grouped.setdefault(item.get("module") or "", []).append((segment, item))

    if not grouped:
        raise parsers.ParseError("文件中没有可识别的内容")

    # 未知业务类型：保留全部片段，用户可在页面上手动指定模块
    order = [module for module in grouped if module]
    if "" in grouped:
        order.append("")

    created: List[DocumentImportTask] = []
    for position, module in enumerate(order):
        target = task if position == 0 else _clone_task(db, task, module)
        target.module = module
        target.module_label = registry.MODULE_LABELS.get(module, "未识别")
        target.status = "MAPPING"
        target.confidence = max(
            [float(item.get("confidence") or 0) for _, item in grouped[module]] or [0.0]
        )
        target.detection_source = (
            "manual"
            if target_module
            else "ai" if any(item.get("source") == "ai" for _, item in grouped[module]) else "rule"
        )
        target.source_label = "、".join(
            sorted({str(segment.get("source") or "") for segment, _ in grouped[module]})
        )[:120]
        target.result_json = _dumps(
            {
                "parse": _task_parse_summary(target, document),
                "classification": classification,
            }
        )
        db.add(target)
        db.flush()
        snapshot = _build_rows(db, target, grouped[module])
        target.mapping_json = _dumps(
            {
                "segments": snapshot,
                "module": module,
                "document_metadata": _document_metadata(module, grouped[module]),
            }
        )
        target.row_total = _count_rows(db, target.id)
        target.status = "PREVIEW_READY" if target.row_total else "FAILED"
        if not target.row_total:
            target.error_message = "未能从该片段读取到有效数据行"
        target.finished_at = dt.datetime.now()
        db.add(target)
        db.flush()

        # 第二/三层：内容指纹 + 业务指纹 + 统一重复判定（复用本次解析结果，不重复解析）
        t_fp = time.perf_counter()
        dedup.apply_fingerprints(db, target, content_result=content_fp)
        timings["business_fp_ms"] = round((time.perf_counter() - t_fp) * 1000, 2)
        t_query = time.perf_counter()
        decision = dedup.evaluate_task_dedup(db, target, viewer=None)
        timings["dedup_query_ms"] = round((time.perf_counter() - t_query) * 1000, 2)
        result_payload = _loads(target.result_json, {})
        result_payload["timings"] = timings
        target.result_json = _dumps(result_payload)
        if decision.get("level") == dedup.LEVEL_DUPLICATE and not target.duplicate_of:
            historical = decision.get("historical") or {}
            target.duplicate_of = historical.get("id")
        db.add(target)
        db.flush()
        logger.info(
            "doc_import dedup task=%s module=%s level=%s match=%s timings=%s",
            target.task_no,
            module,
            decision.get("level"),
            decision.get("match_type"),
            timings,
        )
        created.append(target)

    return created


def _clone_task(db: Session, source: DocumentImportTask, module: str) -> DocumentImportTask:
    clone = DocumentImportTask(
        task_no=gen_task_no(),
        batch_no=source.batch_no,
        tenant_id=source.tenant_id,
        username=source.username,
        role=source.role,
        filename=source.filename,
        stored_path=source.stored_path,
        file_sha256=source.file_sha256,
        file_size=source.file_size,
        file_type=source.file_type,
        status="MAPPING",
        duplicate_of=source.duplicate_of,
        # 同一文件拆分的多条任务共用文件锁，但锁键只由原主任务持有，避免唯一索引冲突
        dedup_lock_key=None,
    )
    db.add(clone)
    db.flush()
    return clone


def _count_rows(db: Session, task_id: int) -> int:
    from sqlalchemy import func

    return int(db.scalar(select(func.count()).select_from(DocumentImportRow).where(DocumentImportRow.task_id == task_id)) or 0)


def rebuild_rows(db: Session, task: DocumentImportTask, use_llm: bool = True) -> None:
    """兼容入口：按现有原始数据重建映射与校验结果。"""
    _rebuild_from_rows(db, task)


def _pairs_from_raw(raw_rows: List[dict], task: DocumentImportTask) -> List[Tuple[dict, dict]]:
    segments: Dict[str, dict] = {}
    for item in raw_rows:
        source = item.get("source") or "未命名"
        segment = segments.get(source)
        if segment is None:
            segment = {
                "source": source,
                "kind": "table",
                "headers": item.get("headers") or [],
                "rows": [],
                "lines": [],
                "context": item.get("context") or {},
                "metadata_context": item.get("metadata_context") or {},
                "layout": item.get("layout") or {},
                "warnings": [],
            }
            segments[source] = segment
        segment["rows"].append(item.get("values") or [])
    return [(segment, {"module": task.module}) for segment in segments.values()]


def snapshot_raw_rows(task: DocumentImportTask) -> List[dict]:
    rows = []
    for row in task.rows:
        raw = _loads(row.raw_json, {})
        if raw:
            rows.append(raw)
    return rows


def remap_task(db: Session, task: DocumentImportTask, overrides: Dict[str, Dict[str, str]], user: User) -> dict:
    """应用用户手动映射：只允许映射到当前模块的真实字段。"""
    allowed = set(registry.allowed_fields(task.module))
    snapshot = _loads(task.mapping_json, {})
    segments = snapshot.get("segments") or {}
    if not segments:
        raise ValueError("任务还没有字段映射结果，无法重映射")
    changed = 0
    for source, header_map in (overrides or {}).items():
        segment = segments.get(source)
        if segment is None:
            continue
        for column in segment.get("columns") or []:
            if column.get("source") not in header_map:
                continue
            target = (header_map.get(column["source"]) or "").strip()
            if target and target not in allowed:
                raise ValueError("字段「%s」不属于当前模块，不能映射" % target)
            column["target"] = target
            column["label"] = registry.field_label(task.module, target) if target else ""
            column["confidence"] = 1.0 if target else 0.0
            column["source_type"] = "user" if target else "unmapped"
            changed += 1
    if not changed:
        raise ValueError("没有匹配到需要修改的列")
    task.mapping_json = _dumps(snapshot)
    db.add(task)
    db.flush()
    _rebuild_from_rows(db, task, segments)
    _append_audit(
        task,
        "remap",
        "人工修正字段映射 %d 列：%s"
        % (
            changed,
            "；".join(
                "%s→%s" % (source, header_map)
                for source, header_map in (overrides or {}).items()
            )[:500],
        ),
        user.username,
    )
    templates.learn_from_task(db, task, user.username, source="user")
    db.add(task)
    db.flush()
    refresh_dedup(db, task)
    return {"changed": changed, "status": task.status, "row_total": task.row_total}


def reclassify_task(db: Session, task: DocumentImportTask, module: str, user: User) -> dict:
    """人工指定目标模块：清空旧映射，按新模块重新映射与校验。"""
    if module and module not in registry.MODULES:
        raise ValueError("不支持的目标模块")
    task.module = module
    task.module_label = registry.MODULE_LABELS.get(module, "未识别")
    task.detection_source = "manual"
    task.status = "MAPPING"
    task.options_json = _dumps({**_loads(task.options_json, {}), "allow_low_confidence": False})
    db.add(task)
    db.flush()
    _rebuild_from_rows(db, task)
    refresh_dedup(db, task)
    return {"module": module, "status": task.status, "row_total": task.row_total}


def _rebuild_from_rows(db: Session, task: DocumentImportTask, snapshot_override: Optional[Dict[str, dict]] = None) -> None:
    raw_rows = snapshot_raw_rows(task)
    if not raw_rows:
        raise ValueError("任务缺少原始数据，无法重新映射")
    previous_mapping = _loads(task.mapping_json, {})
    if not isinstance(previous_mapping, dict):
        previous_mapping = {}
    db.execute(sa_delete(DocumentImportRow).where(DocumentImportRow.task_id == task.id))
    db.expire(task, ["rows"])
    db.flush()
    pairs = _pairs_from_raw(raw_rows, task)
    snapshot = _build_rows(db, task, pairs, snapshot_override=snapshot_override)
    document_metadata = _document_metadata(task.module, pairs)
    if previous_mapping.get("module") == task.module and previous_mapping.get("document_metadata"):
        document_metadata = _merge_user_metadata(
            document_metadata, previous_mapping.get("document_metadata")
        )
    merged_snapshot = {
        "segments": snapshot,
        "module": task.module,
        "document_metadata": document_metadata,
    }
    if previous_mapping.get("audit_log"):
        merged_snapshot["audit_log"] = previous_mapping.get("audit_log")
    task.mapping_json = _dumps(merged_snapshot)
    task.row_total = _count_rows(db, task.id)
    task.status = "PREVIEW_READY" if task.row_total else "FAILED"
    task.error_message = "" if task.row_total else "没有可预览的数据行"
    task.finished_at = dt.datetime.now()
    db.add(task)
    db.flush()


def validate_again(db: Session, task: DocumentImportTask, options: Optional[dict] = None) -> dict:
    """重新匹配与校验：不重新解析文件，只按最新主数据刷新行状态。"""
    if task.status in ("COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED"):
        raise ValueError("已完成或已取消的任务不能重新校验")
    allow_low = bool((options or {}).get("allow_low_confidence"))
    if options:
        task.options_json = _dumps({**_loads(task.options_json, {}), **options})
    for row in task.rows:
        if row.excluded or row.status in ("imported", "skipped"):
            continue
        normalized = _loads(row.normalized_json, {})
        confidence = float(row.confidence or 0)
        match = matching.apply_match(task.module, normalized, db) if task.module else {}
        outcome = validation.validate_row(
            db,
            task.module,
            normalized,
            match,
            confidence,
            allow_low_confidence=allow_low,
        )
        existing_notes = [
            item
            for item in _loads(row.issues_json, [])
            if item.get("level") == "warning" and "归一化" in str(item.get("message", ""))
        ]
        row.match_json = _dumps(match)
        row.issues_json = _dumps(outcome["issues"] + existing_notes)
        row.status = outcome["status"]
    task.status = "PREVIEW_READY"
    task.error_message = ""
    db.add(task)
    db.flush()
    refresh_dedup(db, task)
    return {"status": task.status}


def update_row(
    db: Session,
    task: DocumentImportTask,
    row: DocumentImportRow,
    values: Optional[Dict[str, object]] = None,
    excluded: Optional[bool] = None,
    username: str = "user",
) -> dict:
    """用户修改单行数据或排除该行。"""
    if task.status in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED"):
        raise ValueError("当前任务状态不允许修改数据")
    if row.status in ("imported", "skipped"):
        raise ValueError("已导入或已跳过的行不能修改")
    if excluded is not None:
        row.excluded = bool(excluded)
        if row.excluded:
            row.status = "excluded"
            row.issues_json = _dumps(
                [{"level": "warning", "field": "", "message": "用户已排除该行，不参与导入"}]
            )
            db.add(row)
            db.flush()
            return _serialize_row(row)

    changed_fields: List[str] = []
    if values:
        normalized = _loads(row.normalized_json, {})
        mapped = _loads(row.mapped_json, {})
        for field, value in values.items():
            if field not in registry.allowed_fields(task.module):
                raise ValueError("字段「%s」不属于当前模块" % field)
            try:
                result, note = normalize.normalize_field(task.module, field, value)
            except ValueError as exc:
                raise ValueError("%s：%s" % (registry.field_label(task.module, field), exc)) from exc
            normalized[field] = result
            mapped[field] = str(value)
            changed_fields.append(field)
        row.normalized_json = _dumps(normalized)
        row.mapped_json = _dumps(mapped)
    normalized = _loads(row.normalized_json, {})
    match = matching.apply_match(task.module, normalized, db) if task.module else {}
    outcome = validation.validate_row(
        db,
        task.module,
        normalized,
        match,
        float(row.confidence or 0),
        allow_low_confidence=bool(_loads(task.options_json, {}).get("allow_low_confidence")),
    )
    row.match_json = _dumps(match)
    row.issues_json = _dumps(outcome["issues"])
    row.status = outcome["status"]
    db.add(row)
    if changed_fields:
        _append_audit(
            task,
            "update_row",
            "第 %d 行修改字段：%s" % (row.row_no, "、".join(changed_fields)),
            username,
        )
        db.add(task)
    db.flush()
    if changed_fields:
        refresh_dedup(db, task)
    return _serialize_row(row)


def update_row_match(
    db: Session,
    task: DocumentImportTask,
    row: DocumentImportRow,
    target: str,
    entity_id: int,
    username: str,
    learn_alias: bool = True,
    supplier_name: str = "",
) -> dict:
    """人工纠正单行匹配结果（商品/往来单位/仓库），并沉淀已确认别名。"""
    if task.status in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED"):
        raise ValueError("当前任务状态不允许修改匹配")
    if row.status in ("imported", "skipped"):
        raise ValueError("已导入或已跳过的行不能修改匹配")
    from ...models import Customer, Supplier, Warehouse
    from . import aliases as alias_service

    normalized = _loads(row.normalized_json, {})
    match = _loads(row.match_json, {})
    target = str(target or "").strip()
    entity_id = int(entity_id or 0)
    if entity_id <= 0:
        raise ValueError("请选择要匹配的系统记录")

    if target == "product":
        product = db.get(matching.Product, entity_id)
        if product is None:
            raise ValueError("商品不存在")
        match["product"] = matching._result(
            "matched",
            entity_id=product.id,
            name=product.name,
            method="人工确认",
            confidence=1.0,
        )
        if learn_alias:
            raw_name = str(
                normalized.get("item.product_name")
                or normalized.get("product_name")
                or normalized.get("name")
                or ""
            ).strip()
            raw_code = str(
                normalized.get("item.supplier_code")
                or normalized.get("supplier_code")
                or ""
            ).strip()
            supplier = supplier_name or str(normalized.get("supplier_name") or "").strip()
            alias_service.confirm_alias(
                db,
                product_id=product.id,
                alias=raw_name,
                alias_type="name",
                supplier_name=supplier,
                username=username,
                source="manual",
            )
            if raw_code and raw_code != product.sku:
                alias_service.confirm_alias(
                    db,
                    product_id=product.id,
                    alias=raw_code,
                    alias_type="supplier_code",
                    supplier_name=supplier,
                    username=username,
                    source="manual",
                )
        alias_detail = "商品→%s(%s)" % (product.name, product.sku)
    elif target == "parent":
        product = db.get(matching.Product, entity_id)
        if product is None:
            raise ValueError("成品不存在")
        match["parent"] = matching._result(
            "matched",
            entity_id=product.id,
            name=product.name,
            method="人工确认",
            confidence=1.0,
        )
        alias_detail = "成品→%s(%s)" % (product.name, product.sku)
    elif target == "partner":
        if task.module in ("purchase_order", "inbound", "supplier"):
            partner = db.get(Supplier, entity_id)
            if partner is None:
                raise ValueError("供应商不存在")
        else:
            partner = db.get(Customer, entity_id)
            if partner is None:
                raise ValueError("客户不存在")
        match["partner"] = matching._result(
            "matched",
            entity_id=partner.id,
            name=partner.name,
            method="人工确认",
            confidence=1.0,
        )
        if learn_alias:
            raw_name = str(
                normalized.get("supplier_name")
                or normalized.get("customer_name")
                or ""
            ).strip()
            if raw_name:
                alias_service.confirm_partner_alias(
                    db,
                    kind="supplier" if isinstance(partner, Supplier) else "customer",
                    entity_id=partner.id,
                    alias=raw_name,
                    username=username,
                )
        alias_detail = "往来单位→%s" % partner.name
    elif target == "warehouse":
        warehouse = db.get(Warehouse, entity_id)
        if warehouse is None:
            raise ValueError("仓库不存在")
        match["warehouse"] = {
            "status": "matched",
            "entity_id": warehouse.id,
            "name": warehouse.name,
            "code": warehouse.code,
            "is_active": bool(warehouse.is_active),
        }
        alias_detail = "仓库→%s" % warehouse.name
    else:
        raise ValueError("不支持的人工匹配目标：%s" % target)

    outcome = validation.validate_row(
        db,
        task.module,
        normalized,
        match,
        float(row.confidence or 0),
        allow_low_confidence=bool(_loads(task.options_json, {}).get("allow_low_confidence")),
    )
    row.match_json = _dumps(match)
    row.issues_json = _dumps(outcome["issues"])
    row.status = outcome["status"]
    db.add(row)
    _append_audit(task, "manual_match", "第 %d 行人工匹配：%s" % (row.row_no, alias_detail), username)
    db.add(task)
    db.flush()
    refresh_dedup(db, task)
    return _serialize_row(row)


def update_document_metadata(
    db: Session, task: DocumentImportTask, values: Dict[str, object], user: User
) -> dict:
    """人工修正单据级元数据：只允许修改当前模块声明的元数据字段。"""
    if task.status in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED"):
        raise ValueError("当前任务状态不允许修改单据元数据")
    definitions = registry.metadata_fields(task.module)
    if not definitions:
        raise ValueError("当前业务类型没有可维护的单据元数据")
    mapping_snapshot = _loads(task.mapping_json, {})
    if not isinstance(mapping_snapshot, dict):
        mapping_snapshot = {}
    doc_meta = mapping_snapshot.get("document_metadata") or {}
    existing = {
        str(item.get("key")): dict(item)
        for item in doc_meta.get("fields") or []
        if item.get("key")
    }
    for field, raw in (values or {}).items():
        if field not in definitions:
            raise ValueError("字段「%s」不属于单据元数据" % field)
        meta = definitions[field]
        text = "" if raw is None else str(raw).strip()
        normalized = ""
        if text:
            try:
                normalized, _note = normalize.normalize_field(task.module, field, text)
            except ValueError as exc:
                raise ValueError("%s：%s" % (meta.get("label", field), exc)) from exc
            normalized = str(normalized or "")
        entry = existing.get(field) or {
            "key": field,
            "label": meta.get("label", field),
            "type": meta.get("type", "text"),
            "raw_label": "",
            "source": "",
        }
        entry.update(
            {
                "label": meta.get("label", field),
                "type": meta.get("type", "text"),
                "value": normalized,
                "raw_value": text,
                "source_type": "user",
                "status": "recognized" if normalized else "empty",
                "warning": "",
            }
        )
        existing[field] = entry

    unrecognized = doc_meta.get("unrecognized") or []
    warnings = [
        "未识别的单据元数据「%s：%s」，已保留原始值但不会写入业务字段"
        % (item.get("label", ""), item.get("value", ""))
        for item in unrecognized
    ]
    fields: List[dict] = []
    for field, meta in definitions.items():
        entry = existing.get(field)
        if entry is None:
            entry = {
                "key": field,
                "label": meta.get("label", field),
                "type": meta.get("type", "text"),
                "value": "",
                "raw_value": "",
                "raw_label": "",
                "source": "",
                "source_type": "unmapped",
                "status": "empty",
                "warning": "",
            }
        if entry.get("status") == "invalid" and entry.get("warning"):
            warnings.append(entry["warning"])
        fields.append(entry)
    doc_meta = {
        **doc_meta,
        "fields": fields,
        "unrecognized": unrecognized,
        "warnings": warnings,
    }
    mapping_snapshot["document_metadata"] = doc_meta
    task.mapping_json = _dumps(mapping_snapshot)
    _append_audit(
        task,
        "update_metadata",
        "人工修正历史元数据：%s" % "、".join(sorted(values.keys()))[:500],
        user.username,
    )
    db.add(task)
    db.flush()
    refresh_dedup(db, task)
    return {"document_metadata": doc_meta}


def cancel_task(db: Session, task: DocumentImportTask, reason: str = "") -> dict:
    if task.status in ("COMPLETED", "PARTIALLY_COMPLETED"):
        raise ValueError("已导入完成的任务不能取消，请使用撤销")
    if task.status == "CANCELLED":
        return {"status": task.status}
    task.status = "CANCELLED"
    task.error_message = reason or "用户取消"
    task.finished_at = dt.datetime.now()
    db.add(task)
    db.flush()
    return {"status": task.status}


def _serialize_row(row: DocumentImportRow) -> dict:
    return {
        "id": row.id,
        "row_no": row.row_no,
        "source_location": row.source_location,
        "raw": _loads(row.raw_json, {}),
        "mapped": _loads(row.mapped_json, {}),
        "normalized": _loads(row.normalized_json, {}),
        "match": _loads(row.match_json, {}),
        "issues": _loads(row.issues_json, []),
        "confidence": row.confidence,
        "status": row.status,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "entity_no": row.entity_no,
        "error": row.error,
        "excluded": row.excluded,
    }


def serialize_task(task: DocumentImportTask, include_rows: bool = False) -> dict:
    mapping_snapshot = _loads(task.mapping_json, {})
    if not isinstance(mapping_snapshot, dict):
        mapping_snapshot = {}
    result = _loads(task.result_json, {})
    if not isinstance(result, dict):
        result = {}
    data = {
        "id": task.id,
        "task_no": task.task_no,
        "batch_no": task.batch_no,
        "tenant_id": task.tenant_id,
        "username": task.username,
        "filename": task.filename,
        "file_type": task.file_type,
        "file_size": task.file_size,
        "file_sha256": task.file_sha256,
        "source_label": task.source_label,
        "module": task.module,
        "module_label": task.module_label or registry.MODULE_LABELS.get(task.module, "未识别"),
        "status": task.status,
        "confidence": task.confidence,
        "detection_source": task.detection_source,
        "row_total": task.row_total,
        "success_count": task.success_count,
        "failed_count": task.failed_count,
        "skipped_count": task.skipped_count,
        "duplicate_of": task.duplicate_of,
        "allow_reimport": bool(_loads(task.options_json, {}).get("allow_duplicate")),
        "error_message": task.error_message,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
        "mapping": mapping_snapshot,
        "document_metadata": mapping_snapshot.get("document_metadata") or {},
        "audit_log": mapping_snapshot.get("audit_log") or [],
        "parse": result.get("parse") or {},
        "result": {key: result.get(key) for key in ("failures", "undo", "options", "finished_at", "timings") if key in result},
        "supported": registry.is_supported(task.module),
        # ---- 智能重复单据识别 7.0 ----
        "content_fingerprint": task.content_fingerprint,
        "content_fp_version": task.content_fp_version,
        "content_kind": task.content_kind,
        "extract_method": task.extract_method,
        "extract_confidence": task.extract_confidence,
        "fingerprint_at": task.fingerprint_at,
        "fingerprint_summary": _loads(task.fingerprint_summary, {}),
        "business_fingerprint": task.business_fingerprint,
        "business_fp_version": task.business_fp_version,
        "business_key": task.business_key,
        "business_summary": _loads(task.business_summary_json, {}).get("summary") or {},
        "dedup_state": task.dedup_state,
        "dedup": dedup.serialize_decision(task),
    }
    if include_rows:
        data["rows"] = [_serialize_row(row) for row in task.rows]
    return data


def preview(db: Session, task: DocumentImportTask, page: int = 1, page_size: int = 50, status: str = "") -> dict:
    rows = sorted(task.rows, key=lambda item: item.row_no)
    if status:
        rows = [row for row in rows if row.status == status]
    total = len(rows)
    start = max(page - 1, 0) * page_size
    items = [_serialize_row(row) for row in rows[start : start + page_size]]
    counts = validation.summarize(_serialize_row(row) for row in task.rows)
    mapping_snapshot = _loads(task.mapping_json, {})
    if not isinstance(mapping_snapshot, dict):
        mapping_snapshot = {}
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": items,
        "counts": counts,
        "mapping": mapping_snapshot,
        "document_metadata": mapping_snapshot.get("document_metadata") or {},
    }


def process_task_by_id(task_id: int) -> None:
    """后台线程入口：独立会话、异常兜底，绝不让解析异常把任务卡在中间状态。"""
    db = SessionLocal()
    try:
        task = db.get(DocumentImportTask, task_id)
        if task is None:
            return
        process_uploaded_task(db, task)
        db.commit()
    except Exception as exc:  # noqa: BLE001 解析失败要落库为可读错误
        db.rollback()
        logger.exception("文档导入任务 %s 处理失败", task_id)
        try:
            task = db.get(DocumentImportTask, task_id)
            if task is not None:
                task.status = "FAILED"
                task.error_message = str(exc)[:1000] or "文件解析失败"
                task.finished_at = dt.datetime.now()
                db.add(task)
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
    finally:
        db.close()


def build_report(task: DocumentImportTask) -> dict:
    """导入报告：文件、识别、映射、统计、失败原因、撤销记录一次性交付。"""
    data = serialize_task(task)
    rows = [_serialize_row(row) for row in sorted(task.rows, key=lambda item: item.row_no)]
    failures = []
    for row in rows:
        if row["status"] in ("failed", "error"):
            reasons = [
                issue.get("message")
                for issue in (row.get("issues") or [])
                if issue.get("level") == "error"
            ]
            failures.append(
                {
                    "row_no": row["row_no"],
                    "source_location": row["source_location"],
                    "reason": row.get("error") or "；".join(reasons) or "校验未通过",
                }
            )
    data["counts"] = validation.summarize(rows)
    data["failures"] = failures
    data["rows"] = rows[:2000]
    data["generated_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return data


def build_report_xlsx(task: DocumentImportTask) -> bytes:
    """把报告导出为 xlsx：汇总、失败明细、预览数据三个工作表。"""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    report = build_report(task)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "导入报告"
    summary.append(["项目", "内容"])
    for cell in summary[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="E8EEF9")
    pairs = [
        ("任务号", report.get("task_no")),
        ("批次号", report.get("batch_no")),
        ("文件名", report.get("filename")),
        ("文件类型", report.get("file_type")),
        ("文件 SHA256", report.get("file_sha256")),
        ("目标模块", report.get("module_label")),
        ("任务状态", report.get("status")),
        ("识别置信度", report.get("confidence")),
        ("总行数", report.get("row_total")),
        ("成功", report.get("success_count")),
        ("跳过", report.get("skipped_count")),
        ("失败", report.get("failed_count")),
        ("错误信息", report.get("error_message")),
        ("生成时间", report.get("generated_at")),
    ]
    for key, value in pairs:
        summary.append([key, value])
    summary.column_dimensions["A"].width = 18
    summary.column_dimensions["B"].width = 60

    failed_sheet = workbook.create_sheet("失败明细")
    failed_sheet.append(["行号", "来源位置", "失败原因"])
    for cell in failed_sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="FDE68A")
    for item in report.get("failures") or []:
        failed_sheet.append([item.get("row_no"), item.get("source_location"), item.get("reason")])
    failed_sheet.column_dimensions["C"].width = 60

    mapping_sheet = workbook.create_sheet("字段映射")
    mapping_sheet.append(["来源", "原始列", "ERP 字段", "置信度", "来源方式"])
    for cell in mapping_sheet[1]:
        cell.font = Font(bold=True)
    for source, snapshot in (report.get("mapping") or {}).get("segments", {}).items():
        for column in snapshot.get("columns") or []:
            mapping_sheet.append(
                [
                    source,
                    column.get("source"),
                    column.get("label") or column.get("target") or "",
                    column.get("confidence"),
                    column.get("source_type"),
                ]
            )

    data_sheet = workbook.create_sheet("预览数据")
    if report.get("rows"):
        headers = sorted(
            {
                key
                for row in report["rows"]
                for key in (row.get("normalized") or {}).keys()
            }
        )
        data_sheet.append(["行号", "来源位置", "状态"] + headers)
        for row in report["rows"]:
            values = row.get("normalized") or {}
            data_sheet.append(
                [row["row_no"], row["source_location"], row["status"]]
                + [values.get(header, "") for header in headers]
            )
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
