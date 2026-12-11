"""识别结果的名称匹配：把单据上的写法映射到系统主数据。

模型只负责看图转字段，商品、客户、供应商的匹配全部在这里完成：
1. 精确命中 SKU / 名称时直接自动匹配；
2. 名称只差一个字或带规格后缀时只给候选，交给人确认，避免错误落库；
3. 用户确认过一次的写法记入名称别名（NameAlias），下次同写法直接命中；
4. 商品只在对应物料类型内匹配，销售单不会把原料当成成品卖出去。

评分口径统一在这里维护，接口层、AI 工具与测试共用同一套结果。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Customer, NameAlias, Product, Supplier

# 商品必须达到这个分数才自动落库；低于阈值只作为候选
AUTO_MATCH_SCORE = 85
# 往来单位名称更长、噪音更多，短名能完整出现在全称里即可自动匹配
PARTNER_MATCH_SCORE = 75
# 低于这个分数连候选都不展示，避免满屏「相似商品」
CANDIDATE_MIN_SCORE = 55

_FULLWIDTH = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
)
_COMPANY_SUFFIXES = (
    "有限责任公司",
    "股份有限公司",
    "有限公司",
    "集团",
    "总公司",
    "公司",
)
_KEY_CLEAN = re.compile(r"[^0-9a-z\u4e00-\u9fff]")


@dataclass(frozen=True)
class ProductRow:
    """参与匹配的商品字段：只取名称/编码/规格，避免把整表 ORM 对象带进候选层。"""

    id: int
    sku: str
    name: str
    spec: str
    unit: str
    category: str


def _normalize(text: str) -> str:
    return _KEY_CLEAN.sub("", str(text or "").translate(_FULLWIDTH).lower())


def product_key(name: str) -> str:
    """商品识别名归一化：去空格、标点、大小写与全角差异。"""
    return _normalize(name)


def partner_key(name: str) -> str:
    """往来单位归一化：再去掉「有限公司」等后缀，短名与全称才能对上。"""
    key = _normalize(name)
    for suffix in _COMPANY_SUFFIXES:
        if key.endswith(suffix) and len(key) > len(suffix):
            key = key[: -len(suffix)]
            break
    return key


def load_catalog(db: Session, product_type: str | None = None) -> list[ProductRow]:
    """加载参与识别的商品目录；product_type 用于按物料类型隔离。"""
    stmt = select(Product).where(Product.is_active == True)  # noqa: E712
    if product_type:
        stmt = stmt.where(Product.product_type == product_type)
    return [
        ProductRow(
            id=p.id,
            sku=p.sku or "",
            name=p.name or "",
            spec=p.spec or "",
            unit=p.unit or "",
            category=p.category or "",
        )
        for p in db.scalars(stmt.order_by(Product.id)).all()
    ]


def load_partners(db: Session, kind: str) -> list[dict]:
    """加载供应商或客户，返回统一的候选字典结构。"""
    model = Supplier if kind == "supplier" else Customer
    return [
        {"id": row.id, "name": row.name or "", "kind": kind}
        for row in db.scalars(select(model).order_by(model.id)).all()
    ]


def alias_index(db: Session, entity_type: str) -> dict[str, int]:
    """别名索引：识别名 key → 实体 id。"""
    rows = db.scalars(select(NameAlias).where(NameAlias.entity_type == entity_type)).all()
    return {row.alias_key: int(row.entity_id) for row in rows}


def _name_score(query: str, target: str) -> float:
    if not query or not target:
        return 0.0
    if query == target:
        return 100.0
    short, long = sorted((len(query), len(target)))
    if query in target or target in query:
        # 包含关系：短名占全名比例越高越可信（「冲击」→「冲击钻」优于「法兰盘」→ 长全称）
        return 60.0 + 24.0 * short / long
    return 90.0 * SequenceMatcher(None, query, target).ratio()


def suggest_products(
    catalog: list[ProductRow],
    name: str,
    sku: str = "",
    spec: str = "",
    unit: str = "",
    aliases: dict[str, int] | None = None,
) -> list[dict]:
    """按 SKU / 别名 / 名称 / 规格给商品候选，已按分数倒序。"""
    aliases = aliases or {}
    sku_key = _normalize(sku)
    name_key = product_key(name)
    spec_key = _normalize(spec)
    unit_key = _normalize(unit)
    alias_hit = aliases.get(name_key) if name_key else None

    rows: list[dict] = []
    for product in catalog:
        score = 0.0
        if sku_key and _normalize(product.sku) == sku_key:
            score = 100.0
        elif alias_hit and alias_hit == product.id:
            score = 95.0
        else:
            score = _name_score(name_key, product_key(product.name))
            if score > 0 and spec_key and product.spec:
                product_spec = _normalize(product.spec)
                if spec_key in product_spec or product_spec in spec_key:
                    score = min(score + 8.0, 84.0)
                else:
                    score -= 5.0
            if score > 0 and unit_key and _normalize(product.unit) == unit_key:
                score = min(score + 2.0, 84.0)
        score = round(score, 1)
        if score < CANDIDATE_MIN_SCORE:
            continue
        rows.append(
            {
                "product_id": product.id,
                "name": product.name,
                "sku": product.sku,
                "spec": product.spec,
                "unit": product.unit,
                "category": product.category,
                "kind": "product",
                "score": score,
            }
        )
    rows.sort(key=lambda item: (-item["score"], item["product_id"]))
    return rows[:5]


def suggest_partners(
    rows: list[dict], name: str, kind: str, aliases: dict[str, int] | None = None
) -> list[dict]:
    """按别名 / 名称给供应商或客户候选。"""
    aliases = aliases or {}
    name_key = partner_key(name)
    alias_hit = aliases.get(name_key) if name_key else None

    candidates: list[dict] = []
    for row in rows:
        score = 0.0
        if alias_hit and alias_hit == row["id"]:
            score = 95.0
        else:
            score = _name_score(name_key, partner_key(row["name"]))
        score = round(score, 1)
        if score < CANDIDATE_MIN_SCORE:
            continue
        candidates.append({**row, "score": score})
    candidates.sort(key=lambda item: (-item["score"], item["id"]))
    return candidates[:5]


def pick_best(rows: list[dict]) -> dict | None:
    """达到自动匹配阈值才算命中；否则返回 None，交给人选择。"""
    if not rows:
        return None
    top = rows[0]
    threshold = AUTO_MATCH_SCORE if top.get("kind") == "product" else PARTNER_MATCH_SCORE
    return top if top["score"] >= threshold else None


def learn_alias(
    db: Session,
    entity_type: str,
    entity_id: int,
    alias: str,
    canonical: str = "",
    source: str = "ocr",
) -> bool:
    """记录「识别名 → 主数据」；重复学习只累加命中次数。

    与正式名称等价的写法没有记录价值；已指向其他实体的别名不覆盖，避免串号。
    """
    make_key = product_key if entity_type == "product" else partner_key
    key = make_key(alias)
    if not key or not entity_id:
        return False
    if canonical and key == make_key(canonical):
        return False
    existing = db.scalar(
        select(NameAlias).where(
            NameAlias.entity_type == entity_type, NameAlias.alias_key == key
        )
    )
    if existing is not None:
        if int(existing.entity_id) != int(entity_id):
            return False
        existing.hits = int(existing.hits or 0) + 1
        return True
    db.add(
        NameAlias(
            entity_type=entity_type,
            entity_id=int(entity_id),
            alias=str(alias or "")[:200],
            alias_key=key,
            source=source,
            hits=1,
        )
    )
    # 同一张单据里多行同写法时，后续查询必须能看到刚加入的别名
    db.flush()
    return True


def product_name_map(db: Session, product_ids: list[int]) -> dict[int, str]:
    """批量取商品名称，供别名学习时判断是否与正式名称等价。"""
    ids = {int(pid) for pid in product_ids if pid}
    if not ids:
        return {}
    rows = db.scalars(select(Product).where(Product.id.in_(ids))).all()
    return {row.id: row.name or "" for row in rows}


def learn_item_aliases(
    db: Session, entries: list[tuple[int, str]], names: dict[int, str], source: str = "ocr"
) -> int:
    """批量学习商品别名，返回实际记录/累加的行数。"""
    learned = 0
    for product_id, raw_name in entries:
        if not product_id or not raw_name:
            continue
        if learn_alias(
            db,
            "product",
            product_id,
            raw_name,
            canonical=names.get(product_id, ""),
            source=source,
        ):
            learned += 1
    return learned
