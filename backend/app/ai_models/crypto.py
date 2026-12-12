"""API Key 加密存储与脱敏。

约束：
1. 数据库只保存密文，任何接口都不回传明文；
2. 不引入原生依赖（Windows 7 SP1 上装 cryptography 容易卡在 wheel / OpenSSL）；
   所以用标准库实现 HMAC-SHA256 计数器模式的流加密 + HMAC-SHA256 认证标签，
   等价于「加密后认证」结构，篡改任意一个字节都会解密失败；
3. 主密钥优先取环境变量 AI_KEY_SECRET，否则落在数据目录的 ai_keys/master.key
   （文件权限按当前用户收紧）。换掉主密钥等于换保险箱，旧密文会解密失败并
   被标记为「凭证不可用」，需要重新填写 Key。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path
from typing import Optional

from ..config import DATA_DIR

PREFIX = "v1."
NONCE_BYTES = 16
TAG_BYTES = 16
KEY_BYTES = 32
KEY_FILE = DATA_DIR / "ai_keys" / "master.key"

_cached_key: Optional[bytes] = None


class SecretDecryptError(ValueError):
    """密文损坏或主密钥已更换。"""


def _read_key_file(path: Path) -> Optional[bytes]:
    try:
        raw = path.read_bytes().strip()
    except OSError:
        return None
    if not raw:
        return None
    try:
        key = base64.urlsafe_b64decode(raw)
    except (ValueError, TypeError):
        return None
    return key if len(key) == KEY_BYTES else None


def _create_key_file(path: Path) -> bytes:
    key = secrets.token_bytes(KEY_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.urlsafe_b64encode(key))
    try:  # POSIX 收紧权限；Windows 上 chmod 语义有限，失败不影响加密本身
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    return key


def master_key() -> bytes:
    """取主密钥（进程内缓存）：环境变量优先，其次数据目录密钥文件，最后自动生成。"""
    global _cached_key
    if _cached_key is not None:
        return _cached_key
    env = (os.getenv("AI_KEY_SECRET") or "").strip()
    if env:
        _cached_key = hashlib.sha256(("ai-erp:" + env).encode("utf-8")).digest()
        return _cached_key
    key = _read_key_file(KEY_FILE)
    if key is None:
        key = _create_key_file(KEY_FILE)
    _cached_key = key
    return _cached_key


def reset_key_cache() -> None:
    """测试与「更换主密钥」后强制重新读取。"""
    global _cached_key
    _cached_key = None


def _subkeys(key: bytes):
    return (
        hmac.new(key, b"ai-erp/enc", hashlib.sha256).digest(),
        hmac.new(key, b"ai-erp/mac", hashlib.sha256).digest(),
    )


def _keystream(enc_key: bytes, nonce: bytes, size: int) -> bytes:
    chunks = []
    counter = 0
    while sum(len(chunk) for chunk in chunks) < size:
        chunks.append(
            hmac.new(enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        )
        counter += 1
    return b"".join(chunks)[:size]


def _xor(data: bytes, stream: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, stream))


def encrypt_secret(plain: str) -> str:
    """加密 API Key，返回可直接入库的字符串；空值返回空串。"""
    text = (plain or "").strip()
    if not text:
        return ""
    enc_key, mac_key = _subkeys(master_key())
    nonce = secrets.token_bytes(NONCE_BYTES)
    payload = text.encode("utf-8")
    cipher = _xor(payload, _keystream(enc_key, nonce, len(payload)))
    tag = hmac.new(mac_key, PREFIX.encode() + nonce + cipher, hashlib.sha256).digest()[:TAG_BYTES]
    return PREFIX + base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")


def decrypt_secret(token: str) -> str:
    """解密；密文损坏或主密钥更换时抛 SecretDecryptError，绝不返回半截明文。"""
    raw = (token or "").strip()
    if not raw:
        return ""
    if not raw.startswith(PREFIX):
        raise SecretDecryptError("凭证格式不受支持")
    try:
        blob = base64.urlsafe_b64decode(raw[len(PREFIX):].encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise SecretDecryptError("凭证格式损坏") from exc
    if len(blob) <= NONCE_BYTES + TAG_BYTES:
        raise SecretDecryptError("凭证内容不完整")
    nonce = blob[:NONCE_BYTES]
    tag = blob[NONCE_BYTES:NONCE_BYTES + TAG_BYTES]
    cipher = blob[NONCE_BYTES + TAG_BYTES:]
    enc_key, mac_key = _subkeys(master_key())
    expected = hmac.new(
        mac_key, PREFIX.encode() + nonce + cipher, hashlib.sha256
    ).digest()[:TAG_BYTES]
    if not hmac.compare_digest(tag, expected):
        raise SecretDecryptError("凭证校验失败（主密钥可能已更换）")
    return _xor(cipher, _keystream(enc_key, nonce, len(cipher))).decode("utf-8", "replace")


def mask_secret(plain: str) -> str:
    """给界面用的脱敏展示：只保留末 4 位，长度不足时全部打码。"""
    text = (plain or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "****"
    return "****" + text[-4:]


def fingerprint(plain: str) -> str:
    """审计用的短指纹：能证明「换了 Key」，但无法还原 Key。"""
    return hashlib.sha256(("fp:" + (plain or "")).encode("utf-8")).hexdigest()[:12]
