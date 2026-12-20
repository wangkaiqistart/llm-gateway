# Tasks: Prompt 管理补全与控制台 M3+M4

**Input**: Design documents from `/specs/003-prompt-console-m3m4/`

**Prerequisites**: plan.md ✅, spec.md ✅, research.md ✅, data-model.md ✅, contracts/ ✅, quickstart.md ✅

**Tests**: 宪法要求新增网关行为必须有端到端测试——US1（后端两端点）与 US6 的 config/SPA 行为含测试任务（先写失败测试）；前端验收走 quickstart.md 的 Playwright 场景，不建前端单测体系（延续 specs/002 R-12）。

**Organization**: 按 spec.md 的 6 个用户故事组织。US1（激活/归档）是 US3（Prompt 页）的后端前置；US6 的 SPA 挂载是部署闭环核心。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (e.g. US1, US2, US3)
- Include exact file paths in descriptions

## Path Conventions

- 后端：`app/`、`tests/`（仓库根）；前端：`console/src/`；部署：仓库根 `Dockerfile`

---

## Phase 1: Setup（共享基础）

**Purpose**: 迁移 v2 + 配置开关位 + 前端 API 层地基

- [x] T001 在 app/core/migration.py 的 MIGRATIONS 追加 v2：`ALTER TABLE prompts ADD COLUMN archived INTEGER NOT NULL DEFAULT 0`（data-model.md §1：模板级归档标记，存量库推进零数据变更）；沿用既有迁移头注释风格写中文注释块（归档语义引用 R-1）
- [x] T002 [P] 在 app/config.py 的 ConsoleConfig 追加 `enabled: bool = True`（SPA 托管开关，关闭时不注册挂载路由，FR-013）；gateway.example.yaml 的 console 段补 `enabled` 注释行
- [x] T003 [P] console/src/api/prompts.ts：既有 5 端点（list/get/create/render，形状对照 app/schemas.py PromptRecord）+ 新增 activate（POST /v1/prompts/{id}/activate）/archive（DELETE /v1/prompts/{id}）封装；PromptRecord 类型补 `archived: boolean` 字段（契约 prompt-management-api.md「PromptRecord 扩展」）；api/keys.ts 补 prompts key 工厂（R-12 失效约定）

**Checkpoint**: `make check` 三绿（迁移 v2 对存量测试零破坏——默认值即现行为）。

---

## Phase 2: User Story 1 - Prompt 版本激活与归档（Priority: P1）🎯 MVP

**Goal**: 激活/归档两端点 + 归档语义矩阵全链路（FR-001~004）

**Independent Test**: quickstart.md 场景 1——建 v1/v2/v3 激活 v1 渲染验证、归档后列表/查询/引用/建版本四路行为、幂等与 404

### Tests for User Story 1（先写、确认失败）

- [x] T004 [P] [US1] 新建 tests/test_prompt_management.py：(a) 建 v1/v2/v3 后 activate v1 → 200 且 get(id, 1).is_active、get(id, 3) 非 active；重复 activate v1 → 200 幂等；(b) activate 不存在版本 → 404 prompt_not_found；(c) DELETE 归档 → 204、重复 → 204；归档后 list 不含该 id、get(id) 返回 archived=true；(d) 归档后 create_version 同 id → 422 prompt_archived；(e) 归档后 chat 请求 gateway_prompt 引用 → 404 且 message 含 "archived"（SC-007）；(f) 归档前发过引用该模板的请求 → usage_events 的 prompt_id 关联仍可查（SC-002）。对照 contracts/prompt-management-api.md 行为矩阵

### Implementation for User Story 1

- [x] T005 [US1] app/services/prompts.py：`activate(prompt_id, version)`（事务内双语句：清 is_active + 置目标版本，rowcount=0 → 404；R-3）、`archive(prompt_id)`（UPDATE archived=1，模板不存在 → 404，幂等）；`list()` 过滤 archived=0；`get()` SELECT 补 archived 列；`create_version()` 前置检查 archived → 422 code=prompt_archived（R-2 语义矩阵）
- [x] T006 [US1] app/schemas.py：PromptRecord 追加 `archived: bool = False`（旧客户端忽略无害）；app/api/routes.py 挂两个端点：`POST /v1/prompts/{id}/activate`（请求体 `{version: int}`，Identity 鉴权）与 `DELETE /v1/prompts/{id}`（204，Identity）
- [x] T007 [US1] app/services/gateway.py 的 prepare_body：render 前 get 到 archived 模板 → 抛 404 prompt_not_found 且 message 含 "archived" 与模板 ID（渲染入口拦截，R-2；render 自身保留按 ID 可查语义供预览）
- [x] T008 [US1] 运行 T004 至全绿；全量 `make check`（既有 prompts 测试零回归）

