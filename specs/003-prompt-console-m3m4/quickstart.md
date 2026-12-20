# Quickstart: Prompt 管理补全与控制台 M3+M4

**Phase 1 输出** | 2026-12-20 | 端到端验证场景，对应 spec SC-001~010

## 前置

```bash
uv sync --extra dev && cd console && npm install && cd ..
export GATEWAY_ADMIN_API_KEY=gw-admin-test-key-1
export GATEWAY_API_KEY=test-key          # Playground 用业务密钥
# 双终端开发形态同 specs/002（make run + make console-dev）
```

## 场景 1：Prompt 版本激活与归档（SC-001 / SC-002 / SC-007）

```bash
# 建 v1/v2/v3（activate 默认 true，每次创建即激活）
for i in 1 2 3; do
  curl -s -X POST http://localhost:8000/v1/prompts -H "Authorization: Bearer test-key" \
    -H "Content-Type: application/json" \
    -d "{\"id\":\"demo-tpl\",\"name\":\"演示\",\"role\":\"system\",\"content\":\"版本${i}的内容 {{ lang }}\"}"
done
# 激活回 v1
curl -s -X POST http://localhost:8000/v1/prompts/demo-tpl/activate \
  -H "Authorization: Bearer test-key" -H "Content-Type: application/json" -d '{"version":1}'
# → 200，is_active=true, version=1；重复执行 → 仍 200（幂等）
# 激活不存在版本 → 404 prompt_not_found
# 发请求验证渲染 v1 内容（SC-001，连续 5 次）：
curl -s http://localhost:8000/v1/chat/completions -H "Authorization: Bearer test-key" \
  -H "Content-Type: application/json" \
  -d '{"model":"smart","messages":[{"role":"user","content":"hi"}],"gateway_prompt":{"id":"demo-tpl","variables":{"lang":"Python"}}}'
# 归档：
curl -s -X DELETE http://localhost:8000/v1/prompts/demo-tpl -H "Authorization: Bearer test-key"
# → 204；重复 → 204（幂等）
# 归档后：list 不含 demo-tpl；按 ID get 返回 archived=true；
# 再发 gateway_prompt 引用 → 404 且 message 含 archived（SC-007）；
# 为归档模板建新版本 → 422 prompt_archived；
# 历史用量记录的 prompt_id=prompt_tutorial 关联仍可查（SC-002）
```

## 场景 2：控制台 M3 四页（浏览器）

1. **路由页**：打开 /console/routes——每个别名一张链式卡片（主备/权重/策略与配置一致）；熔断徽标与 /admin/routes 的 circuits 一致；页头有只读标注（FR-005）。
2. **Prompt 页**：/console/prompts——新建模板（含变量）→ 列表即时出现；打开版本历史抽屉 → 查看各版本内容；渲染预览填示例变量 → 所见即所得；缺变量 → 显示后端 422 错误文案；激活旧版本 → 徽标移动无刷新；归档（二次确认）→ 列表消失（FR-006 / SC-002 的 UI 侧）。
3. **Playground**：/console/playground——未配密钥点发送 → 提示先配置；粘贴 test-key（提示「仅存本浏览器会话」）→ 发消息 → **逐字流式输出**、完成后显示命中的供应商/模型、Token、耗时（SC-005：3s 内出首字）；刷新页面 → 密钥保留、对话历史清空（页内状态）；关闭标签页重开 → 密钥消失（FR-007）。
4. **模型对比**：/console/compare——从下拉选三个不同锁定目标 → 开始对比 → 三卡并行加载各自独立完成；其中填一个不存在的目标 → 提交前校验拦截（FR-008 / SC-006：总耗时 ≈ 最慢单路）。

## 场景 3：配置端点与只读页（SC-003）

```bash
# 脱敏断言：以配置里的明文密钥检索响应，零命中
curl -s http://localhost:8000/admin/config -H "Authorization: Bearer gw-admin-test-key-1" > /tmp/cfg.json
grep -c "test-key\|gw-admin-test-key-1\|upstream" /tmp/cfg.json   # → 0（尾 4 位除外不命中全文）
python3 -m json.tool /tmp/cfg.json | head -30                      # api_key_masked 形态确认
```

浏览器：/console/providers（密钥打码 + 只读标注）、/console/models（路由与价格）、/console/settings（配置只读区替换 M2 占位）。

## 场景 4：单镜像完整产品（SC-004 / SC-008 / SC-010）

```bash
docker compose up --build -d
# 完整链路：
open http://localhost:8000/console/          # 登录页
# → 登录 → 12 页全部可达 → 深链接刷新：
curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/console/logs    # → 200（SPA 回退，非 404）
curl -s http://localhost:8000/healthz                                        # API 不受影响
# 缓存头验证（SC-010）：
curl -sI http://localhost:8000/console/assets/index-*.js | grep -i cache     # → max-age=31536000, immutable
curl -sI http://localhost:8000/console/ | grep -i cache                      # → no-cache
# 开关与降级（SC-008）：gateway.yaml 置 console.enabled=false 重启 → /console 404、API 正常
```

## 场景 5：源码布局探测（FR-015 / SC-004 补充）

```bash
make console-build   # 仓库根产出 console/dist
make run             # 不起 docker
curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/console/    # → 200（同一探测逻辑）
```

## 收尾门禁

```bash
make check                                          # 后端三绿（含新端点测试，覆盖率 ≥ 85%）
cd console && npx tsc --noEmit && npm run build     # 前端门禁
```
