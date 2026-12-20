"""旧库向后兼容：ensure_schema 新表自动创建且不破坏已有数据。"""
from __future__ import annotations

from sqlalchemy import create_engine, inspect, text

from app.bom_custom_models import BomCustomField, BomCustomValue, BomGridView  # noqa: F401 - 注册元数据
from app.database import ensure_schema


def test_ensure_schema_adds_bom_custom_tables_without_losing_old_data(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE legacy_marker (id INTEGER PRIMARY KEY, note VARCHAR(50))"))
        conn.execute(text("INSERT INTO legacy_marker (id, note) VALUES (1, 'keep-me')"))

    ensure_schema(engine)
    tables = set(inspect(engine).get_table_names())
    assert {"bom_custom_fields", "bom_custom_values", "bom_grid_views"}.issubset(tables)
    field_cols = {col["name"] for col in inspect(engine).get_columns("bom_custom_fields")}
    assert {"code", "label", "field_type", "options", "required", "editable", "visible_to_staff", "visible_roles", "status"}.issubset(field_cols)
    value_cols = {col["name"] for col in inspect(engine).get_columns("bom_custom_values")}
    assert {"field_id", "field_code", "bom_id", "bom_item_id", "value_json"}.issubset(value_cols)
    view_cols = {col["name"] for col in inspect(engine).get_columns("bom_grid_views")}
    assert {"name", "scope", "owner_key", "role_key", "state_json", "is_default"}.issubset(view_cols)

    with engine.begin() as conn:
        note = conn.execute(text("SELECT note FROM legacy_marker WHERE id = 1")).scalar_one()
    assert note == "keep-me"
    # 重复执行幂等
    ensure_schema(engine)
