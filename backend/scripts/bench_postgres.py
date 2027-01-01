"""PostgreSQL 正式数据库并发与性能实测脚本。

在独立 PostgreSQL 基准库上启动真实后端（uvicorn）进程，按 5/10/20/30/50 并发
执行真实 ERP 业务请求，采集 P50/P95/P99、吞吐量、错误率、数据库连接数、
锁等待、死锁次数、CPU 与内存，并在结束后校验库存、财务与订单数据一致性。

用法（在 backend 目录下）：
    python scripts/bench_postgres.py \
        --pg-url postgresql://postgres@127.0.0.1:55432/postgres \
        --levels 5,10,20,30,50 \
        --report-dir ../docs/reports
"""
from __future__ import annotations

import argparse
import io
import json
import multiprocessing
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

import httpx  # noqa: E402
import psutil  # noqa: E402
import psycopg2  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from sqlalchemy import create_engine, func, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import (  # noqa: E402
    Customer,
    Product,
    StockBalance,
    StorageLocation,
    Supplier,
    User,
    Warehouse,
)
from app.security import hash_password  # noqa: E402
from app.services import gl  # noqa: E402

BENCH_DB = "ai_erp_bench"
PASSWORD = "Bench@12345"
CUSTOMER_COLUMNS = [
    "客户名称", "联系人", "电话", "邮箱", "地址", "等级", "信用额度", "备注", "期初应收", "期初应收日期",
]


def _pg_url(base: str, database: str, driver: str = "") -> str:
    url = base
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
    parsed = make_url(url)
    parsed = parsed.set(database=database)
    rendered = parsed.render_as_string(hide_password=False)
    if driver:
        rendered = rendered.replace("postgresql+psycopg2://", f"postgresql+{driver}://", 1)
    return rendered


def _psycopg2_dsn(base: str, database: str) -> str:
    parsed = make_url(_pg_url(base, database))
    auth = parsed.username or ""
    if parsed.password:
        auth += f":{parsed.password}"
    if auth:
        auth += "@"
    return f"postgresql://{auth}{parsed.host or '127.0.0.1'}:{parsed.port or 5432}/{parsed.database}"


