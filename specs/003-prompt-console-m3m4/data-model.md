# Data Model: Prompt 管理补全与控制台 M3+M4

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-001~003（归档/激活）、FR-010（脱敏）、FR-012~015（托管）

## 1. prompts 表变更（迁移 v2）

| 列 | 类型 | 默认 | 说明 |
|---|---|---|---|
| archived | INTEGER NOT NULL | 0 | 模板级归档标记：1 = 已归档（全版本生效）。**模板级而非版本级**——归档语义是"整个模板下线"，单版本的下线等价于激活别的版本 |

**迁移 v2**：`ALTER TABLE prompts ADD COLUMN archived INTEGER NOT NULL DEFAULT 0`。存量库（v1）推进到 v2 时全部行为默认值（未归档），零数据变更；SQLite 的 ADD COLUMN 带常量默认值对已有行回填默认值，无需数据迁移步骤。

**不变量**：
- 归档不删行：usage_events.prompt_id/prompt_version 的关联 100% 保留（FR-002）
- 同一 id 同一时刻至多一个 is_active=1（既有约束，激活端点在事务内维护）
- 归档后：create_version 拒绝 / list 隐藏 / get 与 render 按 ID 可查（R-2 语义表）

### 状态机（模板级）

```text
活跃（archived=0）──archive──► 已归档（archived=1）   [不可逆；恢复 = 新建同内容模板]
     ▲
     └── activate(version) 切换 is_active（版本级操作，不改变 archived）
```

## 2. SanitizedConfig（响应投影，不落库）

| 字段 | 类型 | 脱敏规则 |
|---|---|---|
| service_name / environment | str | 原样 |
| api_key_count / admin_api_key_count | int | 列表只暴露数量，**不暴露任何密钥形态** |
| providers | dict[name → {base_url, enabled, timeout_seconds, api_key_masked}] | api_key_masked = 空串（未配置）或 `***` + 尾 4 位；SecretStr 明文零出现 |
| models | dict[alias → {strategy, routes[]}] | 与 /admin/routes 的 models 段同形（复用类型） |
| pricing | dict[model → {input_per_million, output_per_million}] | 原样（非敏感） |
| rate_limit / retry / circuit_breaker / retention / console | 摘要 | 原样（非敏感运行参数） |

**白名单原则**（R-4）：响应模型显式声明全部字段——新增配置字段默认不进响应，防意外泄漏。

## 3. 前端新增数据流

### 3.1 Playground 对话流（SSE）

```text
输入：{ messages: [{role, content}...], model: 别名, temperature?, gateway_prompt? }
发送：POST /v1/chat/completions（stream: true，Authorization: Bearer <会话内存中的业务密钥>）
消费：lib/sse.ts 逐帧解析 → onDelta(text) 增量渲染 → onDone(usage, 路由结果) 收尾卡片
路由结果来源：响应头 X-Request-ID + 完成后 GET /admin/usage?limit=1（admin 会话）匹配该请求
```

### 3.2 模型对比（三路并行）

```text
Promise.allSettled([chat(target1), chat(target2), chat(target3)])——各自独立的非流式调用
（对比场景不需要流式；非流式响应自带 usage 与模型字段，成本由前端按 pricing 计算）
每路结果独立卡片：{content?, error?, latency, usage, model}
```

### 3.3 密钥（Playground Key）

`sessionStorage['gw-playground-key']`——标签页会话生命周期；任何日志/网络请求 URL 中不出现（只进 Authorization header）。

## 4. 验证规则汇总

| 规则 | 来源 |
|---|---|
| 激活不存在版本 → 404 prompt_not_found | FR-001 |
| 重复激活同一版本 → 幂等 200 | FR-001 |
| create_version 对 archived=1 → 422 prompt_archived | FR-003 |
| 请求引用归档模板 → 404，message 含 "archived" 与模板 ID | FR-003 / SC-007 |
| config 响应明文密钥零命中（密钥字面量检索） | FR-010 / SC-003 |
| 归档模板历史用量关联 100% 可读 | FR-002 / SC-002 |
| SPA 回退仅限 /console 前缀非文件路径 | FR-012 |
| enabled=false 或产物缺失 → /console 404 + 启动告警，API 不受影响 | FR-013 / SC-008 |