**Checkpoint**: 后端 MVP 达成——curl 可完整走通激活/归档语义（quickstart 场景 1）。

---

## Phase 3: User Story 3 - 控制台 Prompt 页全功能（Priority: P1）

**Goal**: 列表/版本历史/新建/渲染预览/激活回滚/归档的完整 UI（FR-006）

**Independent Test**: quickstart.md 场景 2 第 2 步——页面完成「新建 → 预览（含缺变量错误）→ 新建 v2 → 激活回 v1 → 归档」全流程

- [x] T009 [US3] console/src/features/prompts/PromptsPage.tsx：模板库列表（名称/当前激活版本/更新时间，list 数据按 id 分组取激活行）+ 新建表单（DrawerShell 复用：名称/描述/角色 select/内容 textarea，变量用 {{ var }} 占位提示）；mutation 成功 → invalidateQueries(['prompts'])（R-12）
- [x] T010 [US3] console/src/features/prompts/PromptDetailDrawer.tsx：版本历史抽屉（该 id 全版本列表 + 激活徽标 + 每版本内容查看）+ 「激活此版本」按钮（activate mutation，成功后徽标移动无刷新）+「归档」按钮（二次确认弹层，归档后列表即时消失）；归档模板的抽屉禁用全部操作
- [x] T011 [US3] 渲染预览：抽屉内「渲染预览」面板——从模板 content 解析 {{ var }} 占位动态生成变量输入框 + render 调用展示结果；422 错误（缺变量/语法错）原样展示后端 message（FR-006 场景 6）
- [x] T012 [US3] console/src/mocks/ 扩展：prompts 系列 mock handler（含 activate/archive/422 分支），mock 模式可全流程演示

**Checkpoint**: Prompt 页可独立验收（依赖 T005/T006 端点或 mock 先行）。

---

## Phase 4: User Story 2 - 路由页真数据（Priority: P2）

**Goal**: 链式卡片 + 熔断徽标只读页（FR-005）

**Independent Test**: quickstart.md 场景 2 第 1 步——卡片与配置一致、熔断徽标实时、只读标注

- [x] T013 [US2] console/src/features/routes/RoutesPage.tsx：routesStatusKey 数据（已有 api/routes.ts）——每别名一张卡片（策略徽标 + 路由链 [供应商/真实模型/权重] + 主备连线视觉复用原型 .chain/.target 样式）；页头熔断徽标区（每供应商 StatusTag：正常/熔断打开 + 连续失败计数）；30s 轮询；页头「只读 · 修改需编辑 gateway.yaml 并重启」标注

**Checkpoint**: 路由页可独立验收。

---

## Phase 5: User Story 4 - Playground 流式调试（Priority: P2）

**Goal**: SSE 流式对话 + 参数面板 + 密钥会话内存（FR-007）

**Independent Test**: quickstart.md 场景 2 第 3 步——逐字流式、路由/Token/耗时回显、密钥刷新保留关标签页消失

- [x] T014 [P] [US4] console/src/lib/sse.ts：`parseSseStream(res, onDelta, onDone)` ——ReadableStream 按 `\n\n` 分帧、`data: [DONE]` 终止、delta.content 增量回调、末帧 usage 回调（R-7；后端 chunk 格式对照 app/services/gateway.py stream 的 SSE 输出）
- [x] T015 [P] [US4] console/src/hooks/usePlaygroundKey.ts：sessionStorage['gw-playground-key'] 读写 hook（刷新保留/关标签页消失，R-8）+ 未配置时调用方禁发
- [x] T016 [US4] console/src/api/chat.ts：`streamChat(key, body, callbacks)`——fetch POST /v1/chat/completions（stream:true，Authorization: Bearer 业务密钥，不走 Cookie 通道）+ sse.ts 消费；错误分支（401/429/上游错）抛 ApiError 语义
- [x] T017 [US4] console/src/features/playground/PlaygroundPage.tsx：聊天 split 布局（原型 .chat/.thread/.bubble/.compose 样式平移）——左侧对话（逐字流式渲染 + 多轮上下文 + 完成后小字回显命中模型/Token/耗时，数据来自末帧 usage + 响应头 X-Request-ID）；右侧参数面板（模型别名 select[来自 /v1/models]/Prompt 模板 select[来自 prompts list，触发 gateway_prompt]/温度滑块[原型 .toggle]）+ 密钥输入（type=password + 「仅存本浏览器会话」提示）；mock 模式模拟逐字输出（延迟 50ms/字）
- [x] T018 [US4] 手工验收 quickstart 场景 2 第 3 步（含密钥生命周期验证）

