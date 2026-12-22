"""3.0 专业数据展示接口：六个专业页面的真实数据源。

全部只读、服务端分页/排序/筛选；导出沿用与列表相同的筛选条件与字段权限，
不额外造一份数据。权限按模块最小化：库存明细要 inventory:view，采购结算要
inbound:view，BOM 主从要 bom:view，基础资料要 product:view，流程总览要
dashboard:view。
"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..permissions import user_permissions
from ..services import pro_data

router = APIRouter(prefix="/api/pro-data", tags=["专业数据展示"])

HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="2F5597")


def _xlsx_response(workbook: Workbook, filename: str) -> Response:
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(
        content=buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


def _sheet(title: str, headers: list, rows: list, widths: Optional[list] = None) -> Workbook:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.freeze_panes = "A2"
    for row in rows:
        sheet.append(row)
    for index, header in enumerate(headers, start=1):
        width = widths[index - 1] if widths and index <= len(widths) else 16
        sheet.column_dimensions[get_column_letter(index)].width = width
    return workbook


def _text(value) -> str:
    if value is None:
        return "—"
    return str(value)


# ---------------- 页面 2：专业库存明细 ----------------
@router.get("/inventory-lines", summary="库存行级明细（服务端分页/排序/筛选/合计）")
def inventory_lines(
    keyword: str = Query(""),
    warehouse_id: Optional[int] = Query(None),
    category: str = Query(""),
    batch_no: str = Query(""),
    location_id: Optional[int] = Query(None),
    stock_status: str = Query("", description="in_stock/frozen/zero/all"),
    sort_by: str = Query(""),
    order: str = Query("asc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:view")),
):
    return pro_data.inventory_lines(
        db,
        keyword=keyword,
        warehouse_id=warehouse_id,
        category=category,
        batch_no=batch_no,
        location_id=location_id,
        stock_status=stock_status,
        sort_by=sort_by,
        order=order,
        page=page,
        page_size=page_size,
        role=user.role,
        permissions=user_permissions(user),
    )


@router.get("/inventory-lines/export", summary="按当前筛选条件导出库存明细")
def inventory_lines_export(
    keyword: str = Query(""),
    warehouse_id: Optional[int] = Query(None),
    category: str = Query(""),
    batch_no: str = Query(""),
    location_id: Optional[int] = Query(None),
    stock_status: str = Query(""),
    sort_by: str = Query(""),
    order: str = Query("asc"),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:view")),
):
    rows = pro_data.inventory_export_rows(
        db,
        keyword=keyword,
        warehouse_id=warehouse_id,
        category=category,
        batch_no=batch_no,
        location_id=location_id,
        stock_status=stock_status,
        sort_by=sort_by,
        order=order,
        role=user.role,
        permissions=user_permissions(user),
    )
    headers = [
        "仓库编码", "仓库名称", "库位", "物料组别", "物料代码", "物料名称", "规格型号",
        "基本单位", "客户料号", "批次号", "实际库存", "已预留", "冻结数量", "可用数量",
        "待入库", "在途", "库存单价", "库存金额", "最近入库", "最近出库",
    ]
    values = [
        [
            row["warehouse_code"], row["warehouse_name"], row["location_code"], row["category"],
            row["product_sku"], row["product_name"], row["spec"], row["unit"],
            row["customer_item_no"] or "未维护", row["batch_no"], row["actual_qty"],
            row["reserved_qty"], row["frozen_qty"], row["available_qty"],
            row["pending_in_qty"], row["in_transit_qty"],
            row["unit_cost"] if row["unit_cost"] is not None else "无权限",
            row["amount"] if row["amount"] is not None else "无权限",
            row["last_in_at"], row["last_out_at"],
        ]
        for row in rows
    ]
    workbook = _sheet("库存明细", headers, values)
    filename = f"库存明细_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return _xlsx_response(workbook, filename)


# ---------------- 页面 5：采购入库及结算明细 ----------------
@router.get("/purchase-settlement", summary="采购入库及结算明细（入库行 + 订单级应付/付款）")
def purchase_settlement(
    keyword: str = Query(""),
    supplier_id: Optional[int] = Query(None),
    inbound_status: str = Query(""),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    settlement_status: str = Query(""),
    sort_by: str = Query(""),
    order: str = Query("desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inbound:view")),
):
    return pro_data.purchase_settlement(
        db,
        keyword=keyword,
        supplier_id=supplier_id,
        inbound_status=inbound_status,
        start_date=start_date,
        end_date=end_date,
        settlement_status=settlement_status,
        sort_by=sort_by,
        order=order,
        page=page,
        page_size=page_size,
        role=user.role,
        permissions=user_permissions(user),
    )


@router.get("/purchase-settlement/export", summary="按当前筛选条件导出采购结算明细")
def purchase_settlement_export(
    keyword: str = Query(""),
    supplier_id: Optional[int] = Query(None),
    inbound_status: str = Query(""),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    settlement_status: str = Query(""),
    sort_by: str = Query(""),
    order: str = Query("desc"),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inbound:view")),
):
    rows = pro_data.purchase_settlement_export_rows(
        db,
        role=user.role,
        permissions=user_permissions(user),
        keyword=keyword,
        supplier_id=supplier_id,
        inbound_status=inbound_status,
        start_date=start_date,
        end_date=end_date,
        settlement_status=settlement_status,
        sort_by=sort_by,
        order=order,
    )
    headers = [
        "供应商", "采购订单编号", "收货单编号", "物料编码", "物料名称", "采购数量",
        "已入库数量", "本次入库数量", "剩余未交数量", "采购单位", "基本单位", "单价",
        "税率(%)", "单据金额", "已开票金额", "应付金额", "已付款金额", "未付款金额",
        "应付日期", "入库日期", "采购状态", "结算状态",
    ]
    values = [
        [
            row["supplier_name"], row["purchase_order_no"], row["inbound_no"],
            row["product_sku"], row["product_name"], _text(row["purchase_qty"]),
            row["received_qty"], row["this_qty"], _text(row["remaining_qty"]),
            row["purchase_unit"], row["base_unit"], row["unit_price"], row["tax_rate"],
            row["doc_amount"], _text(row["invoiced_amount"]), _text(row["payable_amount"]),
            _text(row["paid_amount"]), _text(row["unpaid_amount"]), row["payable_date"],
            row["receipt_date"], row["purchase_status_label"], row["settlement_status"],
        ]
        for row in rows
    ]
    workbook = _sheet("采购入库结算", headers, values)
    filename = f"采购入库结算_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return _xlsx_response(workbook, filename)


# ---------------- 页面 1：业务流程总览 ----------------
@router.get("/workflow-overview", summary="八个业务节点的状态计数与最近记录")
def workflow_overview(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("dashboard:view")),
):
    return pro_data.workflow_overview(db)


# ---------------- 页面 3/4：BOM 主从与工作台 ----------------
@router.get("/bom-master", summary="BOM 主表列表")
def bom_master(
    keyword: str = Query(""),
    bom_type: str = Query(""),
    audit_status: str = Query(""),
    status: str = Query(""),
    sort_by: str = Query(""),
    order: str = Query("desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return pro_data.bom_master_list(
        db,
        keyword=keyword,
        bom_type=bom_type,
        audit_status=audit_status,
        status=status,
        sort_by=sort_by,
        order=order,
        page=page,
        page_size=page_size,
        role=user.role,
        permissions=user_permissions(user),
    )


@router.get("/bom-master/compare", summary="BOM 版本对比（子件差异与成本差异）")
def bom_master_compare(
    left_id: int = Query(..., ge=1),
    right_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    try:
        return pro_data.bom_master_compare(
            db, left_id, right_id, user.role, permissions=user_permissions(user)
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/bom-master/{bom_id}", summary="BOM 主从详情（子件/成本/工艺/引用影响）")
def bom_master_detail(
    bom_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    try:
        return pro_data.bom_master_detail(
            db, bom_id, user.role, permissions=user_permissions(user)
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


# ---------------- 页面 6：企业基础资料中心 ----------------
@router.get("/master-data/tree", summary="基础资料分类树")
def master_data_tree(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("product:view")),
):
    return pro_data.master_data_tree(db)


@router.get("/master-data/items", summary="基础资料主数据列表（按分类分页）")
def master_data_items(
    kind: str = Query(..., description="product/customer/supplier/warehouse/location/unit"),
    keyword: str = Query(""),
    category: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("product:view")),
):
    try:
        return pro_data.master_data_items(
            db,
            kind=kind,
            keyword=keyword,
            category=category,
            page=page,
            page_size=page_size,
            role=user.role,
            permissions=user_permissions(user),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/master-data/product/{product_id}", summary="商品 360 视图")
def product_360(
    product_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("product:view")),
):
    try:
        return pro_data.product_360(
            db, product_id, user.role, permissions=user_permissions(user)
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
