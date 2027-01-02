"""识别相关测试夹具。

每个测试使用独立的临时 SQLite 库与临时上传目录，避免污染开发库（erp.db）
和 backend/uploads；测试结束后依赖覆盖与配置补丁自动还原。
"""
from __future__ import annotations

import gc
import json
import os
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
# 设置 TEST_DATABASE_URL=postgresql://... 时，所有使用 api 夹具的业务测试在真实 PostgreSQL 上运行；
# 未设置时保持 SQLite，供本地开发/离线测试使用。
TEST_DATABASE_URL = (os.getenv("TEST_DATABASE_URL", "") or "").strip()
TEST_ON_POSTGRES = TEST_DATABASE_URL.startswith("postgresql")
# 记录 PostgreSQL 测试中被写入过的表，下个用例只清空这些表（201 张表全量 TRUNCATE 约 0.9s/次）
_PG_TOUCHED_TABLES: set[str] = set()
_PG_TOUCH_RE = re.compile(
    r'^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+"?([A-Za-z_][A-Za-z0-9_]*)"?', re.IGNORECASE
)


def _track_pg_touched_tables(conn, cursor, statement, parameters, context, executemany):
    match = _PG_TOUCH_RE.match(statement or "")
    if match:
        _PG_TOUCHED_TABLES.add(match.group(1))


def _normalize_pg_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


def _pg_url_for_database(url: str, database: str) -> str:
    parsed = make_url(_normalize_pg_url(url))
    return parsed.set(database=database).render_as_string(hide_password=False)


def _pg_admin_url(url: str) -> str:
    return _pg_url_for_database(url, "postgres")


