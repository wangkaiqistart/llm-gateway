# Research: Prompt 管理补全与控制台 M3+M4

**Phase 0 输出** | 2026-12-20 | 上游输入：plan.md Technical Context + specs/002 既有决策（R-1~R-12 继续有效，不重复）

## R-1 归档实现：模板级 archived 列 + 迁移 v2（软删除）

- **Decision**: prompts 表加 `archived INTEGER NOT NULL DEFAULT 0`（迁移 v2，`ALTER TABLE ADD COLUMN`——SQLite 支持带默认值的加列，对存量行无损）；归档 = `UPDATE prompts SET archived=1 WHERE id=?`（模板级，全版本生效）
- **Rationale**: 归档是持久状态（重启不能丢）；不删行保留 usage_events 的 prompt_id/prompt_version 关联（宪法 V 审计链）；SQLite 加列幂等性由 IF NOT EXISTS 语义 + 版本表保证（存量库 v1 → v2 平滑推进）
- **Alternatives**: 删行（违反 FR-002 关联保留）；独立 archived 表（一个布尔状态建表，过度）；is_active 复用（语义混淆——归档 ≠ 无激活版本）

## R-2 归档后的读取语义

- **Decision**: `list()` 过滤 `archived=0`；`get()` / `render()` 不过滤（按 ID 仍可查历史）；`create_version()` 检查到 archived=1 时拒绝（422，code=prompt_archived）；`prepare_body` 渲染引用已归档模板时抛 404 且 message 含 "archived"（spec FR-003：按不存在处理 + 归档提示）
- **Rationale**: 「列表不见、按 ID 可查、引用即拒」三者组合 = 软删除的标准语义；注入流程的拒绝防止幽灵模板静默生效（spec Assumptions 已登记）
- **Alternatives**: 归档模板继续可注入（危险——用户以为下线了实际还在用）；get 也 404（历史审计断链，违反 FR-002）

## R-3 激活端点实现：事务内双语句

- **Decision**: `UPDATE prompts SET is_active=0 WHERE id=?` + `UPDATE prompts SET is_active=1 WHERE id=? AND version=?`，同事务提交；版本行不存在（rowcount=0）→ 404；重复激活同一版本 → 第二条语句幂等生效（SC 无变化），返回 200
- **Rationale**: 复用既有 create_version 的激活模式（app/services/prompts.py:84 同款双语句）；SQLite 单写者下天然原子
- **Alternatives**: 先查后改两步（竞态窗口，虽然 SQLite 场景影响小但不整洁）

## R-4 config 脱敏端点：手工构造响应模型

- **Decision**: 不用 `model_dump` 整体导出（SecretStr 会导出明文），而是新建 `SanitizedConfig` Pydantic 响应模型：providers 的 api_key → `"sk-***"` + 尾 4 位（有值时）或空串；api_keys/admin_api_keys → 只返回数量（`api_key_count`）；结构对齐前端三个页面所需（providers/models/pricing/运行参数摘要）
- **Rationale**: 白名单式脱敏（只导出声明过的字段）比黑名单式剔除更安全——新增配置字段默认不进响应，不会意外泄漏；宪法 V 硬约束
- **Alternatives**: `model_dump` + 递归剔除 SecretStr（黑名单，新字段漏配即泄漏）；`SecretStr.get_secret_value()[:4]`（前缀比后缀更敏感，统一用尾 4 位惯例）

## R-5 SPA 托管：手写 catch-all 路由而非 StaticFiles mount

- **Decision**: 不用 `app.mount("/console", StaticFiles(html=True))`——它对未知路径直接 404，不回退 index.html。改为 `@router.get("/console/{path:path}")` catch-all：路径安全检查（resolve 后必须在 dist 内，防 `../` 逃逸）→ 命中文件返回 FileResponse（带缓存头）→ 否则回退 index.html（no-cache）
- **Rationale**: SPA 深链接回退是核心需求（SC-004）；手写路由 30 行完全可控（缓存策略/路径探测/安全检查），引第三方 SPA 中间件违反宪法 VII
- **Alternatives**: StaticFiles + 自定义 404 handler（绕且 handler 里拿不到原始路径语义）；starlette-spa 第三方包（新依赖）

## R-6 路由优先级：APIRouter 先注册，catch-all 后注册

