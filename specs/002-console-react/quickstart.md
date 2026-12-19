# Quickstart: 控制台 React 前端（M1+M2）

**Phase 1 输出** | 2026-12-20 | 端到端验证场景，对应 spec SC-001~010

## 前置

```bash
# 后端
uv sync --extra dev
export GATEWAY_ADMIN_API_KEY=gw-admin-test-key-1   # .env 或环境变量均可

# 前端（首次）
cd console && npm install && cd ..

# 种子数据（可选，用于数据页验证）：发若干业务请求或直接向 SQLite 灌量
# 最简：用 curl 打几发 chat（example 配置 primary 会 503，usage 照样记账——失败也是数据）
curl -s http://localhost:8000/v1/chat/completions -H "Authorization: Bearer any" \
  -H "Content-Type: application/json" -d '{"model":"smart","messages":[{"role":"user","content":"hi"}]}'
```

双终端开发形态：

```bash
# 终端 1：后端（8000）
make run

# 终端 2：前端 dev server（5173，proxy /v1 /admin → 8000）
cd console && npm run dev
```

无后端开发形态（mock 层）：`console/.env.development` 置 `VITE_API_MODE=mock` 后 `npm run dev`（不起后端）。

## 场景 1：会话登录全链路（SC-001 / SC-002 / SC-010）

1. 浏览器打开 `http://localhost:5173/console/` → 应只见登录屏，主界面 DOM 不存在（DevTools Elements 查 `aside` 为空）。
2. 输入错误密钥 → 红色提示「管理密钥不正确或已失效」+ 抖动；输入框保留焦点。
3. 输入正确密钥（`gw-admin-test-key-1`）→ 进入概览页。DevTools → Application → Cookies 确认 `gw_admin_session` 存在且 **HttpOnly ✓ SameSite=Strict ✓**（JS 读不到 `document.cookie` 中的它）。
4. 刷新页面 → 不出现登录屏（探活保持）。
5. curl 双通道回归：
   ```bash
   # header 通道照常（SC-010）
   curl -s http://localhost:8000/admin/routes -H "Authorization: Bearer gw-admin-test-key-1" | head -c 200
   # 从浏览器复制 Cookie 值走 Cookie 通道
   curl -s http://localhost:8000/admin/routes -H "Cookie: gw_admin_session=<步骤3的值>" | head -c 200
   ```
   两者均 200 且内容一致。
6. 防爆破（SC-001）：连续输错 5 次后第 6 次（即使正确密钥）返回 429/限速提示；等待 1 分钟恢复。
7. 登出（侧栏底部按钮）→ 回登录页；浏览器后退键 → 不回到已认证内容（守卫拦截）。
8. 重启后端（`Ctrl-C` 再 `make run`）→ 前端任意操作 → 自动跳回登录页（内存会话失效，SC 对应 Edge Case）。

## 场景 2：运行概览真数据（SC-003 / SC-004）

1. 灌 ≥ 200 条 usage 记录（脚本或循环 curl）。
2. 打开概览页，四张指标卡数值与手工核对一致：
   ```bash
   # 手工真值（按模型全量聚合的 Σ）
   curl -s "http://localhost:8000/admin/usage/summary?group_by=model" -H "Authorization: Bearer gw-admin-test-key-1"
   # 页面指标卡的请求总量应 = Σ groups[].requests；Token/成本/成功率同理
   ```
3. 流向图三列（调用方指纹/模型别名/供应商）与 `group_by=caller|model|provider` 三次查询的分组一一对应；hover 流量带高亮其余淡化。
4. 点击桑基图任一节点 → 跳转 `/console/logs` 且筛选已预设；日志页行数 = 该节点 requests 值（抽样 3 个节点核对，SC-004）。
5. 切换时间范围 24h/7d/30d → 指标卡、流向图、趋势图全部联动刷新。
6. 供应商健康度与 `/admin/routes` 的 circuits 一致（触发上游故障后熔断徽标变化）。

## 场景 3：调用日志排障（SC-005）

1. 打开日志页 → 按时间倒序、列完整（时间/调用方/请求模型/最终模型/状态/Token/耗时）。
2. 组合筛选：状态=失败 + 关键词=某指纹 → 结果全部匹配；URL 的 query 参数随筛选变化（可书签/分享）。
3. 点击含重试的行 → 详情抽屉字段完整（request_id、重试次数、fallback 次数、错误类型、耗时）。
4. 导出 CSV → 行数与页面一致、内容匹配。

## 场景 4：用量与成本（SC-006）

1. 打开用量页 → 指标卡与 summary 全量聚合一致。
2. 模型成本明细表逐行与 `group_by=model` 对照（请求数/输入 Token/输出 Token/成本/延迟分位数），误差为零。
3. 调用方消费排条按花费降序、占比 = 该组 cost / Σ cost。
4. Token↔费用视图切换、导出报表。
5. 金额格式化检查：成本 0 显示 `$0.00`、极小值不出现科学计数法（FR-018）。

## 场景 5：空态与边界（SC-008）

1. 空数据库（新 tmp 库）打开三个数据页 → 空态引导，浏览器 Console 零 error。
2. `VITE_API_MODE=mock` 无后端 → 登录流程与 12 页导航全部可走。
3. 生产产物检查（SC-007）：
   ```bash
   cd console && npm run build && grep -ri "mockFetch\|VITE_API_MODE" dist/ ; echo "exit=$?"
   # 期望：零命中（exit=1）
   ```

## 收尾门禁

```bash
make check                                   # 后端三绿（覆盖率 ≥ 85%）
cd console && npx tsc --noEmit && npm run build   # 前端门禁（SC-009）
```