@pytest.fixture(scope="session")
def pg_test_database():
    """在 PostgreSQL 上用 Alembic 初始化一次独立测试库；每个用例前清空业务表实现隔离。"""
    if not TEST_ON_POSTGRES:
        yield None
        return
    from alembic import command
    from alembic.config import Config

    db_name = f"ai_erp_pytest_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(_pg_admin_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    admin_engine.dispose()

    url = _pg_url_for_database(TEST_DATABASE_URL, db_name)
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    previous = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = url
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = previous
    yield url
    admin_engine = create_engine(_pg_admin_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
    admin_engine.dispose()

# 现有后端回归依赖演示数据基线；仅在测试进程显式开启，产品默认仍是空白初始化。
os.environ.setdefault("AI_ERP_SEED_DEMO", "1")

from app import audit
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import Customer, Product, StockBalance, StorageLocation, Supplier, User, Warehouse
from app.security import create_access_token
from app.services import vision


@pytest.fixture(autouse=True)
def _reset_login_throttle_between_tests():
    """登录失败限流计数是进程内状态，每个用例开始前清空，避免用例之间互相影响。"""
    from app.routers import auth as auth_router

    auth_router.reset_login_throttle()
    yield


@pytest.fixture()
def api(tmp_path, monkeypatch, pg_test_database):
    """返回已登录客户端、测试数据 id 与临时上传目录。

    默认使用独立临时 SQLite；配置 TEST_DATABASE_URL 后在 PostgreSQL 上运行：
    会话级测试库已由 Alembic 初始化，每个用例前清空全部业务表保证隔离。
    """
    if TEST_ON_POSTGRES:
        engine = create_engine(
            pg_test_database,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
        )
        testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        event.listen(engine, "before_cursor_execute", _track_pg_touched_tables)
        # 部分用例未显式关闭 Session，循环引用要等 GC 才释放连接；PostgreSQL 下残留的
        # idle in transaction 会阻塞下个用例的 TRUNCATE，这里先强制回收。
        gc.collect()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '15s'"))
            if _PG_TOUCHED_TABLES:
                table_names = ", ".join(f'"{name}"' for name in sorted(_PG_TOUCHED_TABLES))
                conn.execute(text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE"))
                _PG_TOUCHED_TABLES.clear()
    else:
        engine = create_engine(
            f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )

        @event.listens_for(engine, "connect")
        def _sqlite_test_pragmas(dbapi_connection, _connection_record):
            # 与生产 SQLite 保持一致：WAL + 30s 写锁等待，避免并发用例在慢速 CI 上误报 database is locked
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

        testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        Base.metadata.create_all(bind=engine)
        # 与生产 SQLite 升级路径保持一致：补单列/复合索引（含质量提升 10.0 复合索引）
        import app.database as database_module

        with engine.begin() as conn:
            database_module._ensure_ledger_indexes(conn)

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    # 审计日志默认写开发库，测试中同样指向临时库
    monkeypatch.setattr(audit, "SessionLocal", testing_session)
    # 后台任务/自主任务通过 app.database.SessionLocal 延迟获取会话，同样指向测试库
    import app.database as database_module

    monkeypatch.setattr(database_module, "SessionLocal", testing_session)
    try:
        import app.scheduler as scheduler_module

        monkeypatch.setattr(scheduler_module, "SessionLocal", testing_session)
    except Exception:  # pragma: no cover - 调度器未导入时忽略
        pass
    try:
        import app.main as main_module

        monkeypatch.setattr(main_module, "SessionLocal", testing_session)
    except Exception:  # pragma: no cover
        pass
    upload_dir = tmp_path / "uploads"
    monkeypatch.setattr(settings, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(settings, "VISION_API_KEY", "test-vision-key", raising=False)

    db = testing_session()
    admin = User(username="admin", hashed_password="x", full_name="管理员", role="admin", is_active=True)
    sales = User(username="sales", hashed_password="x", full_name="销售员", role="sales", is_active=True)
    supplier = Supplier(name="上海精工机械有限公司", contact="王经理", phone="13800000000")
    customer = Customer(name="杭州远航机电有限公司", contact="周经理", phone="13900000000", level="A")
    product = Product(
        sku="SKU-1001", name="冲击钻", category="电动工具", unit="台",
        cost_price=100.0, sale_price=150.0, stock_qty=5, safety_stock=2,
    )
    # 入库/采购只认原料：识别匹配按物料类型过滤，另建一个原料商品供入库用例使用
    material = Product(
        sku="RM-2001", name="不锈钢法兰", category="五金", product_type="raw_material",
        unit="个", cost_price=38.5, sale_price=52.0, stock_qty=0, safety_stock=0,
    )
    warehouse = Warehouse(code="MAIN", name="主仓", is_default=True, is_active=True)
    db.add_all([admin, sales, supplier, customer, product, material, warehouse])
    db.flush()
    location = StorageLocation(warehouse_id=warehouse.id, code="A-01", name="A 区", is_active=True)
    db.add(location)
    db.flush()
    db.add(
        StockBalance(
            product_id=product.id, warehouse_id=warehouse.id,
            location_id=location.id, quantity=5,
        )
    )
    db.commit()

    ctx = SimpleNamespace(
        client=TestClient(app, raise_server_exceptions=True),
        session=testing_session,
        upload_dir=upload_dir,
        admin_token=create_access_token(admin.id, admin.username),
        sales_token=create_access_token(sales.id, sales.username),
        supplier_id=supplier.id,
        customer_id=customer.id,
        product_id=product.id,
        material_id=material.id,
        warehouse_id=warehouse.id,
        location_id=location.id,
    )
    ctx.client.headers.update({"Authorization": f"Bearer {ctx.admin_token}"})
    db.close()

    yield ctx

    app.dependency_overrides.pop(get_db, None)
    gc.collect()
    engine.dispose()


class VisionStub:
    """视觉模型替身：记录每次请求，按顺序返回预设回复（用完后重复最后一条）。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.replies: list[tuple[int, dict | None, str]] = []

    def queue(self, content: str) -> None:
        """排入一条正常的模型回复。"""
        self.replies.append((200, {"choices": [{"message": {"content": content}}]}, ""))

    def queue_error(self, status_code: int, text: str) -> None:
        """排入一次失败响应（用于鉴权/限流等分支）。"""
        self.replies.append((status_code, None, text))

    def next_reply(self) -> tuple[int, dict | None, str]:
        if not self.replies:
            return (200, {"choices": [{"message": {"content": "{}"}}]}, "")
        if len(self.replies) == 1:
            return self.replies[0]
        return self.replies.pop(0)


@pytest.fixture()
def vision_stub(monkeypatch):
    """把 vision.httpx 换成本地替身，测试不访问真实模型。"""
    stub = VisionStub()

    class FakeResponse:
        def __init__(self, status_code: int, payload: dict | None, text: str):
            self.status_code = status_code
            self._payload = payload
            self.text = text

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                request = httpx.Request("POST", "https://example.test/chat/completions")
                raise httpx.HTTPStatusError(
                    "error",
                    request=request,
                    response=httpx.Response(self.status_code, request=request, text=self.text),
                )

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, url, headers=None, json=None):
            stub.calls.append({"url": url, "headers": headers, "json": json})
            status_code, payload, text = stub.next_reply()
            return FakeResponse(status_code, payload, text)

    monkeypatch.setattr(
        vision,
        "httpx",
        SimpleNamespace(
            Client=FakeClient,
            HTTPStatusError=httpx.HTTPStatusError,
            HTTPError=httpx.HTTPError,
        ),
    )
    return stub


def reply(items: list[dict], **header) -> str:
    """拼一条模型回复，减少用例里的 JSON 噪音。"""
    return json.dumps({**header, "items": items}, ensure_ascii=False)
