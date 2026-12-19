# Tasks: 控制台 React 前端（M1+M2）

**Input**: Design documents from `/specs/002-console-react/`

**Prerequisites**: plan.md ✅, spec.md ✅, research.md ✅, data-model.md ✅, contracts/ ✅, quickstart.md ✅

**Tests**: 宪法要求新增网关行为必须有端到端测试——US1（后端会话）含测试任务（先写失败测试）；前端验收走 quickstart.md 的 Playwright 场景（FR-022 门禁 = tsc + build + 后端测试），不建前端单测体系（R-12）。

**Organization**: 按 spec.md 的 5 个用户故事（P1×2、P2×2、P3×1）组织。US1 的后端部分是 US2/US3/US4 数据页的鉴权前提。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (e.g. US1, US2, US3)
- Include exact file paths in descriptions

## Path Conventions

- 后端：`app/`、`tests/`（仓库根，既有布局）
- 前端：`console/`（新增独立 npm 包，见 plan.md Project Structure）

---

## Phase 1: Setup（共享基础设施）

**Purpose**: 前端包初始化 + 后端配置位

- [x] T001 在 app/config.py 新增 `ConsoleConfig`（`session_ttl_seconds: int = Field(default=86400, ge=60)`、`login_rate_per_minute: int = Field(default=5, ge=1)`，`extra="forbid"`，字段约束=data-model.md §1.2），挂到 `GatewayConfig.console`（default_factory）；gateway.example.yaml 追加 `console:` 段（中文注释：会话有效期与登录限速语义、默认值）
- [x] T002 初始化 console/ 前端包：`npm create vite`（react-ts 模板）落地 console/package.json（react 19、react-router v7、@tanstack/react-query v5、recharts、@fontsource-variable/inter）、tsconfig.json（strict + verbatimModuleSyntax + noUncheckedIndexedAccess）、vite.config.ts（`base:'/console/'`、dev proxy `/v1` `/admin` → `http://localhost:8000`）、.env.development（`VITE_API_MODE=live`）、.gitignore（node_modules/dist）；`npm install && npx tsc --noEmit && npm run build` 三连通过
- [x] T003 [P] 从 docs/console/index.html 抽取设计系统到 console/src/styles/：tokens.css（:root 全部 CSS 变量 + `@fontsource-variable/inter` 导入替换 base64 内联字体）与 base.css（原型 ~620 行全局组件类原样平移：.box/.metric/.tag/.field/.tablewrap/.drawer/.timeline/.status/.toggle/.segment/.loginCard 等）；console/index.html 引入两文件后空页面无样式报错
- [x] T004 [P] Makefile 追加 `console-install` / `console-dev` / `console-build` 三个 target（cd console && npm install / npm run dev / npm run build）；.github/workflows/ci.yml 追加 console job（ubuntu-latest：setup-node 22 → npm ci → npx tsc --noEmit → npm run build），与既有 Python job 并行

**Checkpoint**: `make check` 后端三绿不受影响；`cd console && npm run build` 成功产出 dist。

---

## Phase 2: Foundational（阻塞性前置）

**Purpose**: 前端骨架（守卫/布局/数据层）与后端会话存储——US1~US5 的公共依赖

**⚠️ CRITICAL**: US2~US4 的任何页面任务不得在本阶段完成前开始

