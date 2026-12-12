"""AI 模型接入中心测试：单模型、双模型、自定义与 SSRF、费用边界、故障降级。

测试不访问任何真实模型：统一用 ScriptedTransport 替身，按请求内容返回预设响应，
这样「能力探测 / 主备切换 / 预算拦截」都是真实代码路径，只有网络被替换。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.ai_models import adapters, catalog, crypto, router as task_router, service, ssrf
from app.ai_models.capabilities import ProbeResult
from app.config import settings
from app.models import AiFallbackEvent, AiModelConfig, AiProviderConfig, AiUsageRecord, User
from app.services import ai_service

TASK = "ai.chat"


# ---------------- 替身 ----------------
class ScriptedTransport:
    """按请求内容返回预设响应，并记录每次调用。"""

    def __init__(self, handler=None):
        self.calls = []
        self.handler = handler or (lambda url, payload: adapters.TransportResponse(200, {"choices": [{"message": {"content": "OK"}}]}))

    def post(self, url, headers, payload, timeout):
        self.calls.append({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        result = self.handler(url, payload)
        if isinstance(result, Exception):
            raise result
        return result


def ok_body(content: str = "OK", tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return adapters.TransportResponse(
        200,
        {
            "choices": [{"message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30},
        },
    )


def default_handler(url, payload):
    """能力探测与对话的通用脚本。"""
    if url.endswith("/embeddings"):
        return adapters.TransportResponse(404, {"error": {"message": "not found"}}, "not found")
    messages = payload.get("messages") or []
    joined = json.dumps(messages, ensure_ascii=False)
    if "ping_probe" in joined and payload.get("tools"):
        return ok_body(
            "",
            [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "ping_probe", "arguments": '{"echo":"ok"}'},
                }
            ],
        )
    if '"type": "image_url"' in joined:
        return adapters.TransportResponse(400, {"error": {"message": "model does not support image"}}, "image")
    if "记住数字" in joined:
        return ok_body("8")
    if "只输出 JSON" in joined:
        return ok_body('{"status":"ok","count":1}')
    if "连通性测试" in joined:
        return ok_body("OK")
    return ok_body("近 30 天营收 1500 元。")


@pytest.fixture()
def center(api, monkeypatch):
    """统一夹具：固定加密密钥、固定 DNS 解析、替换 HTTP 传输。"""
    monkeypatch.setenv("AI_KEY_SECRET", "unit-test-secret")
    monkeypatch.delenv("AI_ALLOW_PRIVATE_ENDPOINTS", raising=False)
    monkeypatch.delenv("AI_ALLOWED_PORTS", raising=False)
    crypto.reset_key_cache()
    monkeypatch.setattr(
        ssrf, "_resolver", lambda host, port, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))]
    )
    transport = ScriptedTransport(default_handler)
    monkeypatch.setattr(adapters, "HttpxTransport", lambda *a, **k: transport)
    api.transport = transport
    yield api
    crypto.reset_key_cache()


def _admin(db):
    return db.scalar(select(User).where(User.username == "admin"))


def create_model(api, model_id="deepseek-chat", role="primary", provider_key="deepseek", verify=False, **extra):
    payload = {
        "provider_key": provider_key,
        "model_id": model_id,
        "display_name": model_id,
        "api_key": "sk-test-1234567890abcd",
        "role": role,
        "verify": verify,
        "fee_status": extra.pop("fee_status", "UNKNOWN"),
    }
    payload.update(extra)
    response = api.client.post("/api/ai/models", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def grant_capabilities(api, model_pk, capabilities=("text",)):
    with api.session() as db:
        rows = [ProbeResult(item, "SUPPORTED", "test") for item in capabilities]
        service.save_capabilities(db, model_pk, rows)


# ---------------- A. 单模型 ----------------
def test_single_model_is_enough(center):
    data = create_model(center)
    grant_capabilities(center, data["id"], ("text", "tool_calling"))

    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db,
            TASK,
            task_router.ModelRequest(messages=[{"role": "user", "content": "近 30 天卖了多少"}]),
            user=admin,
            transport=center.transport,
        )
        assert result.ok is True
        assert result.backup_used is False
        assert "1500" in result.content
        usage = db.scalars(select(AiUsageRecord)).all()
        assert len(usage) == 1 and usage[0].status == "success"
        assert usage[0].task_key == TASK


def test_api_key_is_encrypted_and_never_returned(center):
    data = create_model(center)
    raw_key = "sk-test-1234567890abcd"
    assert raw_key not in json.dumps(data, ensure_ascii=False)
    assert data["api_key_masked"] == "****abcd"

    with center.session() as db:
        provider = db.scalar(select(AiProviderConfig))
        assert provider.api_key_encrypted and provider.api_key_encrypted.startswith(crypto.PREFIX)
        assert raw_key not in provider.api_key_encrypted
        assert crypto.decrypt_secret(provider.api_key_encrypted) == raw_key

    listed = center.client.get("/api/ai/models").json()["items"]
    assert raw_key not in json.dumps(listed, ensure_ascii=False)


def test_connection_test_records_real_capabilities(center):
    data = create_model(center)
    result = center.client.post(f"/api/ai/models/{data['id']}/test").json()
    caps = {item["capability"]: item["status"] for item in result["capabilities"]}
    assert result["ok"] is True
    assert caps["text"] == "SUPPORTED"
    assert caps["multi_turn"] == "SUPPORTED"
    assert caps["structured_output"] == "SUPPORTED"
    assert caps["tool_calling"] == "SUPPORTED"
    assert caps["image_input"] == "UNSUPPORTED"  # 不能因为能聊天就说支持看图
    assert caps["embedding"] == "UNSUPPORTED"


def test_invalid_credentials_mark_model_unusable(center):
    def handler(url, payload):
        return adapters.TransportResponse(401, {"error": {"message": "invalid api key"}}, "invalid")

    center.transport.handler = handler
    data = create_model(center)
    result = center.client.post(f"/api/ai/models/{data['id']}/test").json()
    assert result["ok"] is False
    caps = {item["capability"]: item["status"] for item in result["capabilities"]}
    assert caps["text"] == "FAILED"

    with center.session() as db:
        admin = _admin(db)
        routed = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin
        )
        assert routed.ok is False
        assert "未通过" in routed.blocked_reason or "未验证" in routed.blocked_reason


# ---------------- B. 双模型 ----------------
def test_service_failure_switches_to_backup(center):
    primary = create_model(center, "deepseek-chat", role="primary")
    backup = create_model(center, "qwen-plus", role="backup", provider_key="qwen")
    grant_capabilities(center, primary["id"])
    grant_capabilities(center, backup["id"])

    def handler(url, payload):
        if "deepseek" in url or "deepseek" in json.dumps(payload):
            return adapters.TransportResponse(503, {"error": {"message": "service unavailable"}}, "503")
        return ok_body("备用模型回答：营收 1500 元。")

    center.transport.handler = handler
    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "近 30 天卖了多少"}]),
            user=admin, transport=center.transport,
        )
        assert result.ok is True and result.backup_used is True
        assert "备用模型回答" in result.content
        events = db.scalars(select(AiFallbackEvent)).all()
        assert len(events) == 1 and events[0].allowed is True and events[0].category == "service"
        usage = db.scalars(select(AiUsageRecord).order_by(AiUsageRecord.id)).all()
        assert [row.status for row in usage] == ["failed", "success"]
        assert usage[1].backup_used is True and usage[1].fallback_from == "deepseek-chat"


def test_quota_exhausted_stops_instead_of_switching(center):
    primary = create_model(center, "glm-4-flash", role="primary", provider_key="glm", fee_status="FREE_VERIFIED")
    backup = create_model(center, "gpt-4o-mini", role="backup", provider_key="openai", fee_status="PAID")
    grant_capabilities(center, primary["id"])
    grant_capabilities(center, backup["id"])

    def handler(url, payload):
        if "glm" in url or "bigmodel" in url:
            return adapters.TransportResponse(
                429, {"error": {"message": "insufficient quota, free tier exhausted"}}, "quota"
            )
        return ok_body("不该被调用")

    center.transport.handler = handler
    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        assert result.ok is False
        assert result.backup_used is False
        assert "未切换备用模型" in result.blocked_reason
        events = db.scalars(select(AiFallbackEvent)).all()
        assert events and events[0].allowed is False and events[0].category == "cost"
        model = db.get(AiModelConfig, primary["id"])
        assert model.fee_status == "NOT_AVAILABLE"  # 免费额度耗尽只能暂停，不自动充值
        # 备用模型一次都没被调用
        assert all("openai" not in call["url"] for call in center.transport.calls)


def test_fallback_disabled_by_policy(center):
    primary = create_model(center, "deepseek-chat", role="primary")
    backup = create_model(center, "qwen-plus", role="backup", provider_key="qwen")
    grant_capabilities(center, primary["id"])
    grant_capabilities(center, backup["id"])
    with center.session() as db:
        service.set_budget(db, {"fallback_mode": "never"})

    center.transport.handler = lambda url, payload: adapters.TransportResponse(500, {"error": {"message": "boom"}}, "500")
    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        assert result.ok is False
        events = db.scalars(select(AiFallbackEvent)).all()
        assert events[0].allowed is False
        assert "禁止自动切换" in events[0].detail


def test_capability_gap_blocks_task_without_calling_model(center):
    data = create_model(center, "deepseek-chat")
    grant_capabilities(center, data["id"], ("text",))  # 没测过图片
    center.transport.calls.clear()
    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db, "ai.vision.ocr", task_router.ModelRequest(messages=[{"role": "user", "content": "看图"}]),
            user=admin, transport=center.transport,
        )
        assert result.ok is False
        assert "尚未验证" in result.blocked_reason
        assert center.transport.calls == []


def test_third_enabled_model_is_rejected(center):
    create_model(center, "deepseek-chat", role="primary")
    create_model(center, "qwen-plus", role="backup", provider_key="qwen")
    response = center.client.post(
        "/api/ai/models",
        json={
            "provider_key": "glm",
            "model_id": "glm-4-flash",
            "api_key": "sk-abcdefgh1234",
            "role": "backup",
            "verify": False,
        },
    )
    assert response.status_code == 400
    assert "最多启用" in response.json()["detail"]


def test_no_model_means_ai_unavailable_but_erp_works(center, monkeypatch):
    with center.session() as db:
        admin = _admin(db)
        available, reason = task_router.availability(db, TASK)
        assert available is False and "尚未配置" in reason
        answer = ai_service.chat(db, "哪些商品需要补货？", [], admin)
        assert answer["source"] == "rule" and answer["answer"]


def test_erp_falls_back_to_rules_when_model_fails(center, monkeypatch):
    data = create_model(center, "deepseek-chat")
    grant_capabilities(center, data["id"], ("text", "tool_calling"))

    def broken(*args, **kwargs):
        return adapters.Reply(ok=False, error_kind="timeout", error="请求超时")

    monkeypatch.setattr(task_router, "_execute", broken)
    with center.session() as db:
        admin = _admin(db)
        answer = ai_service.chat(db, "哪些商品需要补货？", [], admin)
        assert answer["source"] == "rule"
        assert answer["answer"]


# ---------------- C. 自定义模型与 SSRF ----------------
def test_custom_base_url_with_private_address_is_rejected(center):
    response = center.client.post(
        "/api/ai/models",
        json={
            "provider_key": "custom",
            "model_id": "local-llm",
            "api_key": "sk-local",
            "base_url": "http://127.0.0.1:8080/v1",
            "verify": False,
        },
    )
    assert response.status_code == 400
    assert "HTTPS" in response.json()["detail"] or "内网" in response.json()["detail"]


def test_custom_base_url_with_localhost_is_rejected(center):
    response = center.client.post(
        "/api/ai/models",
        json={
            "provider_key": "custom",
            "model_id": "local-llm",
            "api_key": "sk-local",
            "base_url": "https://localhost/v1",
            "verify": False,
        },
    )
    assert response.status_code == 400
    assert "localhost" in response.json()["detail"]


def test_custom_base_url_with_metadata_ip_is_rejected(center):
    response = center.client.post(
        "/api/ai/models",
        json={
            "provider_key": "custom",
            "model_id": "meta",
            "api_key": "sk-x",
            "base_url": "https://169.254.169.254/latest",
            "verify": False,
        },
    )
    assert response.status_code == 400
    assert "元数据" in response.json()["detail"]


def test_custom_base_url_with_unusual_port_is_rejected(center):
    response = center.client.post(
        "/api/ai/models",
        json={
            "provider_key": "custom",
            "model_id": "weird",
            "api_key": "sk-x",
            "base_url": "https://api.example.com:8080/v1",
            "verify": False,
        },
    )
    assert response.status_code == 400
    assert "端口" in response.json()["detail"]


def test_custom_public_endpoint_is_allowed(center):
    data = create_model(center, "my-model", provider_key="custom", base_url="https://api.example.com/v1")
    assert data["provider_key"] == "custom"
    assert data["base_url"] == "https://api.example.com/v1"


def test_private_dns_resolution_is_rejected(center, monkeypatch):
    monkeypatch.setattr(
        ssrf, "_resolver", lambda host, port, **kwargs: [(2, 1, 6, "", ("10.0.0.8", port))]
    )
    response = center.client.post(
        "/api/ai/models",
        json={
            "provider_key": "custom",
            "model_id": "internal-gateway",
            "api_key": "sk-x",
            "base_url": "https://llm.internal.example.com/v1",
            "verify": False,
        },
    )
    assert response.status_code == 400
    assert "内网" in response.json()["detail"]


# ---------------- E. 费用与预算 ----------------
def test_zero_cost_policy_blocks_paid_model(center):
    data = create_model(center, "gpt-4o-mini", provider_key="openai", fee_status="PAID")
    grant_capabilities(center, data["id"])
    with center.session() as db:
        service.set_budget(db, {"require_free_only": True, "allow_paid": False})
    center.transport.calls.clear()
    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        assert result.ok is False
        assert "零费用" in result.blocked_reason
        assert center.transport.calls == []
        usage = db.scalars(select(AiUsageRecord)).all()
        assert usage[-1].status == "blocked"


def test_daily_call_limit_is_enforced(center):
    data = create_model(center, "deepseek-chat")
    grant_capabilities(center, data["id"])
    with center.session() as db:
        service.set_budget(db, {"daily_call_limit": 1})
        admin = _admin(db)
        first = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        assert first.ok is True
        second = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "再来一次"}]), user=admin,
            transport=center.transport,
        )
        assert second.ok is False
        assert "调用量已达上限" in second.blocked_reason


def test_cost_is_estimated_only_when_price_configured(center):
    free = create_model(center, "glm-4-flash", provider_key="glm")
    grant_capabilities(center, free["id"])
    with center.session() as db:
        admin = _admin(db)
        task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        row = db.scalars(select(AiUsageRecord).order_by(AiUsageRecord.id.desc())).first()
        assert row.cost == 0 and row.cost_source == "unknown"

    priced = create_model(center, "qwen-plus", provider_key="qwen", input_price_per_1k=0.002, output_price_per_1k=0.006)
    grant_capabilities(center, priced["id"])
    with center.session() as db:
        admin = _admin(db)
        task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        row = db.scalars(select(AiUsageRecord).order_by(AiUsageRecord.id.desc())).first()
        assert row.input_tokens == 120 and row.output_tokens == 30
        assert row.cost > 0 and row.cost_source == "user"


# ---------------- F. 故障与权限 ----------------
def test_timeout_on_both_models_keeps_request_logged(center):
    primary = create_model(center, "deepseek-chat", role="primary")
    backup = create_model(center, "qwen-plus", role="backup", provider_key="qwen")
    grant_capabilities(center, primary["id"])
    grant_capabilities(center, backup["id"])

    def handler(url, payload):
        raise adapters.TransportError("timeout", "请求超时（45s）")

    center.transport.handler = handler
    with center.session() as db:
        admin = _admin(db)
        result = task_router.run(
            db, TASK, task_router.ModelRequest(messages=[{"role": "user", "content": "你好"}]), user=admin,
            transport=center.transport,
        )
        assert result.ok is False
        assert "均调用失败" in result.blocked_reason
        usage = db.scalars(select(AiUsageRecord).order_by(AiUsageRecord.id)).all()
        assert [row.status for row in usage] == ["failed", "failed"]
        assert all(row.error_kind == "timeout" for row in usage)


def test_model_center_requires_permission(center):
    denied = center.client.get(
        "/api/ai/models/status", headers={"Authorization": f"Bearer {center.sales_token}"}
    )
    assert denied.status_code == 403
    assert "ai:model:view" in denied.json()["detail"]

    denied_create = center.client.post(
        "/api/ai/models",
        json={"provider_key": "deepseek", "model_id": "deepseek-chat", "api_key": "sk-x", "verify": False},
        headers={"Authorization": f"Bearer {center.sales_token}"},
    )
    assert denied_create.status_code == 403


def test_status_payload_reports_single_and_dual_modes(center):
    empty = center.client.get("/api/ai/models/status").json()
    assert empty["mode"] == "none" and empty["blocking_reasons"]

    first = create_model(center, "deepseek-chat", role="primary")
    grant_capabilities(center, first["id"])
    single = center.client.get("/api/ai/models/status").json()
    assert single["mode"] == "single"
    assert single["primary"]["model_id"] == "deepseek-chat"
    assert single["backup"] is None

    second = create_model(center, "qwen-plus", role="backup", provider_key="qwen")
    grant_capabilities(center, second["id"])
    dual = center.client.get("/api/ai/models/status").json()
    assert dual["mode"] == "dual"
    assert dual["backup"]["model_id"] == "qwen-plus"


def test_delete_model_removes_credentials(center):
    data = create_model(center, "deepseek-chat")
    response = center.client.delete(f"/api/ai/models/{data['id']}")
    assert response.status_code == 200
    assert response.json()["deleted"] == data["id"]
    with center.session() as db:
        assert db.scalars(select(AiModelConfig)).all() == []
        assert db.scalars(select(AiProviderConfig)).all() == []


def test_switching_primary_demotes_previous_one(center):
    first = create_model(center, "deepseek-chat", role="primary")
    second = create_model(center, "qwen-plus", role="backup", provider_key="qwen")
    updated = center.client.post(f"/api/ai/models/{second['id']}/role?role=primary").json()
    assert updated["role"] == "primary"
    with center.session() as db:
        rows = {row.id: row.role for row in db.scalars(select(AiModelConfig)).all()}
        assert rows[first["id"]] == "backup"
        assert rows[second["id"]] == "primary"


def test_catalog_lists_providers_without_forcing_a_brand(center):
    data = center.client.get("/api/ai/models/catalog").json()
    keys = {item["key"] for item in data["providers"]}
    assert {"deepseek", "qwen", "glm", "kimi", "minimax", "openai", "gemini", "anthropic", "groq", "openrouter", "custom"} <= keys
    assert "custom" in keys
    # 任务清单里的能力要求必须来自能力目录
    capability_keys = {item["key"] for item in data["capabilities"]}
    assert all(task["capability"] in capability_keys for task in catalog.TASKS)
    assert settings.APP_NAME


# ---------------- 协议转换（不联网，验证 Gemini / Anthropic 原生格式） ----------------
def test_gemini_adapter_converts_messages_and_tool_calls():
    adapter = adapters.GeminiAdapter()
    payload = adapter.build_chat_payload(
        "gemini-2.0-flash",
        [
            {"role": "system", "content": "你是 ERP 助手"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "这张单据是什么"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "find_product", "arguments": '{"sku":"A1"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": '{"name":"螺丝"}'},
        ],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "find_product",
                    "description": "查商品",
                    "parameters": {"type": "object", "properties": {"sku": {"type": "string"}}},
                },
            }
        ],
        tool_choice="auto",
        temperature=0.1,
        max_tokens=256,
        json_mode=False,
        stream=False,
    )
    assert payload["systemInstruction"]["parts"][0]["text"] == "你是 ERP 助手"
    assert payload["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "image/png"
    assert payload["contents"][1]["parts"][0]["functionCall"] == {
        "name": "find_product",
        "args": {"sku": "A1"},
    }
    # tool 消息要按函数名回填
    assert payload["contents"][2]["parts"][0]["functionResponse"]["name"] == "find_product"
    assert payload["tools"][0]["functionDeclarations"][0]["name"] == "find_product"

    reply = adapter.parse_chat(
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "已找到"},
                            {"functionCall": {"name": "find_product", "args": {"sku": "A1"}}},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 88, "candidatesTokenCount": 12},
        },
        200,
        "",
    )
    assert reply.ok and reply.content == "已找到"
    assert reply.tool_calls[0]["function"]["name"] == "find_product"
    assert reply.usage == {"input_tokens": 88, "output_tokens": 12}


def test_anthropic_adapter_converts_images_and_tool_results():
    adapter = adapters.AnthropicAdapter()
    payload = adapter.build_chat_payload(
        "claude-3-5-sonnet-20241022",
        [
            {"role": "system", "content": "系统提示"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看图"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,BBBB"}},
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "toolu_1",
                        "type": "function",
                        "function": {"name": "find_supplier", "arguments": '{"name":"甲公司"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "toolu_1", "content": "供应商ID=3"},
            {"role": "tool", "tool_call_id": "toolu_1", "content": "供应商ID=4"},
        ],
        tools=[
            {
                "type": "function",
                "function": {"name": "find_supplier", "description": "查供应商", "parameters": {"type": "object"}},
            }
        ],
        tool_choice="auto",
        temperature=0.1,
        max_tokens=0,
        json_mode=False,
        stream=False,
    )
    assert payload["system"] == "系统提示"
    assert payload["max_tokens"] == 1024  # 未指定时的兜底
    assert payload["messages"][0]["content"][1]["source"]["media_type"] == "image/jpeg"
    tool_use = payload["messages"][1]["content"][0]
    assert tool_use["type"] == "tool_use" and tool_use["input"] == {"name": "甲公司"}
    # 连续两条 tool 消息要合并进同一条 user 消息，避免破坏角色交替
    assert payload["messages"][2]["role"] == "user"
    assert len(payload["messages"][2]["content"]) == 2

    reply = adapter.parse_chat(
        {
            "content": [
                {"type": "text", "text": "找到了"},
                {"type": "tool_use", "id": "toolu_2", "name": "find_supplier", "input": {"name": "甲公司"}},
            ],
            "usage": {"input_tokens": 60, "output_tokens": 20},
            "stop_reason": "tool_use",
        },
        200,
        "",
    )
    assert reply.ok and reply.content == "找到了"
    assert json.loads(reply.tool_calls[0]["function"]["arguments"]) == {"name": "甲公司"}
    assert reply.usage == {"input_tokens": 60, "output_tokens": 20}


def test_http_errors_are_classified_for_fallback_decisions():
    adapter = adapters.OpenAICompatAdapter()
    cases = {
        401: "auth",
        402: "quota",
        404: "not_found",
        500: "server",
    }
    for status, expected in cases.items():
        reply = adapter.parse_chat({"error": {"message": "x"}}, status, "x")
        assert reply.ok is False and reply.error_kind == expected
    quota_429 = adapter.parse_chat(
        {"error": {"message": "insufficient quota"}},
        429,
        '{"error":{"message":"insufficient quota"}}',
    )
    assert quota_429.error_kind == "quota"
    rate_429 = adapter.parse_chat({"error": {"message": "too many requests"}}, 429, "too many")
    assert rate_429.error_kind == "rate_limit"
    # 服务类错误可切换、费用类错误不可切换
    assert "timeout" in adapters.SERVICE_ERRORS
    assert "quota" in adapters.BLOCKING_ERRORS
    assert adapters.SERVICE_ERRORS.isdisjoint(adapters.BLOCKING_ERRORS)