def prepare_database(base_url: str) -> str:
    admin = create_engine(_pg_url(base_url, "postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{BENCH_DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{BENCH_DB}"'))
    admin.dispose()
    bench_url = _pg_url(base_url, BENCH_DB)
    env = dict(os.environ)
    env["ALEMBIC_DATABASE_URL"] = bench_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BASE_DIR), env=env, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Alembic 初始化基准库失败：{result.stderr[-2000:]}")
    return bench_url


def seed_database(bench_url: str) -> dict:
    engine = create_engine(bench_url)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        admin = User(username="admin", hashed_password=hash_password(PASSWORD), full_name="管理员", role="admin", is_active=True)
        approver = User(username="approver", hashed_password=hash_password(PASSWORD), full_name="审批人", role="admin", is_active=True)
        sales = User(username="sales", hashed_password=hash_password(PASSWORD), full_name="销售员", role="sales", is_active=True)
        warehouse = Warehouse(code="MAIN", name="主仓", is_default=True, is_active=True)
        db.add_all([admin, approver, sales, warehouse])
        db.flush()
        location = StorageLocation(warehouse_id=warehouse.id, code="A-01", name="A 区", is_active=True)
        db.add(location)
        db.flush()
        customers = [
            Customer(name=f"压测客户{i:02d}", contact="联系人", phone="13800000000", level="A", credit_limit=10_000_000)
            for i in range(1, 13)
        ]
        suppliers = [
            Supplier(name=f"压测供应商{i:02d}", contact="联系人", phone="13900000000")
            for i in range(1, 13)
        ]
        db.add_all(customers + suppliers)
        db.flush()
        products = []
        initial_stock = {}
        for i in range(1, 6):
            sku = f"BENCH-SKU-{i}"
            p = Product(
                sku=sku, name=f"压测商品{i}", category="压测", unit="件",
                cost_price=100.0, sale_price=150.0, stock_qty=100000, safety_stock=0,
            )
            db.add(p)
            db.flush()
            db.add(StockBalance(product_id=p.id, warehouse_id=warehouse.id, location_id=location.id, quantity=100000))
            products.append(p.id)
            initial_stock[sku] = 100000
        materials = []
        for i in range(1, 3):
            m = Product(
                sku=f"BENCH-RM-{i}", name=f"压测原料{i}", category="压测", product_type="raw_material",
                unit="件", cost_price=50.0, sale_price=80.0, stock_qty=0, safety_stock=0,
            )
            db.add(m)
            db.flush()
            materials.append(m.id)
        gl.seed_accounts(db)
        db.commit()
        return {
            "warehouse_id": warehouse.id,
            "location_id": location.id,
            "customer_ids": [c.id for c in customers],
            "supplier_ids": [s.id for s in suppliers],
            "product_ids": products,
            "material_ids": materials,
            "initial_stock": initial_stock,
        }
    finally:
        db.close()
        engine.dispose()


def create_stock_product(bench_url: str, sku: str, quantity: int, warehouse_id: int, location_id: int) -> int:
    engine = create_engine(bench_url)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        p = Product(
            sku=sku, name=f"并发库存商品-{sku}", category="压测", unit="件",
            cost_price=100.0, sale_price=150.0, stock_qty=quantity, safety_stock=0,
        )
        db.add(p)
        db.flush()
        db.add(StockBalance(product_id=p.id, warehouse_id=warehouse_id, location_id=location_id, quantity=quantity))
        db.commit()
        return p.id
    finally:
        db.close()
        engine.dispose()


def set_product_stock(bench_url: str, product_id: int, quantity: int) -> None:
    """直接调整基准商品库存（模拟订单占用后库存被其他业务消耗，用于防超卖并发测试）。"""
    engine = create_engine(bench_url)
    with engine.begin() as conn:
        conn.execute(text("UPDATE stock_balances SET quantity = :q WHERE product_id = :pid"), {"q": quantity, "pid": product_id})
        conn.execute(text("UPDATE products SET stock_qty = :q WHERE id = :pid"), {"q": quantity, "pid": product_id})
    engine.dispose()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_server(bench_url: str, port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env.update(
        {
            "APP_ENV": "development",
            "DATABASE_URL": bench_url,
            "SECRET_KEY": "bench-secret-key-for-postgresql-benchmark",
            "SCHEDULER_ENABLED": "0",
            "AI_ERP_SEED_DEMO": "0",
            "UPLOAD_DIR": str(BASE_DIR / ".bench_uploads"),
        }
    )
    # 注意：stderr 不能使用 PIPE 且不消费，否则日志写满管道缓冲区后 uvicorn 会阻塞挂起
    log_path = Path(tempfile.gettempdir()) / f"ai_erp_bench_uvicorn_{port}.log"
    log_handle = open(log_path, "wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(BASE_DIR), env=env, stdout=subprocess.DEVNULL, stderr=log_handle,
    )
    proc._bench_log_path = log_path  # type: ignore[attr-defined]
    proc._bench_log_handle = log_handle  # type: ignore[attr-defined]
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            log_handle.flush()
            err = log_path.read_text(encoding="utf-8", errors="ignore") if log_path.exists() else ""
            raise RuntimeError(f"后端启动失败：{err[-2000:]}")
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2)
            if r.status_code == 200:
                return proc
        except Exception:
            time.sleep(0.5)
    proc.kill()
    raise RuntimeError("后端启动超时")


def _sampler_loop(base_url: str, server_pid: int, cmd_q, res_q) -> None:
    """独立进程采样：避免 psutil 遍历进程与基准客户端线程争抢 GIL 影响压测延迟。"""
    dsn = _psycopg2_dsn(base_url, BENCH_DB)
    server_proc = psutil.Process(server_pid)
    server_proc.cpu_percent(interval=None)
    pg_procs: list[psutil.Process] = []
    refresh = 0
    samples: dict | None = None
    while True:
        try:
            cmd = cmd_q.get_nowait()
        except queue.Empty:
            cmd = None
        if cmd == "start":
            samples = {
                "connections": 0, "lock_waits": 0, "deadlocks": 0,
                "server_mem": 0.0, "pg_mem": 0.0, "server_cpu": 0.0, "pg_cpu": 0.0,
            }
            res_q.put("ok")
            continue
        if cmd == "stop":
            res_q.put(dict(samples or {}))
            samples = None
            continue
        if cmd == "quit":
            break
        if samples is not None:
            try:
                conn = psycopg2.connect(dsn)
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT count(*), count(*) FILTER (WHERE wait_event_type = 'Lock') "
                            "FROM pg_stat_activity WHERE datname = %s",
                            (BENCH_DB,),
                        )
                        conns, lock_waits = cur.fetchone()
                        cur.execute("SELECT deadlocks FROM pg_stat_database WHERE datname = %s", (BENCH_DB,))
                        deadlocks = cur.fetchone()[0]
                finally:
                    conn.close()
                server_mem = server_proc.memory_info().rss / 1024 / 1024
                server_cpu = server_proc.cpu_percent(interval=None)
                if not pg_procs or refresh % 20 == 0:
                    pg_procs = []
                    for p in psutil.process_iter(["name"]):
                        try:
                            if (p.info.get("name") or "").lower().startswith("postgres"):
                                pg_procs.append(p)
                                p.cpu_percent(interval=None)
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            continue
                refresh += 1
                pg_mem = pg_cpu = 0.0
                alive = []
                for p in pg_procs:
                    try:
                        pg_mem += p.memory_info().rss / 1024 / 1024
                        pg_cpu += p.cpu_percent(interval=None)
                        alive.append(p)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                pg_procs = alive
                samples["connections"] = max(samples["connections"], conns)
                samples["lock_waits"] = max(samples["lock_waits"], lock_waits)
                samples["deadlocks"] = deadlocks
                samples["server_mem"] = max(samples["server_mem"], server_mem)
                samples["pg_mem"] = max(samples["pg_mem"], pg_mem)
                samples["server_cpu"] = max(samples["server_cpu"], server_cpu)
                samples["pg_cpu"] = max(samples["pg_cpu"], pg_cpu)
            except Exception:
                pass
        time.sleep(0.25)