- [x] T005 新建 app/core/session.py：`AdminSessionStore`——`_sessions: dict[str, tuple[str, float]]`（token→(fingerprint, expires_at)，data-model.md §1.1）、`sign_in(fingerprint) -> (token, expires_at)`（`secrets.token_urlsafe(32)` + TTL 读构造参数）、`validate(token) -> str | None`（惰性过期：命中过期项移除并返回 None；顺带全表清扫）、`revoke(token)`；模块头高密度中文注释块（架构位置 + R-6/R-7 决策引用）
- [x] T006 在 app/main.py 的 lifespan 中创建 `AdminSessionStore(config.console.session_ttl_seconds)` 挂 `app.state.session_store`；登录限速器实例挂 `app.state.login_limiter`（复用 app/core/rate_limit.py 的 InMemoryRateLimiter，构造 `RateLimitConfig(requests_per_minute=config.console.login_rate_per_minute, burst=config.console.login_rate_per_minute)`——允许 login_rate_per_minute 次瞬时突发后进入分钟速率；按来源 IP 指纹）
- [x] T007 [P] console/src/api/client.ts：`api<T>(path, init)` fetch 封装——`credentials:'include'`；mock 分发 `if (import.meta.env.DEV && import.meta.env.VITE_API_MODE==='mock') return mockFetch(path, init)`（R-10 双保险）；非 2xx 抛 `ApiError`（解析 OpenAI 风格错误体）；**401 拦截**：非 `/admin/session` 路径的 401 → 调用注册的 `onUnauthorized` 回调（由 App.tsx 注入：清缓存跳登录，FR-011）
- [x] T008 [P] console/src/api/keys.ts（Query key 工厂：session / usageRecent / usageSummary / routesStatus，全部集中定义）+ console/src/types/session.ts（SessionInfo，对照 contracts/session-api.md）+ console/src/types/usage.ts（UsageEvent 23 列 + UsageSummary，对照 specs/001/contracts/usage-api.md——引用不复制）
- [x] T009 console/src/App.tsx + main.tsx：createBrowserRouter（basename /console；/login 与 12 条页面路由）+ QueryClient（mock 模式 retry=false）+ 登录守卫（session query isLoading→全屏 loading；无会话→重定向 /login；有会话→chrome 布局[侧栏/顶栏/Outlet]）；侧栏菜单数据与原型 menu 数组一致（12 项 + 分组标题），侧栏底部含登出按钮与用户信息
- [x] T010 [P] console/src/mocks/handlers.ts + mocks/data.ts：mockFetch 查表实现（~60 行）+ 从原型 logData/summary 数组平移种子数据；mock 模式下登录/探活/登出 + summary + recent + routes 全部可返回（延迟 ~400ms 模拟）

**Checkpoint**: mock 模式下 `npm run dev` 可看到登录页与（占位的）主框架；后端 `make check` 三绿。

---

## Phase 3: User Story 1 - 管理员会话登录（Priority: P1）🎯 MVP

**Goal**: POST/GET/DELETE /admin/session 三端点 + 前端登录页全链路（FR-001~012）

**Independent Test**: quickstart.md 场景 1——正确/错误密钥登录、Cookie 属性（HttpOnly/Strict）、刷新保持、防爆破 429、登出回收、curl 双通道回归、重启失效

### Tests for User Story 1（先写、确认失败）

- [x] T011 [P] [US1] 新建 tests/test_session.py：(a) 正确 admin key POST /admin/session → 200 且 Set-Cookie 含 HttpOnly、SameSite=Strict、Path=/、Max-Age=86400（响应头字符串断言）；(b) 错误 key → 401 code=invalid_admin_api_key；(c) 凭 Cookie GET /admin/session → 200 且 fingerprint 与登录密钥指纹一致；无效 Cookie → 401 code=session_invalid；(d) DELETE 后再探活 → 401 且 Set-Cookie Max-Age=0；DELETE 幂等（无效 Cookie 也 204）；(e) 连续失败超 login_rate_per_minute → 429 code=login_rate_limited，期间正确 key 也 429，窗口后恢复（退避 sleep 或容量调小）；(f) 凭会话 Cookie 调既有 GET /admin/routes → 200（双通道）；(g) 开发模式（admin_api_keys 空、非 production）→ 登录直接 200 签发；(h) 请求体缺 key → 422。对照 contracts/session-api.md
- [x] T012 [P] [US1] 在 tests/test_session.py 追加配置校验测试：session_ttl_seconds=59 / login_rate_per_minute=0 的 GatewayConfig 校验抛 ValidationError（fail-fast，宪法 III）

### Implementation for User Story 1

