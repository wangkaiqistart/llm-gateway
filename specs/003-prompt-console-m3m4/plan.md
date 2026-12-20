# Implementation Plan: Prompt 管理补全与控制台 M3+M4

**Branch**: `003-prompt-console-m3m4` | **Date**: 2026-12-20 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/003-prompt-console-m3m4/spec.md`

## Summary

三个子范围：**① Prompt 后端缺口**——版本激活端点（幂等切换 is_active）与归档端点（模板级软删除，新增 `archived` 列走迁移 v2，默认视图过滤 + 显式引用按不存在处理）；**② 控制台 M3**——路由页（真数据只读）、Prompt 页（全功能 CRUD）、Playground（SSE 流式 + sessionStorage 业务密钥）、模型对比（三目标并行）；**③ 控制台 M4**——`/admin/config` 脱敏只读端点、三页只读化、Dockerfile 多阶段（node build → python runtime）、FastAPI 挂载 `/console`（SPA fallback + 路径探测 + 缓存策略）。

## Technical Context

**Language/Version**: Python 3.10+（后端零新增依赖）/ TypeScript 5 strict（前端零新增依赖——全部复用 specs/002 已装包）

**Primary Dependencies**: 既有全套（FastAPI / Pydantic 2 / aiosqlite / Vite / React / TanStack Query / recharts）

**Storage**: prompts 表新增 `archived INTEGER NOT NULL DEFAULT 0` 列（迁移 v2）；配置端点不落库（即时脱敏投影）

**Testing**: 后端 pytest（进程内，宪法 VI）；前端验收 Playwright 驱动（quickstart 场景）；门禁不变（ruff→pyright→pytest≥85% + tsc→build）

**Target Platform**: 现代浏览器 + Linux 容器（单镜像 amd64/arm64）

**Project Type**: web 服务 + SPA（M4 后为同端口同源完整产品）

**Performance Goals**: Playground 首 token 前 3s 内出流（SC-005）；config 端点 < 100ms

**Constraints**: 镜像体积增量 ≤ 5MB（dist gzip 后 ~120KB + node 阶段不进 runtime）；深链接刷新零 404（SC-004）

**Scale/Scope**: 后端 2 新端点 + 1 迁移 + 1 脱敏端点 + SPA 挂载；前端 5 个新页面 + 3 页只读化

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 原则 | 检查 | 结论 |
|---|---|---|
| I OpenAI 兼容 | `/v1/prompts/*` 新端点属网关私有扩展（既有体系），不触碰 /v1 对外核心契约语义；错误体 OpenAI 风格 | ✅ |
| II 透明转发 | 不改转发路径；prepare_body 的归档检查在注入前拦截 | ✅ |
| III fail-fast | ConsoleConfig.enabled 新字段默认 true（现行为不变）；迁移 v2 幂等 | ✅ |
| IV 内建可靠性 | 不改重试/熔断 | ✅ |
| V 可观测/无明文 Key | config 端点脱敏（SC-003 密钥字面量零命中）；归档不删行保关联 | ✅ |
| VI 零真实网络测试 | 新端点测试全走 ASGITransport；Playground 前端验收用 mock 上游 | ✅ |
| VII 简单性 | 归档不可逆（恢复=新建）；对比上限 3；无独立前端版本号；SPA 回退限 /console 前缀 | ✅ |
| 技术栈约束 | 后端零新依赖；前端零新包 | ✅ |

## Project Structure

### Documentation (this feature)

```text
specs/003-prompt-console-m3m4/
├── plan.md / research.md / data-model.md / quickstart.md
├── contracts/
│   ├── prompt-management-api.md   # 激活 + 归档端点（既有 5 端点不重复）
│   └── config-api.md              # /admin/config 脱敏端点
└── tasks.md
```

### Source Code (repository root)

```text
app/
├── core/migration.py          # [扩展] MIGRATIONS 追加 v2：prompts.archived 列
├── services/prompts.py        # [扩展] activate()/archive()/list()/get() 归档语义
├── services/gateway.py        # [扩展] prepare_body 渲染前归档检查（按不存在处理+归档提示）
├── api/routes.py              # [扩展] POST /v1/prompts/{id}/activate、DELETE /v1/prompts/{id}、GET /admin/config
├── api/spa.py                 # [新增] SPA 静态托管：路径探测 + 前缀回退 + 缓存头
├── config.py                  # [扩展] ConsoleConfig.enabled: bool = True
└── main.py                    # [扩展] create_app 挂载 spa（条件注册）

console/src/
├── api/prompts.ts             # [新增] 5+2 端点封装
├── api/config.ts              # [新增] /admin/config 封装
├── api/chat.ts                # [新增] SSE 流式调用（fetch + ReadableStream 解析）
├── hooks/usePlaygroundKey.ts  # [新增] 业务密钥 sessionStorage 管理
├── lib/sse.ts                 # [新增] SSE 解析工具
├── features/
│   ├── routes/RoutesPage.tsx        # [替换占位] 链式卡片+熔断徽标
│   ├── prompts/PromptsPage.tsx      # [替换占位] 全功能 CRUD + 版本历史抽屉
│   ├── prompts/PromptDetailDrawer.tsx
│   ├── playground/PlaygroundPage.tsx # [替换占位] 聊天 split + 参数面板
│   ├── compare/ComparePage.tsx       # [替换占位] 三目标并行
│   ├── providers/ProvidersPage.tsx   # [替换占位] 只读配置
│   └── models/ModelsPage.tsx         # [替换占位] 只读配置
└── mocks/                     # [扩展] prompts/config/chat 的 mock handler

Dockerfile                    # [改造] 多阶段：node:22-slim build → python:3.12-slim runtime
```

**Structure Decision**: 全部改动收敛进既有 `app/` 与 `console/src/` 布局，无新顶层目录。Dockerfile 单文件改造，compose 不动（端口不变）。

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Dockerfile 引入 node 构建阶段 | M4 的核心目标就是单镜像完整产品（用户决策） | 双镜像分开部署（运维复杂度转嫁给用户）与「一条命令出产品」矛盾 |
| prompts 表加列（迁移 v2） | 归档是模板级持久状态，内存态会在重启后丢失归档记录 | 无更简替代（is_active 语义不同，不能复用） |

## 部署契约（M4 设计要点，供 tasks 引用）

1. **路径探测顺序**（app/api/spa.py）：`Path("/app/console/dist")`（镜像布局）→ `仓库根/console/dist`（源码布局，以 `__file__` 向上推导）→ 都缺失且 enabled=true：启动 logger.warning，路由注册后恒 404。
2. **挂载规则**：`/console` 前缀下——命中真实文件（含指纹资源）直接返回（`Cache-Control: public, max-age=31536000, immutable`，仅限带 hash 的 `/console/assets/*`）；非文件路径一律回退 `index.html`（`Cache-Control: no-cache`）。回退**只发生在 /console 前缀内**，/v1、/admin、/metrics 由 APIRouter 先行注册不受影响（FastAPI 路由优先于 mount）。
3. **enabled=false**：不注册挂载（/console 404），配置校验沿用 fail-fast。
4. **Dockerfile**：阶段 1 `node:22-slim`（COPY console/ → npm ci → npm run build）；阶段 2 python:3.12-slim 既有内容 + `COPY --from=console-build /console/dist /app/console/dist`。多平台（arm64 node 镜像存在，CI buildx 已验证 QEMU 路径）。
