# Research: 控制台 React 前端（M1+M2）

**Phase 0 输出** | 2026-12-20 | 输入：plan.md Technical Context + 上游设计文档（会话内已完成的三方案对比与用户决策）

## R-1 构建工具：Vite 7 + @vitejs/plugin-react

- **Decision**: Vite 7（react 插件），`base: '/console/'`，dev proxy `/v1` `/admin` → `localhost:8000`
- **Rationale**: 纯静态 SPA + 同源部署是既定架构（登录方案 B 依赖同源 Cookie）；Vite dev proxy 让开发/生产一条代码路径，产物纯静态正好喂给未来的 FastAPI StaticFiles（M4）。Node ≥ 20.19 要求与 CI ubuntu-latest 自带 Node 22 兼容。
- **Alternatives**: Next.js/Remix（SSR/RSC 心智，纯 SPA 不需要）；tsup 裸 esbuild（无 dev server 与 proxy）；**拒绝理由均为过度或不足**。

## R-2 路由：react-router v7 库模式

- **Decision**: `createBrowserRouter` 库模式（明确不用 framework/Remix 模式），12 条平铺路由 + 登录路由，`basename: '/console'`
- **Rationale**: 12 个平铺页面 + 少量 query 筛选（`/console/logs?a=<指纹>`），无嵌套复杂度；v7 库模式是 React SPA 事实标准，团队上手成本最低。
- **Alternatives**: TanStack Router（类型安全路由更优，但概念面大、本项目收益不抵成本——路由平铺无参数嵌套）。

## R-3 数据获取：TanStack Query v5（收敛使用面）

- **Decision**: 只用 useQuery / useMutation / useQueryClient 三件套；key 全部集中在 `api/keys.ts` 工厂；mock 模式 retry=false
- **Rationale**: 概览页 30s 轮询、时间范围切换的条件缓存、登出清缓存（`qc.clear()`）、401 全局拦截后重放——手写等价物是重新发明 Query。
- **Alternatives**: SWR（mutation/失效模型弱）；裸 fetch + useEffect（放弃，重新发明轮子）。**不使用** Query 的 persisted cache / infinite query 等高级面（YAGNI）。

## R-4 图表：桑基图手写 SVG 平移 + 时序图 recharts

- **Decision**: 概览流向图把原型的 `plot/coords/band` 几何函数原样平移为 `SankeyChart.tsx`（输入改 props：nodes/flows，维度=调用方指纹→模型别名→供应商）；趋势图与用量页图表用 recharts
- **Rationale**: 原型 90 行几何代码是已验证资产（hover 联动、点击穿透、三列语义对齐都已调通）；d3-sankey 的自动 relax 布局反而破坏三列对齐。recharts 覆盖 tooltip/时间窗/双 series（配置题 vs 手写三天题），~100KB gzip 可接受。
- **Alternatives**: d3-sankey（拒绝，见上）；ECharts（杀鸡牛刀）；趋势图手写扩展（拒绝，交互成本高）。

## R-5 CSS：全局 tokens.css + base.css 从原型抽取

- **Decision**: 原型 `<style>` 拆两文件：`tokens.css`（:root 变量 + @fontsource-variable/inter 替代 base64 内联字体）+ `base.css`（~620 行组件类原样平移）。新组件允许 CSS Modules 兜底但主体是全局类名。
- **Rationale**: 设计系统已打磨完成且全部是全局类名；迁移成本接近零，视觉与原型 1:1。
- **Alternatives**: CSS Modules 全量改造 / vanilla-extract（样式隔离收益为零——没有样式冲突场景，改造却要重写全部类名引用）。

## R-6 会话实现：进程内存 dict + 标准库 secrets

- **Decision**: `app/core/session.py` 的 `AdminSessionStore`：`dict[token, (fingerprint, expires_at)]`；`secrets.token_urlsafe(32)` 生成令牌；TTL 默认 24h 可配置（`console.session_ttl_seconds`，ge=60）；惰性过期（validate 时检查 + 顺带清扫）
- **Rationale**: 与限流/熔断同一单副本约定（宪法 VII）；重启全员登出可接受（重新登录即可）。零新依赖。
- **Alternatives**: itsdangerous 签名 Cookie（无服务端注销语义，登出只能靠客户端删 Cookie，不满足 FR-003）；Redis（多副本才需要，明确不做）。

## R-7 Cookie 安全属性与 CSRF

- **Decision**: `gw_admin_session=<token>; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400`（Max-Age 跟随 TTL 配置）。同源部署下 Strict 天然免疫 CSRF 常见向量，POST/DELETE 会话端点不加 CSRF token。
- **Rationale**: HttpOnly 防 XSS 窃取（JS 读不到）；Strict 防跨站携带；同源部署（dev proxy 转发 Cookie）让这套无例外配置成立。
- **Alternatives**: Lax（宽松一档，无收益）；CSRF token（Strict 下冗余）。

## R-8 双通道鉴权顺序

- **Decision**: `authenticate_admin` 取值顺序：`Authorization: Bearer` → `x-api-key` → Cookie `gw_admin_session`。header 命中走既有常数时间比对；都无则查会话 store。
- **Rationale**: Prometheus 抓取 /admin/config、curl 排障不能被逼着先换 Cookie（FR-005 零破坏）；浏览器场景无 header 自然落 Cookie。
- **Alternatives**: Cookie 优先（拒绝——脚本用户若残留浏览器 Cookie 语义混乱）。

## R-9 登录限速

- **Decision**: `POST /admin/session` 按「来源 IP 指纹」限速，独立小令牌桶（如 5 次/分钟，可配置），超限 429。只限登录端点，不影响已建立会话的其他管理请求。
- **Rationale**: FR-006 防爆破；复用 InMemoryRateLimiter 思路但独立实例（不与业务限流共享桶）。
- **Alternatives**: 全局管理面限速（超出本特性范围）。

## R-10 mock 层：自写 fetch 拦截，不用 MSW

- **Decision**: `api/client.ts` 里 `if (import.meta.env.DEV && VITE_API_MODE === 'mock') return mockFetch(path)`；mockFetch 是查表函数 + 模拟延迟；mock 数据从原型数组平移。生产构建恒为 live（DEV 守卫 + tree-shaking 双保险，对应 SC-007 产物零命中断言）。
- **Rationale**: 本项目 mock 需求 = 无后端时 8 个 GET 返回静态数组，60 行等价覆盖；MSW 的 service worker 注册与双环境心智是过度引入。
- **Alternatives**: MSW（拒绝，见上）；环境变量条件编译进产物（拒绝——有泄漏风险）。

## R-11 趋势图数据：recent 前端分桶

- **Decision**: 第一版趋势图用 `/admin/usage?limit=1000&since=&until=` 拉原始行，前端按小时（24h 范围）/按天（7d/30d）分桶。精度边界登记 README（Assumptions 已登记）。
- **Rationale**: summary 端点无时间桶维度；加桶参数是 specs/001 契约修订，等真实需求出现再做（YAGNI）。
- **Alternatives**: summary 加 bucket 参数（推迟）；预聚合表（明确不做）。

## R-12 前端质量门禁：tsc + build，不引 eslint

- **Decision**: 门禁 = `npx tsc --noEmit` + `npm run build` 两项；CI 加 console job；不引入 eslint/prettier 全家桶
- **Rationale**: TS strict 已覆盖类型错误；管理台单人维护，宪法 VII 不为它配三件套 lint 体系。代码风格靠原型平移的一致性约束。
- **Alternatives**: eslint + prettier（拒绝，过度）；biome（同上）。