- [x] T013 [US1] 在 app/api/routes.py 实现三端点（对照 contracts/session-api.md）：`POST /admin/session`（Pydantic 请求体 `{key: SecretStr}`；来源 IP 指纹过 login_limiter 超限 429；常数时间比对 admin_api_keys；成功→sign_in + Set-Cookie + 返回 SessionInfo；开发模式放行；失败 401）、`GET /admin/session`（凭 Cookie validate，不挂 authenticate_admin；401 code=session_invalid）、`DELETE /admin/session`（validate 后 revoke；无论有效性一律 204 + 清除 Cookie）。日志只记来源指纹与结果码，密钥零出现（FR-007）
- [x] T014 [US1] 扩展 app/core/security.py 的 `authenticate_admin`：既有 header 比对失败或无 header 时，读 Cookie `gw_admin_session` 走 `app.state.session_store.validate`（R-8 顺序：Bearer → x-api-key → Cookie）；通过则返回会话指纹；store 不存在时（旧测试直连）保持既有行为
- [x] T015 [US1] 运行 T011/T012 至全绿；全量 `make check`（既有路由测试零破坏，SC-010）
- [x] T016 [US1] console/src/api/session.ts（三端点封装）+ hooks/useSession.ts（探活 useQuery staleTime 5min + login/logout useMutation；logout.onSuccess → qc.clear()，FR-012）
- [x] T017 [US1] console/src/features/login/LoginPage.tsx：平移原型登录屏（loginCard/brandmark/err/shake 全套样式已在 T003 进 base.css）——密钥输入（type=password + 显示/隐藏眼睛切换）、提交中禁用、错误提示区分三类：401（密钥错误，ApiError）、429（登录限速，提示稍后重试）、TypeError（网络不可达，提示"无法连接网关"，不误报为密钥错误）、成功后跳转来源页（redirect state）
- [ ] T018 [US1] 手工验收 quickstart.md 场景 1（浏览器 + curl 双通道 + 重启失效）；Playwright 驱动复验登录/错误/登出/过期四路径（沿用原型验证脚本模式，截图留档）

**Checkpoint**: 登录全链路可独立验收——MVP 达成，可停点。

---

## Phase 4: User Story 2 - 运行概览真数据（Priority: P1）

**Goal**: 概览页指标卡/桑基图/趋势图/健康度/最近调用全部接真实端点（FR-013~015）

**Independent Test**: quickstart.md 场景 2——灌 200 条记录后指标卡与 summary 手工核对一致；桑基图节点点击跳日志带筛选；时间范围联动

### Implementation for User Story 2

- [ ] T019 [US2] console/src/hooks/usePeriod.ts：24h/7d/30d 三档 → since/until（ISO 8601 UTC，`new Date().toISOString()` 截断）+ 桶粒度映射（24h→1h/桶、7d→6h/桶、30d→1d/桶，data-model.md §3.2）；全局周期状态（Context 或 URL query，切换时三页联动）
- [ ] T020 [US2] console/src/api/usage.ts（recent + summary 封装，类型已在 T008）+ console/src/api/routes.ts（/admin/routes 封装，含 circuits 类型）
- [ ] T021 [US2] console/src/components/MetricCards.tsx + PeriodPicker.tsx + Empty.tsx + StatusTag.tsx（原型对应组件的受控 React 版；金额/数字格式化进 lib/format.ts——千分位、$ 固定两位、百分比一位，禁科学计数法，FR-018）
- [ ] T022 [US2] console/src/features/dashboard/SankeyChart.tsx：平移原型 plot/coords/band 几何函数（JSX + map 替代 innerHTML 拼接；ResizeObserver 替代 resize 事件）；props 接 SankeyView 数据（data-model.md §3.1：三次 summary 拼节点 + recent 归组计数拼边；provider NULL 行不进第二段边）；hover 高亮联动 + tooltip + 点击节点 navigate(`/logs?...`)；最小节点宽度保底（spec Edge Case dominant 节点）
- [ ] T023 [US2] console/src/features/dashboard/TrendChart.tsx：recharts AreaChart 消费 TrendBuckets（lib 分桶函数：空桶补零）；桶粒度随周期切换
- [ ] T024 [US2] console/src/features/dashboard/OverviewPage.tsx：组装指标卡（summary 全量 Σ）+ SankeyChart + TrendChart + HealthList（/admin/routes circuits → 熔断徽标/连续失败计数）+ 最近调用表（recent 前 5 行）；30s 轮询（refetchInterval）；空库空态（SC-008）
- [ ] T025 [US2] 手工验收 quickstart.md 场景 2（灌种子数据核对数字、点击穿透、周期联动、熔断徽标）

