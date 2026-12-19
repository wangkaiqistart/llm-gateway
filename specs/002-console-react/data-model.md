# Data Model: 控制台 React 前端（M1+M2）

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-001~004、FR-013~018 | 后端持久化仅新增会话（内存，不落库）

## 1. 后端实体

### 1.1 管理会话（AdminSession）—— 内存实体，不落库

| 字段 | 类型 | 说明 |
|---|---|---|
| token | str | 会话令牌，`secrets.token_urlsafe(32)` 生成（43 字符 URL-safe）；**只存在于 Cookie 与内存 dict 的键**，不出现在任何响应体/日志 |
| fingerprint | str | 登录密钥的 SHA-256 前 16 位指纹（复用 `key_fingerprint`）——会话与密钥的关联仅到此为止，不存明文 |
| expires_at | float | 过期时间戳（`time.time() + ttl`）；TTL 来自配置，默认 86400s |

**状态机**：

```text
(无) ──登录成功──► 活跃 ──探活通过──► 活跃（每次管理请求顺带校验）
                     │
                     ├─登出(DELETE) ──► 销毁（dict 移除 + Cookie 清除）
                     ├─过期（now > expires_at，惰性发现）──► 销毁
                     └─进程重启 ──► 全部销毁（内存态边界，spec Assumptions 登记）
```

**存储结构**：`AdminSessionStore._sessions: dict[str, tuple[str, float]]`（token → (fingerprint, expires_at)）。惰性清扫：validate 命中过期项时移除；顺带在每次登录成功后扫一遍全表过期项（O(n)，n = 会话数，管理员量级个位数十位，可忽略）。

### 1.2 配置扩展（ConsoleConfig，gateway.yaml `console:` 段）

| 字段 | 类型 | 默认 | 约束 |
|---|---|---|---|
| session_ttl_seconds | int | 86400 | ge=60（启动校验 fail-fast） |
| login_rate_per_minute | int | 5 | ge=1；同时作为登录令牌桶的 requests_per_minute 与 burst（允许 N 次瞬时突发后进入分钟速率，复用 RateLimitConfig 构造） |

`extra="forbid"`。**注**：`enabled` 开关（SPA 挂载）属 M4，本期该段只承载上述两个字段——为 M4 预留配置位但不提前实现挂载（宪法 VII）。

## 2. 后端 API 新增载荷（响应体形状详见 contracts/session-api.md）

无新表、无新列。会话端点的请求/响应体是一次性载荷（登录请求体 `{key}` 用后即弃，不持久化）。

## 3. 前端数据视图（纯客户端计算，不落库）

### 3.1 流向图视图（SankeyView）

由三次聚合查询在客户端拼装（spec Key Entity「流向图数据视图」）：

```text
输入：summary(group_by=caller)   → 左列节点（调用方指纹 + requests）
     summary(group_by=model)    → 右…中列节点（模型别名 + requests）
     summary(group_by=provider) → 右列节点（供应商 + requests）
     recent(limit=1000)         → 边的权重来源（逐行归组计数）
输出：nodes: [{column: 0|1|2, key, label, requests}]
     flows:  [{from, to, requests}]  // from/to 为节点 key
```

边的权重计算：对 recent 行按 (api_key_hash, requested_model) 与 (requested_model, provider) 二元组计数。**已知近似**：recent 上限 1000 行，超出时流向带是采样比例而非精确值（与 R-11 趋势图同一精度边界，README 登记）。provider 为 NULL 的失败行不进第二段边（计入 unattributed，UI 提示角标）。

### 3.2 趋势分桶（TrendBuckets）

```text
输入：recent(limit=1000, since, until) + 周期 P ∈ {24h, 7d, 30d}
桶粒度：P=24h → 1 小时/桶（24 桶）；P=7d → 6 小时/桶（28 桶）；P=30d → 1 天/桶（30 桶）
输出：[{ts: 桶起始 ISO 时间, requests: n, tokens: n, cost_usd: n}]
空桶补零（spec Edge Case：稀疏桶显示 0 而非断线）
```

### 3.3 会话状态（前端）

```text
SessionInfo = { name: "管理员", role: "admin", fingerprint, expires_at }
```

`name`/`role` 本期固定值（单角色假设，spec Assumptions）；存储于 Query 缓存（key=['session']），登出 `qc.clear()`。**不写 localStorage/sessionStorage**（Cookie 是唯一凭证，FR-012 缓存清空即数据清空）。

## 4. 实体验证规则汇总（对照 FR）

| 规则 | 来源 |
|---|---|
| 会话令牌 43 字符 URL-safe base64，仅 Cookie 传输 | FR-001 / R-6 |
| Cookie：HttpOnly + SameSite=Strict + Path=/ + Max-Age=TTL | FR-001 / R-7 |
| TTL 与登录限速配置非法值启动拒绝 | FR（宪法 III fail-fast） |
| 登录请求体中密钥不落日志、不进任何持久层 | FR-007 / 宪法 V |
| 惰性过期：validate 时发现过期立即移除并 401 | FR-002 |
| 概览/日志/用量页禁止写死演示数据（mock 层仅 DEV 构建） | FR-013 / FR-021 |
