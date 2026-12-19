# Implementation Plan: 控制台 React 前端（M1+M2）

**Branch**: `002-console-react` | **Date**: 2026-12-20 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/002-console-react/spec.md`

## Summary

把 `docs/console/index.html` 原型重写为 React 真实前端（`console/` 独立 npm 包），接入 FastAPI。两部分：**M1 会话登录**（后端 `/admin/session` 三端点：内存会话 + HttpOnly Cookie + SameSite=Strict + 登录限速 + header/Cookie 双通道；前端骨架 + 登录守卫 + 401 全局拦截）与 **M2 真数据三页**（运行概览：指标卡/桑基图/趋势图/健康度/最近调用；调用日志：筛选+详情抽屉+CSV；用量与成本：三维分组聚合）。其余 8 页占位。数据端点 `/admin/usage/summary` 已在 specs/001 交付，本特性直接消费。

## Technical Context

**Language/Version**: Python 3.10+（后端）/ TypeScript 5.x strict（前端）；Node ≥ 20.19（构建工具要求）

**Primary Dependencies**:
- 后端：FastAPI / Pydantic 2（既有，无新增第三方依赖——会话用标准库 `secrets`）
- 前端：react 19、react-router v7（库模式 createBrowserRouter）、@tanstack/react-query v5、recharts、@fontsource-variable/inter（自托管字体）
- 不引入：UI 组件库、CSS-in-JS、MSW、eslint（门禁 = tsc --noEmit + vite build）

**Storage**: 会话 = 进程内存 dict（不落库，重启失效）；数据页只读消费既有 SQLite 账本

**Testing**:
- 后端：pytest + httpx.ASGITransport（零真实网络，宪法 VI），Cookie 属性/限速/双通道断言
- 前端：本期不建单测体系（YAGNI）；验收靠 Playwright 驱动真实浏览器（quickstart.md 场景）

**Target Platform**: 现代常青浏览器（Chrome/Edge/Firefox/Safari 近两年）；后端 Linux 容器

**Project Type**: web 服务 + SPA 前端（同源部署，开发期 Vite proxy）

**Performance Goals**: 数据页首屏 < 2s（本地库）；概览页 30s 轮询可配置

**Constraints**: 前端生产构建产物 < 500KB gzip；模拟数据代码零进产物（SC-007）

**Scale/Scope**: 12 页面（3 真数据 + 9 占位/登录）；单副本部署边界

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 原则 | 检查 | 结论 |
|---|---|---|
| I OpenAI 兼容 | 不触碰 `/v1/*` 对外契约；新增 `/admin/session` 属管理面 | ✅ 通过 |
| II 透明转发 | 不改请求转发路径 | ✅ 通过 |
| III fail-fast | ConsoleConfig（enabled 开关）`extra="forbid"`；会话 TTL 配置非法值拒绝启动 | ✅ 通过 |
| IV 内建可靠性 | 不改重试/熔断逻辑；健康度只读展示 | ✅ 通过 |
| V 可观测/无明文 Key | 登录密钥用后即弃、不落日志（只记指纹）；FR-007 | ✅ 通过 |
| VI 零真实网络测试 | 后端测试沿用 ASGITransport + MockTransport | ✅ 通过 |
| VII 简单性/边界 | 会话进程内存（与限流同约定）；不引 MSW/eslint/UI 库；资源 CRUD/热更新明确 out-of-scope | ✅ 通过 |
| 技术栈约束 | 后端零新增依赖；前端是新增独立包（npm），不污染 Python 依赖 | ✅ 通过（登记：console/ 为仓库第二个工具链，Complexity Tracking 见下） |

## Project Structure

### Documentation (this feature)

```text
specs/002-console-react/
├── plan.md              # 本文件
├── research.md          # Phase 0：技术决策与备选
├── data-model.md        # Phase 1：会话实体 + 前端数据视图
├── quickstart.md        # Phase 1：端到端验证场景
├── contracts/
│   └── session-api.md   # /admin/session 三端点契约
└── tasks.md             # /speckit-tasks 生成
```

### Source Code (repository root)

```text
app/                          # 既有 Python 包（改动集中三处）
├── core/session.py           # [新增] AdminSessionStore：内存会话（token→指纹+过期）
├── core/security.py          # [扩展] authenticate_admin 增加 Cookie 通道（header 优先）
├── api/routes.py             # [扩展] POST/GET/DELETE /admin/session + 登录限速
├── config.py                 # [扩展] ConsoleConfig（session_ttl 等）
└── main.py                   # [扩展] lifespan 创建 session store 挂 app.state

console/                      # [新增] React 前端独立包
├── package.json / package-lock.json
├── tsconfig.json             # strict + verbatimModuleSyntax
├── vite.config.ts            # base:'/console/'；dev proxy /v1 /admin → :8000
├── index.html
├── .env.development          # VITE_API_MODE=live|mock
└── src/
    ├── main.tsx              # Router + QueryClient + App
    ├── App.tsx               # 登录守卫 + chrome 布局 + Outlet
    ├── styles/tokens.css     # :root 变量 + 字体（从原型抽取）
    ├── styles/base.css       # 全局组件类（.box/.metric/.tag/… 从原型抽取）
    ├── api/client.ts         # fetch 封装：credentials:'include'、401 拦截、mock 分发
    ├── api/keys.ts           # Query key 工厂（集中定义）
    ├── api/session.ts        # 三端点
    ├── api/usage.ts          # recent + summary（类型对照 specs/001 契约）
    ├── api/routes.ts         # /admin/routes（熔断状态）
    ├── types/                # session/usage/routes 手写类型
    ├── mocks/handlers.ts     # fetch 级拦截（~60 行，不用 MSW）
    ├── mocks/data.ts         # 原型模拟数组平移的种子数据
    ├── features/
    │   ├── login/LoginPage.tsx
    │   ├── dashboard/        # OverviewPage + SankeyChart(几何平移) + TrendChart + HealthList
    │   ├── logs/             # LogsPage + LogDetailDrawer
    │   ├── usage/            # UsagePage + ModelCostTable + CallerSpend
    │   └── placeholder/      # 统一占位页（8 个无数据页面复用）
    ├── components/           # StatusTag / Drawer / MetricCards / PeriodPicker / Empty / Toast
    ├── hooks/useSession.ts   # 探活 + 登录/登出 mutation
    ├── hooks/usePeriod.ts    # 24h/7d/30d → since/until（ISO 8601 UTC）
    └── lib/format.ts         # fmt/amount/时间格式化（防科学计数法，FR-018）
```

**Structure Decision**: 混合结构——后端改动收敛进既有 `app/`（无新顶层目录），前端新建 `console/` 根目录独立 npm 包。不建 monorepo workspace：Python（uv）与 JS（npm）两套锁文件互不感知，`.gitignore`/`.dockerignore` 各补一行。`console/` 不进 Python wheel（hatch 只打包 `app/`）。

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| 仓库引入第二工具链（npm/Node） | 控制台是真实需求（TODO 第 5 项），React 是用户明确选型 | 纯 HTML 原型无法承载会话安全模型（HttpOnly Cookie JS 不可写）与数据联调；不引入前端框架则永远停在原型 |
| 前端 4 个核心依赖（router/query/recharts/fontsource） | 轮询/缓存/401 拦截/时序图表是数据页硬需求 | 手写等价物代码量与缺陷率更高；已拒绝更重的 UI 组件库、状态管理、MSW、eslint |