**Checkpoint**: Playground 可独立验收。

---

## Phase 6: User Story 5 - 模型对比（Priority: P3）

**Goal**: 三目标并行对比页（FR-008）

**Independent Test**: quickstart.md 场景 2 第 4 步——三卡并行独立完成、非法目标提交前拦截

- [x] T019 [US5] console/src/features/compare/ComparePage.tsx：测试消息 textarea + 三个目标选择器（数据来自 /v1/models：别名与展开项[锁定形式 id]下拉 + 可手输；提交前对照同响应校验，R-9）+「开始对比」→ `Promise.allSettled` 三路非流式 chat（复用 chat.ts 的非流式分支或独立 fetch；各自计时）；结果三卡并排（回复/耗时/Token/预估成本[前端按 config pricing 算或显示 —]/命中模型）；失败卡显示错误（原型 .compareCard 风格）；mock 模式三路模拟（不同延迟）

**Checkpoint**: 对比页可独立验收。

---

## Phase 7: User Story 6 - 配置端点 + 只读页 + 部署闭环（Priority: P2）

**Goal**: /admin/config 脱敏端点、三页只读化、Docker 多阶段 + SPA 挂载（FR-010~015）

**Independent Test**: quickstart.md 场景 3/4/5——脱敏零命中、compose 一条命令出完整产品、深链接刷新、缓存头、开关降级、源码布局探测

### Tests for User Story 6（先写、确认失败）

- [x] T020 [P] [US6] 新建 tests/test_config_endpoint.py：(a) GET /admin/config 200 且响应含 service_name/providers/models/pricing/console 段（对照 contracts/config-api.md 形状）；(b) **脱敏断言**：make_config 注入已知明文密钥（test-key/upstream-a 等）→ 响应全文以这些字面量检索零命中（SC-003）；api_key_masked 为空串或 ***+尾4 位形态；(c) 非 admin → 401；(d) Cookie 通道可用（复用 specs/002 会话测试模式）
- [x] T021 [P] [US6] 新建 tests/test_spa.py：(a) 构建 dist 后（测试里用 tmp 假 dist：index.html + assets/app-abc123.js）GET /console/ → 200 HTML；(b) GET /console/logs?model=x → 200 且返回 index.html（SPA 回退）；(c) GET /console/assets/app-abc123.js → 200 且 Cache-Control 含 max-age=31536000+immutable；(d) GET /console/ 的 Cache-Control 含 no-cache；(e) /v1/models、/admin/routes、/metrics 不受 catch-all 影响（正常 API 响应）；(f) console.enabled=false → /console 全部 404；(g) dist 缺失 → 404 且 API 正常；(h) 路径逃逸 GET /console/../app/config.py → 404/400（resolve 检查）

### Implementation for User Story 6