- **Decision**: `/console/{path:path}` 在 `app.include_router(router)`（含 /v1、/admin）**之后**注册（main.py 里独立小 router 或直接 app.add_api_route）。FastAPI/Starlette 按注册序匹配，API 路径永不被吞
- **Rationale**: FR-012 硬约束（回退不影响 API）；且 catch-all 限 `/console` 前缀，双重保险
- **Alternatives**: middleware 层拦截（改写请求路径 hack，难调试）

## R-7 Playground SSE：fetch + ReadableStream 手动解析

- **Decision**: 前端 `lib/sse.ts`——`fetch('/v1/chat/completions', {stream:true})` 后读 `res.body.getReader()`，按 `\n\n` 分帧解析 `data: {...}` 行，`data: [DONE]` 结束；增量文本 append 进对话气泡。业务密钥放 `Authorization: Bearer`（Playground 专用 header，不走 Cookie——admin 会话与业务调用分离）
- **Rationale**: EventSource 不支持 POST 与自定义 header；复用 M2 已验证的 proxy 通道（dev）/ 同源（prod）；后端 SSE 格式是标准 OpenAI chunk（specs/001 已测）
- **Alternatives**: EventSource + query 传 key（密钥进 URL/日志，违反宪法 V）；WebSocket（后端无此端点，过度）

## R-8 Playground 密钥生命周期：sessionStorage

- **Decision**: `usePlaygroundKey` hook——读写 `sessionStorage.getItem('gw-playground-key')`；刷新保留（同标签页会话）、关闭标签页消失；输入框 type=password；页面头部常驻「密钥仅存于本浏览器会话」提示
- **Rationale**: spec FR-007 与 Assumptions 已定（specs/002 M3 决策延续）；sessionStorage 的语义（标签页级会话）与需求完全吻合
- **Alternatives**: localStorage（持久化违反「关闭即消失」）；内存变量（刷新丢失，违反「刷新保留」）

## R-9 模型对比的锁定语法

- **Decision**: 目标选择器直接从 `/v1/models` 响应取「别名 + 展开项」下拉（展开项 id 就是 `别名::供应商::模型` 锁定形式），用户也可手输自定义；提交前用同一响应校验 id 存在
- **Rationale**: 锁定语法是网关既有公开能力（CLAUDE.md/README 文档化）；从 /v1/models 取列表免去了用户记忆语法
- **Alternatives**: 自由文本无校验（拼错静默 404，体验差）

## R-10 Dockerfile 多阶段细节

- **Decision**: 阶段 1 `node:22-slim AS console-build`：只 COPY package.json + lock → `npm ci` → COPY 其余 → `npm run build`（层缓存友好：依赖层只在 lock 变化时重建）；阶段 2 既有 python 阶段追加 `COPY --from=console-build /console/dist /app/console/dist`。`.dockerignore` 已排除 docs/ 但不排除 console/（specs/002 已确认）
- **Rationale**: 单镜像单版本（spec Assumptions）；node 阶段产物 ~2MB 不膨胀 runtime；CI 的 docker job 自然覆盖前端构建失败场景
- **Alternatives**: CI 构建前端 + 传产物进 docker context（两步编排，本地 build 不可复现）

## R-11 index.html 缓存策略

- **Decision**: 入口页（SPA 回退返回的 index.html）`Cache-Control: no-cache`（可存但每次校验）；`/console/assets/*`（Vite 指纹文件名）`public, max-age=31536000, immutable`；其余静态文件（icons.svg 等 public/ 下非指纹文件）`no-cache` 保守处理
- **Rationale**: 指纹资源内容寻址可永久缓存；入口页必须每次校验以拿到新指纹引用；非指纹文件变化频率低但无法强缓存（SC-010 的行为基础）
- **Alternatives**: 全部 no-cache（简单但浪费指纹缓存）；全部强缓存（发布后用户拿不到新版，SC-010 失败）

## R-12 前端 Prompt 页的 mutation 失效策略

- **Decision**: 激活/新建/归档成功后 `qc.invalidateQueries({queryKey: ['prompts']})`（列表+详情一起失效重取）；渲染预览用独立 key（不含在失效范围，避免预览抖动）
- **Rationale**: Query 的失效模型天然满足「操作结果即时反映」（FR-006）；集中 key 工厂约定延续 specs/002 R-3
- **Alternatives**: 手动 setQueryData 拼接（复杂且易与服务器状态漂移）
