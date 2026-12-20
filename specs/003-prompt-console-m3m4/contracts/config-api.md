# Contract: /admin/config 只读配置端点

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-010 / SC-003 | 脱敏规则见 data-model.md §2

## 端点定义

```
GET /admin/config
```

| 属性 | 值 |
|---|---|
| 鉴权 | AdminIdentity（header Bearer / x-api-key 与会话 Cookie 双通道，与既有 /admin/* 一致） |
| 成功响应 | `200`，体见下 |
| 缓存 | 无缓存（每次反映当前进程内配置快照） |

## 响应形状（白名单——未列出的配置字段一律不出现）

```jsonc
{
  "service_name": "llm-gateway",
  "environment": "development",
  "api_key_count": 2,               // 数量，绝不暴露密钥形态
  "admin_api_key_count": 1,
  "providers": {
    "openai": {
      "base_url": "https://api.openai.com/v1",
      "enabled": true,
      "timeout_seconds": 120,
      "api_key_masked": "***4f2a"   // 空配置时为 ""；有值时 *** + 尾 4 位
    }
  },
  "models": {                        // 与 /admin/routes 的 models 段同形
    "smart": { "strategy": "priority", "routes": [{"provider": "openai", "model": "gpt-4o", "weight": 1, "api": "chat"}] }
  },
  "pricing": { "gpt-4o": { "input_per_million": 2.5, "output_per_million": 10.0 } },
  "rate_limit": { "enabled": true, "requests_per_minute": 60, "burst": 10 },
  "retry": { "max_attempts_per_route": 2 },
  "circuit_breaker": { "failure_threshold": 5, "cooldown_seconds": 30 },
  "retention": { "usage_retention_days": 90, "checkpoint_retention_hours": 24 },
  "console": { "enabled": true, "session_ttl_seconds": 86400, "login_rate_per_minute": 5 },
  "metrics": { "enabled": true, "auth_required": false }
}
```

## 安全断言（验收硬标准，SC-003）

- 响应全文以任何已配置密钥的明文字面量检索 **零命中**（测试里注入已知密钥值断言）
- SecretStr 字段（api_keys / admin_api_keys / providers.*.api_key / upstream api_key）**不出现**任何原值、Base64 变体或前缀片段（尾 4 位除外——尾缀风险可接受且业界惯例）
- 白名单模型：新增配置字段默认不进响应（响应模型显式声明，漏配 = 不暴露而非全暴露）

## 与 /admin/routes 的关系

`models` 段与 /admin/routes 完全同形——前端可复用同一类型；/admin/routes 额外含实时 circuits 状态，/admin/config 是纯配置快照（spec Assumptions：不反映运行时可变状态）。

## 前端消费

供应商页 / 模型列表页 / 系统设置页的只读数据源；页面统一展示「配置来自 gateway.yaml，修改需编辑并重启」标注（FR-011）。