- [x] T022 [US6] app/api/routes.py：`GET /admin/config`（AdminIdentity）——新建 SanitizedConfig 响应模型（白名单字段集见 data-model.md §2：api_key_masked=***尾4位/空、api_keys 只报数量、providers/models/pricing/运行参数摘要；R-4 白名单原则：模型显式声明，新配置字段默认不进响应）
- [x] T023 [US6] 新建 app/api/spa.py：dist 路径探测（`/app/console/dist` → 仓库根推导，plan 部署契约第 1 条）+ `GET /console/{path:path}` catch-all（路径 resolve 安全检查 → 文件命中返回 FileResponse[assets/* 加 immutable 长缓存头，其余 no-cache]→ 回退 index.html[no-cache]，R-5/R-11）；产物缺失 + enabled=true → logger.warning 后恒 404；app/main.py 在 include_router 之后注册（R-6 顺序），enabled=false 不注册
- [x] T024 [US6] 前端三页只读化：console/src/api/config.ts 封装 + ProvidersPage（名称/地址/启用/密钥打码 + 只读标注）/ ModelsPage（别名展开路由与价格）/ settingsPage 配置只读区（替换 M2 占位文案）；「配置来自 gateway.yaml，修改需编辑并重启」统一标注（FR-011）；mock handler 补 config
- [x] T025 [US6] Dockerfile 多阶段改造：阶段 1 `node:22-slim AS console-build`（COPY console/package*.json → npm ci → COPY console/ → npm run build，层缓存友好）；阶段 2 既有 python 段追加 `COPY --from=console-build /console/dist /app/console/dist`（plan 部署契约第 4 条）；.dockerignore 确认 console/node_modules 与 console/dist 排除（构建上下文瘦身，源 dist 由阶段内构建产出）
- [x] T026 [US6] 运行 T020/T021 至全绿；`docker compose up --build` 全链路验收 quickstart 场景 4（登录→12 页→深链接刷新→缓存头→API 共存）与场景 5（源码布局 make console-build + make run 同 200）
- [x] T027 [US6] Playwright 端到端：M3 四页（路由卡片/Prompt 全流程/Playground 流式与密钥生命周期/对比三卡）+ M4（config 页脱敏展示、深链接刷新）走查，截图留档

**Checkpoint**: 一条 docker compose up 出完整产品——控制台全线闭环。

---

## Phase 8: Polish & Cross-Cutting Concerns

- [x] T028 README：控制台章节更新（M3/M4 能力：四页新功能、单镜像部署、/console 访问）；「当前边界」登记：归档不可逆与引用语义、Playground 密钥会话内存、镜像内前后端同源构建（无独立前端版本号）、SPA 回退仅限 /console 前缀；quickstart 形态补 docker compose 一键
- [x] T029 TODO.md 第 6 项勾选（Prompt 管理缺口完成）；CHANGELOG「未发布」追加本特性条目
- [x] T030 全量门禁终验：`make check`（覆盖率 ≥ 85%）+ `cd console && npx tsc --noEmit && npm run build` + 产物 mock 零命中（延续 specs/002 SC-007 口径）+ quickstart 五场景关键断言自动化

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 Setup**: T001/T002/T003 三者不同文件可并行
- **US1（Phase 2）**: 依赖 T001（archived 列）；测试 T004 先行
- **US3（Phase 3）**: 依赖 US1 端点（T005/T006）或 mock 先行（T012 可提前）
- **US2/US4/US5（Phase 4~6）**: 只依赖既有 API 与 M2 前端地基，三者页面级独立可并行；US4 的 T014/T015 可与任何任务并行
- **US6（Phase 7）**: config 端点（T022）与 SPA（T023）互相独立；前端三页（T024）依赖 T022；Docker（T025）依赖 T023
- **Polish（Phase 8）**: 依赖全部故事完成

### User Story Dependencies

- **US1 (P1)**: 依赖 Phase 1——MVP（curl 可验收的激活/归档）
- **US3 (P1)**: 依赖 US1 后端
- **US2 (P2)**: 无依赖（数据端点已存在）
- **US4 (P2)**: 无后端依赖（SSE 通道已存在）
- **US5 (P3)**: 无后端依赖（依赖 US4 的 chat.ts 基建）
- **US6 (P2)**: config/SPA 两条线独立推进，Docker 收口

### Within Each User Story

- 测试先行（US1/US6 后端部分）；服务层 → 端点 → 页面 → 验收
- 每个故事完成后跑对应门禁防回归

### Parallel Opportunities

- Phase 1: T001 ∥ T002 ∥ T003
- Phase 5: T014 ∥ T015 → T016 → T017
- Phase 7: T020 ∥ T021（测试）→ T022 ∥ T023 → T024 / T025
- Phase 4~6 三页可与 Phase 7 前端线并行（不同 feature 目录）

---

## Parallel Example: Phase 7

```bash
# 测试先行（两文件并行）：
Task: "T020 config endpoint tests in tests/test_config_endpoint.py"
Task: "T021 SPA serving tests in tests/test_spa.py"
# 实现（两文件并行）：
Task: "T022 GET /admin/config in app/api/routes.py"
Task: "T023 SPA hosting in app/api/spa.py + app/main.py"
# 之后：
Task: "T024 frontend config pages in console/src/"
Task: "T025 Dockerfile multi-stage"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1 Setup → Phase 2 US1 → **STOP and VALIDATE**: quickstart 场景 1 独立验收

### Incremental Delivery

1. Setup → US1（激活/归档后端 MVP）
2. +US3 → Prompt 页全功能
3. +US2 → 路由页；+US4 → Playground；+US5 → 对比页（三者可乱序/并行）
4. +US6 → config 端点 + SPA + Docker：**控制台全线闭环**
5. Phase 8 收尾

---

## Notes

- [P] tasks = different files, no dependencies
- 迁移 v2 发布后不可修改（宪法迁移纪律）；后续对 prompts 表的变更走 v3
- 后端测试零真实网络（宪法 VI）；Playground E2E 用 example 配置的上游（会失败但记账——流式错误分支也是验收内容）或 mock
- 完成一个任务或逻辑分组后提交；每个 Checkpoint 停点可独立演示
