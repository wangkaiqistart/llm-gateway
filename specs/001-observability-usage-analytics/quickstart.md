# Quickstart: 网关可观测性与用量分析验证指南

**Phase 1 输出** | 2026-12-20 | 端到端验证场景，证明特性可用
| 契约引用：[metrics-api.md](contracts/metrics-api.md) · [usage-api.md](contracts/usage-api.md)

## 前置条件

```bash
uv sync --extra dev
cp gateway.example.yaml gateway.yaml   # 已有则跳过
```

本指南的验证全部可用 `uv run pytest` 的零网络测试复现（宪法 VI）；下面的 curl 演示用于人工确认真实运行形态。

## 场景 1：指标端点随请求更新

```bash
# 终端 1：启动网关
GATEWAY_CONFIG=gateway.yaml uv run uvicorn app.main:app --port 8000

# 终端 2：发几条请求（成功、失败、流式各至少一条）
curl -s http://localhost:8000/v1/chat/completions -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{"model":"smart","messages":[{"role":"user","content":"hi"}]}'

curl -s http://localhost:8000/v1/chat/completions -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{"model":"不存在的别名","messages":[{"role":"user","content":"hi"}]}'   # 404

curl -N http://localhost:8000/v1/chat/completions -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{"model":"smart","stream":true,"messages":[{"role":"user","content":"hi"}]}'

# 抓取指标
curl -s http://localhost:8000/metrics
```

**预期**（对照 [metrics-api.md](contracts/metrics-api.md) 指标清单）：
- `gateway_requests_total{...,status="success"}` ≥ 2（含流式成功）
- `gateway_requests_total{...,status="error"}` ≥ 1
- `gateway_request_duration_ms_count` 与请求数一致
- `gateway_ttft_ms_count` ≥ 1（流式请求计入）
- 文本可被 `promtool check metrics` 校验通过（可选）

## 场景 2：访问日志字段完整且无噪音

```bash
# 触发一条业务请求 + 多次健康检查
curl -s http://localhost:8000/v1/models -H "Authorization: Bearer <key>" > /dev/null
for i in 1 2 3; do curl -s http://localhost:8000/healthz > /dev/null; done

# 查看终端 1 的日志输出
```

**预期**：
- 业务请求产生一行 `access request_id=req_xxx identity=<16位指纹> model=smart path=/v1/chat/completions status=200 duration_ms=...`
- healthz 的 3 次访问**零日志输出**
- `grep <明文key> 日志` 零命中；指纹与 `sha256(key) 前 16 位` 一致

## 场景 3：聚合端点数值正确

```bash
# 灌入已知数据后查询（用管理 key）
curl -s "http://localhost:8000/admin/usage/summary?group_by=model&since=2026-12-20T00:00:00Z" \
  -H "Authorization: Bearer <admin-key>"
```

**预期**：
- 每组含 requests/success/error/cancelled/error_rate/tokens/cost_usd/latency_ms{p50,p95,p99}/ttft_ms
- 手工核对：Σ groups[].requests = `/admin/usage?since=同值` 返回的行数
- `group_by=caller` 与 `group_by=model` 的 Σ requests 相等
- 不带 admin key → 401；`group_by=非法值` → 422

## 场景 4：保留清理生效

```bash
# 测试中复现（真实等待 1 小时不现实）：
# make_config(database, retention={"usage_retention_days": 1, "cleanup_interval_seconds": 0.1})
# 灌入 created_at 为 3 天前的记录 → 一个周期后 recent() 查不到，保留期内记录完好
```

**预期**：过期行消失、保留期内行完好；期间业务请求零失败；进程退出无悬挂任务报错。

## 场景 5：老库无损迁移

```bash
# 测试中复现：
# 1) 全新 tmp_path 启动 → 表结构完整，schema_version.version = 最新
# 2) 手工按旧结构建库 + 插入数据（或用旧版代码跑出的库文件）→ 启动 → 数据 100% 可查
# 3) 手工把 schema_version.version 改成 999 → 启动 → 明确报错拒绝启动
```

**预期**：见 spec User Story 5 的 4 个验收场景。

## 自动化验证入口

```bash
uv run pytest tests/test_observability.py tests/test_migration.py -q   # 本特性
uv run pytest -q          # 全量（覆盖率门禁 ≥85% 保持）
uv run ruff check . && uv run pyright
```

## 文档同步检查（FR-023 / SC-008）

交付时确认 README 与 CLAUDE.md 已更新：
- 新端点用法（/metrics、/admin/usage/summary、since/until 参数）
- 新配置段（metrics / retention）及默认值
- 「当前边界」：移除"指标、日志"待办；新增"指标为 Prometheus 协议子集""清理不缩小文件体积（SQLite 特性）""多副本指标各实例独立"三条边界