**Checkpoint**: 概览页真实数据可独立验收。

---

## Phase 5: User Story 3 - 调用日志排障（Priority: P2）

**Goal**: 日志页筛选/详情抽屉/CSV 导出接真实 recent 数据（FR-016）

**Independent Test**: quickstart.md 场景 3——组合筛选全匹配、详情抽屉字段完整、导出与页面一致、URL query 预设

### Implementation for User Story 3

- [ ] T026 [US3] console/src/features/logs/LogsPage.tsx：recent 真数据表格（时间/调用方指纹/请求模型/最终模型/状态/Token/耗时，时间倒序）；**接线 usePeriod（T019）——数据请求带 since/until，周期切换与概览/用量页联动（FR-013）**；筛选状态进 URL query（?q=&status=&caller=&model=——桑基图跳转预设复用，query 形状即 T022 的跳转契约）；客户端过滤（关键词匹配 request_id/模型/指纹 + 状态）；列格式化复用 lib/format.ts；**空数据/筛选无匹配显示空态（复用 Empty 组件，SC-008）**
- [ ] T027 [US3] console/src/features/logs/LogDetailDrawer.tsx：行点击展开右侧抽屉（原型 .drawer 样式）——request_id（复制按钮）、调用方指纹、请求/最终模型、供应商、状态、总耗时、TTFT（流式）、Token 细分、成本、重试次数、fallback 次数、错误类型（23 列中相关列全映射，FR-016）；执行时间线视觉（原型 .timeline）
- [ ] T028 [US3] console/src/lib/csv.ts（原型 download 平移）+ 日志页导出按钮（当前所见行导出，SC-005）
- [ ] T029 [US3] 手工验收 quickstart.md 场景 3

**Checkpoint**: 日志页可独立验收。

---

## Phase 6: User Story 4 - 用量与成本分析（Priority: P2）

**Goal**: 用量页三维分组聚合 + 成本明细 + 消费排条 + CSV（FR-017）

**Independent Test**: quickstart.md 场景 4——模型成本表逐行与 group_by=model 对照零误差；Token/费用视图切换

### Implementation for User Story 4

- [ ] T030 [US4] console/src/features/usage/UsagePage.tsx：指标卡（summary 全量）+ TrendChart 复用（Token/费用双视图，R-11 分桶）；**空数据显示空态（复用 Empty 组件，SC-008）**
- [ ] T031 [US4] console/src/features/usage/ModelCostTable.tsx：group_by=model 明细表（模型/请求数/输入 Token/输出 Token/成本/延迟 p50/p95——分位数空值显示 —）；CallerSpend 排条组件（group_by=caller 按成本降序 + 占比进度条）；导出报表（csv.ts 复用）
- [ ] T032 [US4] 手工验收 quickstart.md 场景 4（含 $0.00 与极小值格式化检查，FR-018）

**Checkpoint**: 用量页可独立验收。

---

## Phase 7: User Story 5 - 占位页面与整体导航（Priority: P3）

**Goal**: 其余 8 页统一占位、响应式布局（FR-019~020）

**Independent Test**: quickstart.md 场景 5——12 项导航全可达零 404、占位文案明确、窄屏折叠可用

### Implementation for User Story 5

- [ ] T033 [US5] console/src/features/placeholder/PlaceholderPage.tsx：统一占位组件（页面标题 + "该页面依赖后续接口（M3/M4）"说明 + 原型 .empty 空态样式）；路由表 8 个无数据页（供应商/模型/路由/Prompt/应用/密钥/调试/对比）挂此组件；Prompt 页占位文案注明"现有 /v1/prompts API 已具备，接入属 M3"
- [ ] T034 [US5] 响应式验收：900px 断点侧栏抽屉化（原型媒体查询已在 base.css，验证生效）；窄屏三数据页布局不破
- [ ] T035 [US5] 生产构建产物检查：`npm run build && grep -ri "mockFetch\|VITE_API_MODE" dist/` 零命中（SC-007）；mock 模式全导航走通

