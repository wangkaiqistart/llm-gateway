# Contract: /admin/session 会话端点

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-001~008 | 实体见 data-model.md §1

用量数据契约**不复制**：`/admin/usage` 与 `/admin/usage/summary` 的形状以 `specs/001-observability-usage-analytics/contracts/usage-api.md` 为单一真源，前端 types/usage.ts 对照该文档实现。

## 端点 1：登录（创建会话）

```
POST /admin/session
Content-Type: application/json

{ "key": "<管理密钥明文>" }
```

| 属性 | 值 |
|---|---|
| 限速 | 按「来源 IP 指纹」独立令牌桶（`console.login_rate_per_minute`，默认 5 次/分钟）；超限 429，错误体 `code=rate_limit_exceeded`（复用既有业务限流的通用错误码，不给登录单造一个码——契约 VII） |
| 密钥校验 | 与既有 `authenticate_admin` 同一套 `admin_api_keys` 常数时间比对 |
| 成功响应 | `200`，体见下；`Set-Cookie: gw_admin_session=<token>; HttpOnly; SameSite=Strict; Path=/; Max-Age=<ttl>` |
| 密钥错误 | `401`，OpenAI 风格错误体，`code=invalid_admin_api_key`（与既有管理鉴权同文案——前端与登录原型已按此文案实现） |
| 请求体非法（缺 key/非字符串） | `422`，OpenAI 风格错误体（网关统一 handler） |
| 开发模式（admin_api_keys 为空且非 production） | `200` 直接签发会话（身份指纹取来源 IP），与网关侧「空 Key=开发模式」语义一致 |
| 日志 | 只记来源指纹与结果码；请求体（含密钥）在任何日志路径零出现 |

成功响应体：

```jsonc
{
  "name": "管理员",          // 单角色固定文案（多管理员命名属 M5+）
  "role": "admin",
  "fingerprint": "a1b2c3d4e5f60718",   // 登录密钥的 SHA-256 前 16 位
  "expires_at": "2026-12-21T12:00:00+00:00"   // ISO 8601 UTC
}
```

## 端点 2：探活（whoami）

```
GET /admin/session
```

| 属性 | 值 |
|---|---|
| 鉴权 | 仅凭 Cookie `gw_admin_session`（本端点不接受 header——它回答的就是"这个 Cookie 还有效吗"） |
| 成功响应 | `200`，体同端点 1 成功响应（`expires_at` 为剩余有效期，不续期） |
| 无会话/已过期/已注销 | `401`，`code=session_invalid` |

## 端点 3：登出（销毁会话）

```
DELETE /admin/session
```

| 属性 | 值 |
|---|---|
| 鉴权 | Cookie（同端点 2）；幂等——无效 Cookie 也返回 204（登出不该因会话已死而报错） |
| 成功响应 | `204 No Content`；`Set-Cookie: gw_admin_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0` |

## 鉴权交互：双通道并存（FR-005）

`authenticate_admin`（既有依赖，所有 `/admin/*` 接口共用）的取值顺序：

```text
1. Authorization: Bearer <key>   → 既有常数时间比对（脚本/监控通道，零破坏）
2. x-api-key: <key>              → 同上
3. Cookie gw_admin_session       → AdminSessionStore.validate(token)：
                                     命中且未过期 → 通过（返回该会话的 fingerprint）
                                     否则 → 401（原有行为不变）
```

**边界行为**：

- header 与 Cookie 同时携带且 header 有效：以 header 为准（顺序即语义）。
- 会话校验通过不续期（固定 TTL，到期重新登录——简单性优先，滑动续期属后续演进）。
- `POST /admin/session` 自身**不挂** authenticate_admin 依赖（它就是认证入口），但受独立限速保护。
- 生产环境未配置 admin_api_keys：沿用既有 503 拒绝（FR-008），不因登录体系改变。

## 前端消费约定（实现约束，非契约本体）

- 所有请求 `credentials: 'include'`（同源 + dev proxy 下 Cookie 自动往返）。
- 401 全局拦截：非 session 端点的 401 → 清缓存回登录页；`POST /admin/session` 的 401 视为"密钥错误"正常分支，不触发拦截（FR-011）。
- Cookie 名 `gw_admin_session` 是前后端共享常量（探活/登出仅凭 Cookie，前端无需读值——HttpOnly 也读不到）。