class DbSampler:
    """后台采样数据库连接、锁等待、死锁及进程 CPU/内存（独立进程执行）。"""

    def __init__(self, base_url: str, server_pid: int):
        ctx = multiprocessing.get_context("spawn")
        self._cmd_q = ctx.Queue()
        self._res_q = ctx.Queue()
        self._proc = ctx.Process(target=_sampler_loop, args=(base_url, server_pid, self._cmd_q, self._res_q), daemon=True)
        self._proc.start()
        self._cmd_q.put("start")
        self._res_q.get(timeout=30)

    def start(self) -> dict:
        self._cmd_q.put("start")
        self._res_q.get(timeout=10)
        return {}

    def stop(self) -> dict:
        self._cmd_q.put("stop")
        return self._res_q.get(timeout=10)

    def close(self) -> None:
        try:
            self._cmd_q.put("quit")
            self._proc.join(timeout=3)
        except Exception:
            pass
        if self._proc.is_alive():
            self._proc.terminate()


class BenchClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url
        self.token = token
        self._local = threading.local()

    def client(self) -> httpx.Client:
        c = getattr(self._local, "client", None)
        if c is None:
            c = httpx.Client(
                base_url=self.base_url,
                timeout=90,
                headers={"Authorization": f"Bearer {self.token}"},
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
            self._local.client = c
        return c

    def request(self, method: str, url: str, **kwargs) -> tuple[int, float, dict | str | None]:
        start = time.perf_counter()
        try:
            r = self.client().request(method, url, **kwargs)
            elapsed = (time.perf_counter() - start) * 1000
            try:
                body = r.json()
            except Exception:
                body = r.text
            return r.status_code, elapsed, body
        except Exception as exc:  # noqa: BLE001
            elapsed = (time.perf_counter() - start) * 1000
            return 599, elapsed, str(exc)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(int(round((pct / 100) * (len(ordered) - 1))), len(ordered) - 1)
    return round(ordered[index], 2)


def run_tasks(tasks: list, concurrency: int, sampler: DbSampler) -> dict:
    samples = sampler.start()
    started = time.perf_counter()
    results: list[tuple[int, float]] = []

    def execute(task):
        return task()

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(execute, task) for task in tasks]
        for fut in futures:
            status, elapsed, _body = fut.result()
            results.append((status, elapsed))
    duration = time.perf_counter() - started
    samples = sampler.stop()
    latencies = [elapsed for _status, elapsed in results]
    errors = sum(1 for status, _ in results if status >= 500 or status == 599)
    rejected = sum(1 for status, _ in results if 400 <= status < 500)
    return {
        "requests": len(results),
        "duration_s": round(duration, 3),
        "throughput_rps": round(len(results) / duration, 2) if duration > 0 else 0.0,
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "p99_ms": percentile(latencies, 99),
        "max_ms": round(max(latencies), 2) if latencies else 0.0,
        "errors": errors,
        "rejected_4xx": rejected,
        "error_rate": round((errors / len(results)) * 100, 2) if results else 0.0,
        "connections_max": samples.get("connections", 0),
        "lock_waits_max": samples.get("lock_waits", 0),
        "deadlocks_total": samples.get("deadlocks", 0),
        "server_cpu_max": round(samples.get("server_cpu", 0.0), 1),
        "server_mem_max_mb": round(samples.get("server_mem", 0.0), 1),
        "pg_cpu_max": round(samples.get("pg_cpu", 0.0), 1),
        "pg_mem_max_mb": round(samples.get("pg_mem", 0.0), 1),
    }