**Checkpoint**: 全部 12 页可达、边界诚实标注。

---

## Phase 8: Polish & Cross-Cutting Concerns

- [ ] T036 README「当前边界」登记：会话进程内存态（重启登出、多副本需 Redis——后续演进）、趋势图/流向图为 recent 采样近似（上限 1000 行）、桑基图第一版维度为指纹非应用、Playground 密钥方案（sessionStorage，M3）、生产静态托管属 M4；「快速开始」补 console 开发形态（双终端 + mock 模式）
- [ ] T037 TODO.md 第 5 项部分勾选（接入子项完成；写接口评估子项保留指向 M5+）；CHANGELOG.md「未发布」追加本特性条目
- [ ] T038 全量门禁 + quickstart 五场景终验：`make check` + `cd console && npx tsc --noEmit && npm run build` + Playwright 端到端（场景 1~5 关键断言自动化，截图留档）

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: T001 与 T002~T004 可并行（后端/前端零交集）
- **Foundational (Phase 2)**: 依赖 Phase 1；T005/T006（后端）与 T007~T010（前端）两组内部可并行
- **User Stories (Phase 3~7)**: US1 的后端任务（T011~T015）是 US2~US4 数据页的鉴权前提；US1 前端（T016~T018）依赖 T013 的端点（或 mock 先行）
- **Polish (Phase 8)**: 依赖全部故事完成

### User Story Dependencies

- **US1 (P1)**: Foundational 后即可开始——MVP
- **US2/US3/US4 (P1/P2/P2)**: 依赖 US1 后端端点 + T008/T019/T020 数据层；三者之间页面级独立（US3 的 URL query 设计被 US2 的桑基图跳转引用，先 US3 后 US2 或同步约定 query 形状均可——任务表按 US2 先行列出，T026 实现时与 T022 的跳转参数对齐）
- **US5 (P3)**: 只依赖 T009 骨架，理论可与 US2~US4 并行

### Within Each User Story

- 测试先行（US1）；模型/类型 → 服务/api 层 → 页面组装 → 手工验收
- 每个故事完成后跑 `make check`（后端故事）或 `tsc+build`（前端故事）防回归

### Parallel Opportunities

- Phase 1: T001 ∥ (T002 → T003 ∥ T004)
- Phase 2: (T005 → T006) ∥ (T007 ∥ T008 → T009 ∥ T010)
- Phase 3: T011 ∥ T012；T016 与 T013~T015 可按 mock 先行并行
- Phase 4~6: US2/US3/US4 页面任务在数据层（T008/T019/T020）就绪后可并行

---

## Parallel Example: Phase 2

```bash
# 后端组（不同文件）：
Task: "T005 AdminSessionStore in app/core/session.py"
Task: "T006 lifespan wiring in app/main.py"   # 依赖 T005，顺序执行

# 前端组（与后端组并行，不同文件）：
Task: "T007 api client in console/src/api/client.ts"
Task: "T008 keys + types in console/src/api/keys.ts + console/src/types/"
# 之后：
Task: "T009 App shell in console/src/App.tsx"
Task: "T010 mocks in console/src/mocks/"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1 Setup + Phase 2 Foundational
2. Phase 3 US1（后端三端点 + 前端登录）
3. **STOP and VALIDATE**: quickstart.md 场景 1 独立验收——此时登录体系已可单独交付

### Incremental Delivery

1. Setup + Foundational → 骨架就绪
2. +US1 → MVP（会话登录）
3. +US2 → 概览真数据（核心价值）
4. +US3 → 日志排障；+US4 → 用量分析
5. +US5 → 导航完整；Phase 8 收尾（文档/门禁/终验）

---

## Notes

- [P] tasks = different files, no dependencies
- 后端测试沿用 conftest 的 make_config/gateway_client（零真实网络，宪法 VI）；session_ttl 等新配置字段默认值不得改变既有测试行为
- 前端不建单测体系（R-12）；验收锚点 = quickstart.md 场景 + CI 门禁（tsc/build）
- 完成一个任务或逻辑分组后提交；每个 Checkpoint 停点可独立演示
