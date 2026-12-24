# TODO：待完善事项清单

> 基于 2026-12-20 对仓库的差距分析整理。完成一项就勾掉一项；
> 优先级按梯队排列，同一梯队内可并行。宪法约束见 `.specify/memory/constitution.md`，
> 新能力落地时需同步更新 README「当前边界」章节（宪法原则 VII）。

## 现状基线

第一阶段核心目标已完成并通过 CI 门禁（ruff / pyright / pytest 覆盖率 ≥ 85%）：

- OpenAI 兼容接口（chat / responses / models，含 SSE 流式）
- 模型别名路由（priority / weighted_round_robin / `别名::供应商::模型` 锁定）
- 可靠性（重试+指数退避、fallback、熔断、令牌桶限流）
- 结构化输出校验与自动修复
- Prompt 模板版本管理与注入
- 用量记账（23 列账本、成本计算、TTFT、流式检查点）
- 鉴权（SHA-256 指纹、admin 独立 Key）
- Docker + compose + CI

---

## 第一梯队：补全现有承诺，价值最高

> ✅ **第一梯队已全部完成**（2026-12-20，spec `specs/001-observability-usage-analytics/`）：
> /metrics 指标端点（13 个指标族）、访问日志中间件、用量聚合端点（含时间过滤与分位数）、
> 数据保留清理、schema 版本化迁移。索引（provider/caller + created_at 组合索引）已随迁移 v1 交付。

### 1. 可观测性（上生产的前提）

- [x] `GET /metrics` Prometheus 格式指标端点
- [x] 访问日志中间件

### 2. 用量聚合统计 API

- [x] 时间范围过滤（`since` / `until` 查询参数）
- [x] 分组聚合端点（`GET /admin/usage/summary`）
- [x] 为聚合查询补索引
- [x] 端到端测试（含 10 万行性能冒烟）

### 3. 数据保留与清理

- [x] 配置项（`retention` 段）
- [x] 后台定时清理任务
- [x] README「当前边界」同步登记

### 4. SQLite schema 迁移机制

- [x] `schema_version` 表 + 线性迁移执行器（`app/core/migration.py`）

---

## 第二梯队：控制台闭环 + Prompt 管理

### 5. 控制台接入真实 API

> ✅ **M1+M2 已完成**（2026-12-20，spec `specs/002-console-react/`）：
> React 版控制台（`console/`，Vite+TS+Router+Query）+ `/admin/session` 会话登录
> （HttpOnly Cookie / 双通道 / 登录限速）+ 运行概览（桑基图/趋势图/健康度）、
> 调用日志（筛选/详情抽屉/CSV）、用量与成本（聚合/成本表/排条）三个真数据页。
> 其余 8 页占位（诚实标注依赖）。部署形态为开发联调；静态托管与镜像整合属 M4。

- [x] CORS 配置（采用同源方案：Vite dev proxy 联调，生产 SPA 挂载属 M4）
- [x] 优先接入：`/admin/usage`（原始 + 聚合）、`/admin/routes`
- [x] 运行概览 / 趋势图 / 流向图改读真实聚合数据
- [x] M5 应用授权、密钥生命周期和用量关联
- [x] M6.1 供应商增删改查、凭据加密、连接测试
- [x] M6.2 独立模型目录、自动发现与批量导入、价格配置
- [x] M6.3 可视化路由、默认模型、拖拽排序、权重配置
- [x] M6.4 配置初始化、版本发布与回滚、导入导出
- [x] M6.5 模型能力标签与参数兼容性校验
- [x] M6.6 单个与批量模型测试、响应耗时及失败原因
- [x] M6.7 定向调试、编辑、启停与默认模型快捷操作
- [x] M6.8 未定价提醒、筛选与批量设置独立价格
- [x] M6.9 最近实际命中与故障切换轨迹
- [x] M6.10 标签页草稿保存、恢复和发布时校验
- [x] M6.11.1 迁移供应商凭据和历史版本引用
- [x] M6.11.2 YAML 可省略供应商和路由
- [x] M6.11.3 空库通过控制台初始化
- [x] M6.11.4 应用统一管理业务密钥，拒绝匿名推理
- [x] M6.11.5 精简启动配置和示例
- [x] 控制台 README 的「后续接入」章节同步更新

### 6. Prompt 管理缺口

> ✅ **已完成**（2026-12-20，spec `specs/003-prompt-console-m3m4/`）：
> 激活历史版本端点（幂等）+ 归档端点（软删除，关联保留，归档即冻结）+
> 8 例端到端测试；控制台 Prompt 页全功能接入。

- [x] 激活指定历史版本（`POST /v1/prompts/{id}/activate` 或在 create 之外加独立接口）
- [x] 删除 / 归档模板（软删除，保留历史用量记录的关联）
- [x] 对应端到端测试

---

## 第三梯队：功能扩展

### 7. `/v1/embeddings` 转发

Agent 平台标配（RAG、记忆检索），转发逻辑比 chat 简单（无流式、无结构化修复）：

- [ ] 路由配置扩展：`api` 字段增加 `embeddings` 支持
- [ ] 请求模型 `EmbeddingRequest`（继承 FlexibleModel）
- [ ] 用量记账：embedding 的 usage 字段（prompt_tokens）同样进账本
- [ ] 定价表支持按 embedding 计价（输入单价复用 `input_per_million`）

### 8. 上游主动健康检查

当前熔断完全被动（失败才计数）：

- [ ] 可选的周期探测任务（对启用的供应商发轻量请求），刷新健康状态
- [ ] `/admin/routes` 与 `/readyz` 反映真实健康度
- [ ] 默认关闭，配置项开启（避免给上游添无谓流量）

### 9. 预算 / 配额

M5 已按应用汇总托管密钥的自然月费用并在入口执行预算检查。以下单指纹预算仍待实现。

- [ ] 每调用方（按指纹）的日 / 月花费上限配置
- [ ] 超限返回 402 或 429（需定 OpenAI 风格错误码）
- [ ] 与限流一样先做进程内实现，多副本一致性列入边界文档

---

## 第四梯队：工程化收尾

- [x] LICENSE 文件（Apache-2.0，pyproject.toml 同步声明 license 字段）
- [x] CHANGELOG.md（Keep a Changelog 格式，补记 0.1.0 发布）
- [x] Makefile 与 uv 工作流对齐（install/run/test/lint 全部走 uv，新增 check/typecheck/test-one/clean 目标）
- [x] CI 增加 Docker 镜像构建 / 发布（ghcr.io 多平台，PR 只验构建、push main 推送）
- [x] pre-commit 配置（ruff --fix + 文件卫生检查，`uv run pre-commit install` 启用）

---

## 明确不做（宪法原则 VII 约束）

以下事项宪法明确「MUST NOT 提前构建」，保持登记在 README「当前边界」，
待真有多副本 / 生产规模化需求时按宪法修订流程再评估：

- Redis 分布式限流与熔断
- PostgreSQL 用量账本
- 多副本状态一致性
- 熔断半开（half-open）状态
- 流式 checkpoint 的加密与租户隔离