def build_customer_xlsx(name: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "客户导入"
    ws.append(CUSTOMER_COLUMNS)
    ws.append([name, "联系人", "13800000000", "", "", "B", 10000, "", 0, ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def prepare_outbounds(client: BenchClient, product_id: int, count: int, customer_id: int) -> list[int]:
    """为同一商品顺序预建 count 张待发货出库单（每张数量 1），返回出库单 id 列表。"""
    ids = []
    for i in range(count):
        status, _t, body = client.request(
            "POST", "/api/sales-orders",
            json={"customer_id": customer_id, "items": [{"product_id": product_id, "quantity": 1, "unit_price": 150.0}], "remark": f"bench-out-{i}"},
        )
        if status != 200:
            raise RuntimeError(f"预建销售订单失败：{status} {body}")
        order_id = body["id"]
        item_id = body["items"][0]["id"]
        status, _t, body = client.request("POST", f"/api/sales-orders/{order_id}/status", json={"action": "confirm"})
        if status != 200:
            raise RuntimeError(f"确认销售订单失败：{status} {body}")
        status, _t, body = client.request(
            "POST", "/api/outbounds",
            json={"sales_order_id": order_id, "items": [{"order_item_id": item_id, "quantity": 1}]},
        )
        if status != 200:
            raise RuntimeError(f"预建出库单失败：{status} {body}")
        ids.append(body["id"])
    return ids


def prepare_pending_orders(client: BenchClient, product_id: int, count: int, customer_id: int) -> list[int]:
    ids = []
    for i in range(count):
        status, _t, body = client.request(
            "POST", "/api/sales-orders",
            json={"customer_id": customer_id, "items": [{"product_id": product_id, "quantity": 1, "unit_price": 150.0}], "remark": f"bench-approve-{i}"},
        )
        if status != 200:
            raise RuntimeError(f"预建审批订单失败：{status} {body}")
        order_id = body["id"]
        status, _t, body = client.request("POST", f"/api/sales-orders/{order_id}/status", json={"action": "submit"})
        if status != 200:
            raise RuntimeError(f"提交审批失败：{status} {body}")
        ids.append(order_id)
    return ids


def run_level(level: int, bench_url: str, base_url: str, client: BenchClient, approver_client: BenchClient,
              seed: dict, sampler: DbSampler) -> list[dict]:
    rows = []
    customer_id = seed["customer_ids"][level % len(seed["customer_ids"])]
    supplier_id = seed["supplier_ids"][level % len(seed["supplier_ids"])]
    product_id = seed["product_ids"][level % len(seed["product_ids"])]

    def record(name: str, result: dict, note: str = ""):
        row = {"scenario": name, "concurrency": level, **result}
        if note:
            row["note"] = note
        rows.append(row)
        print(f"  [L{level}] {name}: req={result['requests']} err={result['errors']} "
              f"4xx={result['rejected_4xx']} p50={result['p50_ms']}ms p95={result['p95_ms']}ms "
              f"p99={result['p99_ms']}ms rps={result['throughput_rps']} "
              f"conn={result['connections_max']} lock={result['lock_waits_max']} deadlock={result['deadlocks_total']}",
              flush=True)

    # 1) 普通查询
    tasks = [
        (lambda: client.request("GET", "/api/products", params={"page": 1, "page_size": 20}))
        for _ in range(level * 4)
    ]
    record("普通查询", run_tasks(tasks, level, sampler))

    # 2) 驾驶舱查询
    tasks = [
        (lambda: client.request("GET", "/api/decision/overview", params={"range": "30d"}))
        for _ in range(level * 2)
    ]
    record("驾驶舱查询", run_tasks(tasks, level, sampler))

    # 3) 销售订单创建
    def make_sales(i: int):
        return lambda: client.request(
            "POST", "/api/sales-orders",
            json={
                "customer_id": customer_id,
                "items": [
                    {"product_id": product_id, "quantity": 1, "unit_price": 150.0},
                    {"product_id": seed["product_ids"][0], "quantity": 2, "unit_price": 88.0},
                ],
                "remark": f"bench-sales-{level}-{i}",
            },
        )

    record("销售订单创建", run_tasks([make_sales(i) for i in range(level * 2)], level, sampler))

    # 4) 采购订单创建
    def make_purchase(i: int):
        return lambda: client.request(
            "POST", "/api/purchase-orders",
            json={
                "supplier_id": supplier_id,
                "items": [
                    {"product_id": seed["material_ids"][0], "quantity": 2, "unit_price": 100.0},
                    {"product_id": seed["material_ids"][1], "quantity": 1, "unit_price": 50.0},
                ],
                "remark": f"bench-purchase-{level}-{i}",
            },
        )

    record("采购订单创建", run_tasks([make_purchase(i) for i in range(level * 2)], level, sampler))

    # 5) 同一库存并发出库（库存充足，全部应成功且扣减恰好等于请求数）
    ship_sku = f"BENCH-SHIP-{level}"
    ship_product = create_stock_product(bench_url, ship_sku, level + 10, seed["warehouse_id"], seed["location_id"])
    outbound_ids = prepare_outbounds(client, ship_product, level, customer_id)
    tasks = [
        (lambda oid=oid: client.request("POST", f"/api/outbounds/{oid}/status", json={"action": "ship"}))
        for oid in outbound_ids
    ]
    result = run_tasks(tasks, level, sampler)
    record("同一库存并发出库（充足）", result)

    # 6) 同一库存并发出库（库存不足，防止超卖）
    over_sku = f"BENCH-OVER-{level}"
    over_stock = max(level // 2, 1)
    # 建单时库存充足以便订单确认占用成功，随后把实际库存压到 over_stock，模拟并发争抢同一库存
    over_product = create_stock_product(bench_url, over_sku, level + 10, seed["warehouse_id"], seed["location_id"])
    over_ids = prepare_outbounds(client, over_product, level, customer_id)
    set_product_stock(bench_url, over_product, over_stock)
    tasks = [
        (lambda oid=oid: client.request("POST", f"/api/outbounds/{oid}/status", json={"action": "ship"}))
        for oid in over_ids
    ]
    result = run_tasks(tasks, level, sampler)
    result["note"] = f"初始库存 {over_stock}，并发 {level} 张出库单各出 1，预期成功 {over_stock} 单、其余被拒绝"
    record("同一库存并发出库（防超卖）", result)

    # 7) 并发审批（不同订单并发通过 + 同一订单重复审批保护）
    pending_ids = prepare_pending_orders(client, product_id, level, customer_id)
    tasks = [
        (lambda oid=oid: approver_client.request("POST", f"/api/sales-orders/{oid}/status", json={"action": "approve"}))
        for oid in pending_ids
    ]
    record("并发审批（不同订单）", run_tasks(tasks, level, sampler))

    dup_ids = prepare_pending_orders(client, product_id, 1, customer_id)
    dup_tasks = [
        (lambda oid=dup_ids[0]: approver_client.request("POST", f"/api/sales-orders/{oid}/status", json={"action": "approve"}))
        for _ in range(min(level, 10))
    ]
    result = run_tasks(dup_tasks, min(level, 10), sampler)
    result["note"] = "同一待审批订单并发重复审批，预期仅 1 次成功、其余 4xx 拒绝"
    record("并发审批（重复提交保护）", result)

    # 8) 财务并发过账（同一期间并发手工凭证）
    period = datetime.now().strftime("%Y-%m")
    voucher_date = datetime.now().strftime("%Y-%m-%dT00:00:00")

    def make_voucher(i: int):
        return lambda: client.request(
            "POST", "/api/ledger/vouchers",
            json={
                "voucher_date": voucher_date,
                "summary": f"并发过账-{level}-{i}-{uuid.uuid4().hex[:6]}",
                "lines": [
                    {"account_code": "1001", "summary": "借：库存现金", "debit": 100.0 + i, "credit": 0.0},
                    {"account_code": "5001", "summary": "贷：主营业务收入", "debit": 0.0, "credit": 100.0 + i},
                ],
            },
        )

    record("财务并发过账", run_tasks([make_voucher(i) for i in range(level * 2)], level, sampler))

    # 9) 文件批量导入（每请求一个独立客户 Excel 文件）
    def make_import(i: int):
        content = build_customer_xlsx(f"压测导入客户-{level}-{i}-{uuid.uuid4().hex[:6]}")

        def task():
            return client.request(
                "POST", "/api/data-exchange/opening-import/customers",
                files={"file": ("customers.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )

        return task

    record("文件批量导入", run_tasks([make_import(i) for i in range(level)], level, sampler))

    # 库存并发结果精确校验
    engine = create_engine(bench_url)
    with engine.connect() as conn:
        ship_balance = conn.execute(
            text("SELECT COALESCE(SUM(quantity),0) FROM stock_balances WHERE product_id = :pid"), {"pid": ship_product}
        ).scalar()
        over_balance = conn.execute(
            text("SELECT COALESCE(SUM(quantity),0) FROM stock_balances WHERE product_id = :pid"), {"pid": over_product}
        ).scalar()
        ship_logs = conn.execute(
            text("SELECT COALESCE(SUM(change_qty),0) FROM stock_logs WHERE product_id = :pid"), {"pid": ship_product}
        ).scalar()
        over_logs = conn.execute(
            text("SELECT COALESCE(SUM(change_qty),0) FROM stock_logs WHERE product_id = :pid"), {"pid": over_product}
        ).scalar()
    engine.dispose()
    rows.append({
        "scenario": "库存扣减校验",
        "concurrency": level,
        "ship_initial": level + 10,
        "ship_expected": 10,
        "ship_actual": int(ship_balance),
        "ship_logs_delta": int(ship_logs),
        "oversell_initial": over_stock,
        "oversell_expected": 0,
        "oversell_actual": int(over_balance),
        "oversell_logs_delta": int(over_logs),
    })
    print(f"  [L{level}] 库存校验: 充足余量={ship_balance}(期望 10) 超卖余量={over_balance}(期望 0)")
    return rows


def verify_consistency(bench_url: str) -> dict:
    engine = create_engine(bench_url)
    checks = {}
    with engine.connect() as conn:
        checks["negative_stock_balances"] = int(conn.execute(
            text("SELECT count(*) FROM stock_balances WHERE quantity < 0 OR frozen_qty < 0")
        ).scalar())
        checks["product_stock_mismatch"] = int(conn.execute(text(
            "SELECT count(*) FROM products p WHERE p.stock_qty <> "
            "COALESCE((SELECT SUM(sb.quantity) FROM stock_balances sb WHERE sb.product_id = p.id), 0)"
        )).scalar())
        checks["duplicate_sales_order_no"] = int(conn.execute(text(
            "SELECT count(*) FROM (SELECT order_no FROM sales_orders GROUP BY order_no HAVING count(*) > 1) t"
        )).scalar())
        checks["duplicate_purchase_order_no"] = int(conn.execute(text(
            "SELECT count(*) FROM (SELECT order_no FROM purchase_orders GROUP BY order_no HAVING count(*) > 1) t"
        )).scalar())
        checks["duplicate_outbound_no"] = int(conn.execute(text(
            "SELECT count(*) FROM (SELECT outbound_no FROM outbound_orders GROUP BY outbound_no HAVING count(*) > 1) t"
        )).scalar())
        checks["duplicate_voucher_no"] = int(conn.execute(text(
            "SELECT count(*) FROM (SELECT voucher_no FROM vouchers GROUP BY voucher_no HAVING count(*) > 1) t"
        )).scalar())
        checks["unbalanced_vouchers"] = int(conn.execute(text(
            "SELECT count(*) FROM vouchers WHERE abs(total_debit - total_credit) > 0.005"
        )).scalar())
        checks["voucher_line_mismatch"] = int(conn.execute(text(
            "SELECT count(*) FROM vouchers v WHERE abs(v.total_debit - "
            "COALESCE((SELECT SUM(debit) FROM voucher_lines l WHERE l.voucher_id = v.id), 0)) > 0.005 "
            "OR abs(v.total_credit - COALESCE((SELECT SUM(credit) FROM voucher_lines l WHERE l.voucher_id = v.id), 0)) > 0.005"
        )).scalar())
        checks["stock_log_vs_balance_mismatch"] = int(conn.execute(text(
            "SELECT count(*) FROM products p WHERE (p.sku LIKE 'BENCH-SHIP-%' OR p.sku LIKE 'BENCH-OVER-%') "
            "AND p.stock_qty <> COALESCE((SELECT SUM(change_qty) FROM stock_logs l WHERE l.product_id = p.id), 0) "
            "+ CASE WHEN p.sku LIKE 'BENCH-SHIP-%' THEN CAST(split_part(p.sku, '-', 3) AS int) + 10 "
            "WHEN p.sku LIKE 'BENCH-OVER-%' THEN GREATEST(CAST(split_part(p.sku, '-', 3) AS int) / 2, 1) ELSE 0 END"
        )).scalar())
        checks["sales_order_count"] = int(conn.execute(text("SELECT count(*) FROM sales_orders")).scalar())
        checks["outbound_shipped_count"] = int(conn.execute(text(
            "SELECT count(*) FROM outbound_orders WHERE status IN ('shipped','signed')"
        )).scalar())
        checks["voucher_count"] = int(conn.execute(text("SELECT count(*) FROM vouchers")).scalar())
        checks["voucher_total_debit"] = round(float(conn.execute(text(
            "SELECT COALESCE(SUM(total_debit),0) FROM vouchers"
        )).scalar()), 2)
        checks["voucher_total_credit"] = round(float(conn.execute(text(
            "SELECT COALESCE(SUM(total_credit),0) FROM vouchers"
        )).scalar()), 2)
        checks["total_stock_balance"] = int(conn.execute(text(
            "SELECT COALESCE(SUM(quantity),0) FROM stock_balances"
        )).scalar())
        checks["stock_log_total"] = int(conn.execute(text(
            "SELECT COALESCE(SUM(change_qty),0) FROM stock_logs"
        )).scalar())
    engine.dispose()
    failed = {
        k: v for k, v in checks.items()
        if k not in ("sales_order_count", "outbound_shipped_count", "voucher_count", "voucher_total_debit",
                     "voucher_total_credit", "total_stock_balance", "stock_log_total") and v != 0
    }
    if abs(checks["voucher_total_debit"] - checks["voucher_total_credit"]) > 0.005:
        failed["voucher_balance_total"] = f"{checks['voucher_total_debit']} != {checks['voucher_total_credit']}"
    checks["passed"] = not failed
    checks["failed"] = failed
    return checks


def write_report(report: dict, report_dir: Path) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "pg-benchmark-report.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = report_dir / "pg-benchmark-report.md"
    lines = [
        "# PostgreSQL 并发与性能实测报告",
        "",
        f"- 执行时间：{report['generated_at']}",
        f"- 数据库：{report['database']}（PostgreSQL）",
        f"- 并发档位：{', '.join(str(x) for x in report['levels'])}",
        f"- 一致性校验：{'通过' if report['consistency']['passed'] else '失败'}",
        "",
        "## 业务场景指标",
        "",
        "| 并发 | 场景 | 请求数 | 吞吐(rps) | P50(ms) | P95(ms) | P99(ms) | 错误率(%) | 4xx拒绝 | 最大连接 | 最大锁等待 | 死锁累计 | 后端CPU(%) | 后端内存(MB) | PG内存(MB) |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in report["scenarios"]:
        if "requests" not in row:
            continue
        lines.append(
            f"| {row['concurrency']} | {row['scenario']} | {row['requests']} | {row['throughput_rps']} | "
            f"{row['p50_ms']} | {row['p95_ms']} | {row['p99_ms']} | {row['error_rate']} | {row['rejected_4xx']} | "
            f"{row['connections_max']} | {row['lock_waits_max']} | {row['deadlocks_total']} | "
            f"{row['server_cpu_max']} | {row['server_mem_max_mb']} | {row['pg_mem_max_mb']} |"
        )
    lines += ["", "## 各并发档位库存并发校验", ""]
    lines.append("| 并发 | 充足初始库存 | 充足期望余量 | 充足实际余量 | 流水扣减 | 防超卖初始库存 | 防超卖期望余量 | 防超卖实际余量 | 防超卖流水 |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for row in report["scenarios"]:
        if row.get("scenario") == "库存扣减校验":
            lines.append(
                f"| {row['concurrency']} | {row['ship_initial']} | {row['ship_expected']} | {row['ship_actual']} | "
                f"{row['ship_logs_delta']} | {row['oversell_initial']} | {row['oversell_expected']} | "
                f"{row['oversell_actual']} | {row['oversell_logs_delta']} |"
            )
    lines += ["", "## 一致性校验明细", "", "```json", json.dumps(report["consistency"], ensure_ascii=False, indent=2), "```"]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


def main() -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL 并发与性能实测")
    parser.add_argument("--pg-url", default=os.getenv("TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:55432/postgres"))
    parser.add_argument("--levels", default="5,10,20,30,50")
    parser.add_argument("--report-dir", default=str(BASE_DIR.parent / "docs" / "reports"))
    args = parser.parse_args()
    levels = [int(x) for x in args.levels.split(",") if x.strip()]

    print("1/4 初始化独立基准 PostgreSQL 数据库并执行 Alembic 迁移 ...")
    bench_url = prepare_database(args.pg_url)
    seed = seed_database(bench_url)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    print(f"2/4 启动真实后端服务 {base_url} ...")
    proc = start_server(bench_url, port)
    sampler = DbSampler(args.pg_url, proc.pid)
    scenarios: list[dict] = []
    try:
        login = httpx.post(f"{base_url}/api/auth/login", json={"username": "admin", "password": PASSWORD}, timeout=30)
        if login.status_code != 200:
            raise RuntimeError(f"管理员登录失败：{login.status_code} {login.text}")
        token = login.json()["access_token"]
        login2 = httpx.post(f"{base_url}/api/auth/login", json={"username": "approver", "password": PASSWORD}, timeout=30)
        if login2.status_code != 200:
            raise RuntimeError(f"审批人登录失败：{login2.status_code} {login2.text}")
        approver_token = login2.json()["access_token"]
        client = BenchClient(base_url, token)
        approver_client = BenchClient(base_url, approver_token)
        print("3/4 执行并发业务压测 ...")
        for level in levels:
            print(f"== 并发 {level} ==")
            scenarios.extend(run_level(level, bench_url, base_url, client, approver_client, seed, sampler))
        print("4/4 校验库存、财务与订单一致性 ...")
        consistency = verify_consistency(bench_url)
    finally:
        sampler.close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        try:
            proc._bench_log_handle.close()  # type: ignore[attr-defined]
        except Exception:
            pass

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "database": BENCH_DB,
        "levels": levels,
        "scenarios": scenarios,
        "consistency": consistency,
    }
    json_path, md_path = write_report(report, Path(args.report_dir))
    print(f"报告已生成：{json_path} / {md_path}")
    print(f"一致性校验：{'PASS' if consistency['passed'] else 'FAIL'} {consistency['failed']}")
    return 0 if consistency["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
