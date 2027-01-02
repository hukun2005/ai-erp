"""AI-ERP 性能基准脚本（质量提升 10.0 · P1）。

用法（针对独立基准库启动的后端，禁止对生产环境压测）：
    python scripts/perf/benchmark_10.py --base-url http://127.0.0.1:8001 \
        --levels 5,10,20,30,50 --out bench.json

采用 asyncio + httpx.AsyncClient 以信号量控制并发（避免线程客户端自身成为瓶颈），
输出每个并发级别下各业务场景的 P50/P95/P99、错误率、吞吐与资源采样，并做并发出库一致性校验。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import threading
import time
from pathlib import Path

import httpx

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((pct / 100) * (len(ordered) - 1)))))
    return ordered[index]


class Sampler(threading.Thread):
    def __init__(self, pg_dsn: str | None):
        super().__init__(daemon=True)
        self.pg_dsn = pg_dsn
        self.stop_event = threading.Event()
        self.cpu: list[float] = []
        self.mem: list[float] = []
        self.conns: list[int] = []

    def run(self):
        conn = None
        if self.pg_dsn:
            try:
                import psycopg2

                conn = psycopg2.connect(self.pg_dsn, connect_timeout=2)
                conn.autocommit = True
            except Exception:
                conn = None
        if psutil:
            psutil.cpu_percent(interval=None)
        while not self.stop_event.is_set():
            if psutil:
                self.cpu.append(psutil.cpu_percent(interval=None))
                self.mem.append(psutil.virtual_memory().percent)
            if conn is not None:
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
                        self.conns.append(int(cur.fetchone()[0]))
                except Exception:
                    pass
            time.sleep(0.2)
        if conn is not None:
            conn.close()

    def summary(self) -> dict:
        return {
            "cpu_avg_pct": round(statistics.mean(self.cpu), 1) if self.cpu else None,
            "cpu_peak_pct": round(max(self.cpu), 1) if self.cpu else None,
            "mem_avg_pct": round(statistics.mean(self.mem), 1) if self.mem else None,
            "db_conn_peak": max(self.conns) if self.conns else None,
        }


async def run_scenario(client: httpx.AsyncClient, headers: dict, level: int, requests: int, method: str, path: str, *, json_body=None, auth=True, params=None):
    sem = asyncio.Semaphore(level)
    latencies: list[float] = []
    statuses: list[int] = []

    async def one():
        async with sem:
            start = time.perf_counter()
            try:
                response = await client.request(
                    method,
                    path,
                    json=json_body,
                    params=params,
                    headers=headers if auth else None,
                )
                status = response.status_code
            except Exception:
                status = -1
            latencies.append((time.perf_counter() - start) * 1000)
            statuses.append(status)

    wall_start = time.perf_counter()
    await asyncio.gather(*[one() for _ in range(requests)])
    wall = time.perf_counter() - wall_start
    ok = [ms for status, ms in zip(statuses, latencies) if 200 <= status < 300]
    return {
        "requests": requests,
        "ok": len(ok),
        "error_rate": round(1 - len(ok) / requests, 4),
        "error_statuses": sorted({status for status in statuses if not 200 <= status < 300}),
        "p50_ms": round(_percentile(latencies, 50), 1),
        "p95_ms": round(_percentile(latencies, 95), 1),
        "p99_ms": round(_percentile(latencies, 99), 1),
        "avg_ms": round(statistics.mean(latencies), 1),
        "throughput_rps": round(requests / wall, 1) if wall > 0 else 0.0,
    }


async def main_async(args) -> dict:
    base = args.base_url.rstrip("/")
    levels = [int(x) for x in args.levels.split(",") if x.strip()]
    async with httpx.AsyncClient(base_url=base, timeout=120) as client:
        login = await client.post("/api/auth/login", json={"username": args.user, "password": args.password})
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        product = (await client.get("/api/products", params={"page": 1, "page_size": 1}, headers=headers)).json()["items"][0]
        raw = (await client.get("/api/products", params={"page": 1, "page_size": 1, "product_type": "raw_material"}, headers=headers)).json()["items"][0]
        customer = (await client.get("/api/customers", params={"page": 1, "page_size": 1}, headers=headers)).json()["items"][0]
        supplier = (await client.get("/api/suppliers", params={"page": 1, "page_size": 1}, headers=headers)).json()["items"][0]
        pid, raw_pid, cid, sid = product["id"], raw["id"], customer["id"], supplier["id"]
        print(f"基准样本：product={pid} raw={raw_pid} customer={cid} supplier={sid}")

        scenarios = {
            "login": ("POST", "/api/auth/login", {"json_body": {"username": args.user, "password": args.password}, "auth": False}),
            "product_list": ("GET", "/api/products", {"params": {"page": 1, "page_size": 20}}),
            "sales_order_list": ("GET", "/api/sales-orders", {"params": {"page": 1, "page_size": 20}}),
            "inventory_stock": ("GET", "/api/inventory/stock", {"params": {"page": 1, "page_size": 20}}),
            "dashboard_summary": ("GET", "/api/dashboard/summary", {}),
            "decision_overview": ("GET", "/api/decision/overview", {"params": {"range": "30d"}}),
            "sales_order_create": (
                "POST",
                "/api/sales-orders",
                {"json_body": {"customer_id": cid, "remark": "bench", "items": [{"product_id": pid, "quantity": 1, "unit_price": 12.34}]}},
            ),
            "purchase_order_create": (
                "POST",
                "/api/purchase-orders",
                {"json_body": {"supplier_id": sid, "remark": "bench", "items": [{"product_id": raw_pid, "quantity": 1, "unit_price": 8.88}]}},
            ),
        }

        results: dict = {"base_url": base, "levels": {}}
        for level in levels:
            per_scenario = max(20, level * 2)
            level_result: dict = {}
            sampler = Sampler(args.pg_dsn or None)
            sampler.start()
            wall_start = time.perf_counter()
            for name, (method, path, kwargs) in scenarios.items():
                level_result[name] = await run_scenario(client, headers, level, per_scenario, method, path, **kwargs)
            wall = time.perf_counter() - wall_start
            sampler.stop_event.set()
            sampler.join(timeout=3)
            total = per_scenario * len(scenarios)
            level_result["_meta"] = {
                "elapsed_s": round(wall, 2),
                "total_requests": total,
                "throughput_rps": round(total / wall, 1) if wall > 0 else 0.0,
                **sampler.summary(),
            }
            results["levels"][str(level)] = level_result
            print(f"\n=== 并发 {level}（每场景 {per_scenario} 请求，总耗时 {wall:.1f}s）===")
            for name in scenarios:
                r = level_result[name]
                print(
                    f"  {name:22s} P50={r['p50_ms']:7.1f}ms P95={r['p95_ms']:7.1f}ms P99={r['p99_ms']:7.1f}ms "
                    f"rps={r['throughput_rps']:6.1f} err={r['error_rate']:.2%}"
                    + (f" {r['error_statuses']}" if r["error_statuses"] else "")
                )
            print(f"  meta: {level_result['_meta']}")

        # 并发出库一致性校验：先补足库存，再 50 并发各出库 1
        adjust = await client.post(
            "/api/inventory/adjust", headers=headers, json={"product_id": pid, "change_type": "in", "quantity": 500, "reason": "bench-init"}
        )
        adjust.raise_for_status()
        detail = await client.get(f"/api/inventory/stock/{pid}", headers=headers)
        start_stock = int(detail.json()["basic"]["stock_qty"])
        attempts = 50
        sem = asyncio.Semaphore(attempts)

        async def out_one():
            async with sem:
                start = time.perf_counter()
                response = await client.post(
                    "/api/inventory/adjust",
                    headers=headers,
                    json={"product_id": pid, "change_type": "out", "quantity": 1, "reason": "bench-out"},
                )
                return response.status_code, (time.perf_counter() - start) * 1000

        outs = await asyncio.gather(*[out_one() for _ in range(attempts)])
        successes = sum(1 for status, _ in outs if 200 <= status < 300)
        detail = await client.get(f"/api/inventory/stock/{pid}", headers=headers)
        end_stock = int(detail.json()["basic"]["stock_qty"])
        latencies = sorted(ms for _, ms in outs)
        results["concurrent_stock_out"] = {
            "start_stock": start_stock,
            "attempts": attempts,
            "successes": successes,
            "end_stock": end_stock,
            "expected_end_stock": start_stock - successes,
            "consistent": end_stock == start_stock - successes and end_stock >= 0,
            "p95_ms": round(_percentile(latencies, 95), 1),
            "error_statuses": sorted({status for status, _ in outs if not 200 <= status < 300}),
        }
        print("\n并发出库一致性：", json.dumps(results["concurrent_stock_out"], ensure_ascii=False))
        return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="admin123")
    parser.add_argument("--levels", default="5,10,20,30,50")
    parser.add_argument("--out", default="")
    parser.add_argument("--pg-dsn", default="")
    args = parser.parse_args()
    results = asyncio.run(main_async(args))
    if args.out:
        Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入 {args.out}")


if __name__ == "__main__":
    main()
