"""配置管理的连接边界。凭据仅能用于签发时绑定的供应商和地址。"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket

import aiosqlite
import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.config import GatewayConfig, ProviderConfig
from app.core.errors import GatewayError, UpstreamError


class ProviderPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    enabled: bool
    timeout_seconds: float = Field(gt=0)
    connect_timeout_seconds: float = Field(gt=0)
    base_url: str = ""
    credential: str = Field(default="deployment", pattern=r"^(deployment|none|replace|v[1-9][0-9]{0,17})$")


def cipher() -> Fernet:
    try:
        return Fernet(os.environ.get("GATEWAY_MASTER_KEY", "").encode())
    except ValueError as exc:
        raise GatewayError("请配置有效的 GATEWAY_MASTER_KEY 后重启网关", status_code=503) from exc


def check_url(url: str, trusted: bool) -> httpx.URL:
    try:
        parsed = httpx.URL(url)
    except (ValueError, httpx.InvalidURL) as exc:
        raise GatewayError("供应商地址格式错误", status_code=422) from exc
    if (
        not parsed.host
        or parsed.userinfo
        or "?" in url
        or "#" in url
        or "\\" in url
        or parsed.scheme not in ("http", "https")
    ):
        raise GatewayError("请填写不含凭据、查询参数或片段的服务地址", status_code=422)
    if not trusted:
        if parsed.scheme != "https" or parsed.host.lower().rstrip(".") == "localhost":
            raise GatewayError("控制台新增地址仅允许公网 HTTPS，内网地址请通过部署文件配置", status_code=422)
        try:
            address = ipaddress.ip_address(parsed.host)
        except ValueError:
            pass
        else:
            if not address.is_global or address.is_multicast:
                raise GatewayError("不允许访问非公网地址", status_code=422)
    return parsed


async def resolve_provider(
    db: aiosqlite.Connection,
    base: GatewayConfig,
    name: str,
    p: ProviderPolicy,
    secret: SecretStr | None = None,
    version: int | None = None,
    validate_only: bool = False,
) -> ProviderConfig:
    original = base.providers.get(name)
    url = p.base_url.rstrip("/")
    trusted = original is not None and original.base_url == url
    # 仅离线迁移签发的凭据可恢复部署文件中受信任的内网地址。
    if not p.credential.startswith("v"):
        check_url(url, trusted)
    if not name.strip() or name.strip() != name or "::" in name or "/" in name or len(name) > 128:
        raise GatewayError("供应商名称无效", status_code=422)
    params = p.model_dump(exclude={"credential", "base_url"})
    if p.credential == "deployment":
        if not trusted or original is None:
            raise GatewayError("地址已改变，须重新输入凭据或选择无密钥", status_code=422)
        return original.model_copy(update=params)
    key = ""
    headers = {}
    if p.credential == "replace":
        vault = cipher()
        if not validate_only:
            key = secret.get_secret_value().strip() if secret else ""
            if not key or not key.isascii() or not key.isprintable():
                raise GatewayError("请输入有效的供应商密钥", status_code=422)
            if version is not None:
                encrypted = vault.encrypt(json.dumps([version, name, url, key]).encode())
                await db.execute("INSERT INTO provider_credentials VALUES(?,?,?)", (version, name, encrypted))
                p.credential = f"v{version}"
    elif p.credential != "none":
        ref = int(p.credential[1:])
        row = await (
            await db.execute(
                "SELECT encrypted FROM provider_credentials WHERE version=? AND provider=?", (ref, name)
            )
        ).fetchone()
        if not row:
            raise GatewayError("凭据引用不可用，请重新填写", status_code=422)
        try:
            v, n, u, key, *deployment = json.loads(cipher().decrypt(row[0]))
        except InvalidToken as exc:
            raise GatewayError("供应商凭据解密失败，请核对主密钥", status_code=503) from exc
        if (v, n, u) != (ref, name, url):
            raise GatewayError("凭据与供应商地址不匹配，请重新填写", status_code=422)
        if deployment:
            headers = deployment[0]["headers"]
            trusted = deployment[0]["trusted"]
        check_url(url, trusted)
    return ProviderConfig(
        base_url=url, api_key=SecretStr(key), extra_headers=headers, public_only=not trusted, **params
    )


async def destination(p: ProviderConfig, path: str) -> tuple[str, dict[str, str], dict]:
    # 兼容供应商地址已经带有 /v1 的情况。
    url = p.base_url + (path[3:] if p.base_url.endswith("/v1") and path.startswith("/v1/") else path)
    if not p.public_only:
        return url, {}, {}
    # 直接连接本次检查过的公网 IP，同时保留原始 Host 和 TLS 服务器名，避免再次解析。
    parsed = check_url(url, False)
    try:
        infos = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(parsed.host, parsed.port or 443, type=socket.SOCK_STREAM),
            p.connect_timeout_seconds,
        )
    except (OSError, asyncio.TimeoutError) as exc:
        raise UpstreamError("供应商域名解析失败", reason="network", retryable=True) from exc
    addresses = [ipaddress.ip_address(str(i[4][0])) for i in infos]
    if not addresses or any(not a.is_global or a.is_multicast for a in addresses):
        raise GatewayError("不允许访问非公网地址", status_code=422)
    return (
        str(parsed.copy_with(host=str(addresses[0]))),
        {"Host": parsed.netloc.decode(), "Connection": "close"},
        {"sni_hostname": parsed.raw_host.decode()},
    )
