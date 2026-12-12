"""自定义 Base URL 的 SSRF 防护。

客户端可以填写任意 Base URL，服务端就会向这个地址发请求，等于把「让服务器访问
任意地址」的能力交给了前台，必须逐项拦：协议、端口、账号密码、回环/内网/链路本地/
云元数据地址、DNS 解析结果。

流程：
1. 保存配置时校验（validate_base_url）；
2. 每次真正发请求前再校验一次并重新解析 DNS（guard_request_target），
   降低 DNS Rebinding 的可用窗口；
3. 请求端关闭重定向跟随，避免 302 把请求带去内网。
"""
from __future__ import annotations

import ipaddress
import os
import socket
from typing import List
from urllib.parse import urlsplit

DEFAULT_HTTPS_PORTS = {443}
DEFAULT_HTTP_PORTS = {80}

# 云厂商元数据地址：即使被判定为「公网」也必须拦
_METADATA_IPS = {
    "169.254.169.254",  # AWS / Azure / GCP / 阿里云
    "100.100.100.200",  # 阿里云
    "fd00:ec2::254",    # AWS IPv6
}
_METADATA_HOSTS = {
    "metadata",
    "metadata.google.internal",
    "metadata.tencentyun.com",
    "instance-data",
}

# 允许被替换的解析器：测试不需要真的访问 DNS，生产也可以换成企业自建解析
_resolver = socket.getaddrinfo


class UrlRejected(ValueError):
    """地址不安全：code 供程序判断，message 是给用户看的中文原因。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _allow_private() -> bool:
    """受控本地部署（如自建 Ollama）才允许私网地址，默认关闭。"""
    return (os.getenv("AI_ALLOW_PRIVATE_ENDPOINTS") or "").strip() in ("1", "true", "True", "yes")


def _allowed_ports(scheme: str) -> set:
    base = set(DEFAULT_HTTPS_PORTS if scheme == "https" else DEFAULT_HTTP_PORTS)
    extra = (os.getenv("AI_ALLOWED_PORTS") or "").strip()
    if extra:
        for piece in extra.split(","):
            piece = piece.strip()
            if piece.isdigit():
                base.add(int(piece))
    return base


def resolve_host(host: str, port: int) -> List[str]:
    """解析域名到全部 IP；解析失败按不安全处理（无法证明它是公网地址）。"""
    try:
        infos = _resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise UrlRejected("dns_failed", f"域名无法解析：{host}（{exc}）") from exc
    addresses = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise UrlRejected("dns_failed", f"域名无法解析：{host}")
    return addresses


def _check_ip(address: str, host: str) -> None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError as exc:
        raise UrlRejected("bad_address", f"无法识别的地址：{address}") from exc
    if str(ip) in _METADATA_IPS:
        raise UrlRejected("metadata", "禁止访问云服务器元数据地址")
    if _allow_private():
        return
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or not ip.is_global
    ):
        raise UrlRejected(
            "private_address",
            f"禁止访问内网或本机地址（{host} → {address}）；如确属自建模型服务，"
            "请在服务器环境变量设置 AI_ALLOW_PRIVATE_ENDPOINTS=1",
        )


def validate_base_url(raw: str, *, trusted: bool = False, resolve: bool = True) -> str:
    """校验并规范化 Base URL，返回去掉末尾斜杠的地址。

    trusted=True 用于内置服务商目录（域名固定、不使用用户输入），跳过 DNS 解析，
    避免离线环境保存配置时因解析失败被误拦；其余校验一视同仁。
    """
    text = (raw or "").strip()
    if not text:
        raise UrlRejected("empty", "Base URL 不能为空")
    if len(text) > 300:
        raise UrlRejected("too_long", "Base URL 超过 300 个字符")
    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise UrlRejected("bad_url", f"Base URL 格式不合法：{text}") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        raise UrlRejected("bad_scheme", "Base URL 必须以 https:// 开头")
    if scheme == "http" and not _allow_private():
        raise UrlRejected(
            "insecure",
            "Base URL 必须使用 HTTPS；如确属受控本地部署，请设置 AI_ALLOW_PRIVATE_ENDPOINTS=1",
        )
    if parsed.username or parsed.password:
        raise UrlRejected("userinfo", "Base URL 不允许携带账号密码")
    if parsed.fragment or parsed.query:
        raise UrlRejected("query", "Base URL 不允许携带查询串或锚点")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UrlRejected("no_host", "Base URL 缺少域名")
    if host in _METADATA_HOSTS or host.endswith(".internal") or host.endswith(".local"):
        raise UrlRejected("metadata", f"禁止访问内网域名：{host}")
    if host in ("localhost", "localhost.localdomain"):
        raise UrlRejected("localhost", "禁止访问 localhost")

    try:
        port = parsed.port
    except ValueError as exc:
        raise UrlRejected("bad_port", f"端口不合法：{parsed.port}") from exc
    port = port or (443 if scheme == "https" else 80)
    if port not in _allowed_ports(scheme):
        raise UrlRejected(
            "bad_port",
            f"端口 {port} 不在允许范围内（HTTPS 默认只允许 443，可用 AI_ALLOWED_PORTS 扩展）",
        )

    # IP 字面量直接判断；域名解析出多个 IP 时要求全部是公网地址
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _check_ip(str(literal), host)
    elif resolve and not trusted:
        for address in resolve_host(host, port):
            _check_ip(address, host)

    if parsed.path in ("", "/"):
        path = ""
    else:
        path = parsed.path.rstrip("/")
        if ".." in path:
            raise UrlRejected("bad_path", "Base URL 路径不允许包含 ..")

    netloc = parsed.netloc
    return f"{scheme}://{netloc}{path}"


def guard_request_target(url: str) -> str:
    """发请求前的复检：重新校验格式与 DNS 解析结果，防止保存后才改解析。"""
    return validate_base_url(url, trusted=False, resolve=True)


def summarize_rejection(exc: UrlRejected) -> dict:
    """统一成接口可返回的结构。"""
    return {"ok": False, "code": exc.code, "message": exc.message}
