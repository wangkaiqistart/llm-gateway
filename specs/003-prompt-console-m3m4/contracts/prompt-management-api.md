# Contract: Prompt 激活与归档端点

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-001~003 | 既有 5 端点（create/list/get/render/checkpoint）形状不变，不重复

## 端点 1：激活指定版本

```
POST /v1/prompts/{prompt_id}/activate
Content-Type: application/json

{ "version": 2 }
```

| 属性 | 值 |
|---|---|
| 鉴权 | 业务 Key（Identity，与既有 prompts 端点一致） |
| version | 必填，int ≥ 1；请求体缺 version → 422 |
| 成功响应 | `200`，体为激活后的 PromptRecord（is_active=true，version=指定版本） |
| 模板不存在 | `404`，code=`prompt_not_found` |
| 版本不存在 | `404`，code=`prompt_not_found`（message 含模板 ID 与请求版本） |
| 模板已归档 | `422`，code=`prompt_archived`（归档模板冻结，激活也拒绝） |
| 幂等性 | 重复激活同一版本 → 200，状态不变 |

事务语义：`UPDATE ... SET is_active=0 WHERE id=?` 与 `UPDATE ... SET is_active=1 WHERE id=? AND version=?` 同一事务（与 create_version 的激活模式一致）。

## 端点 2：归档模板（软删除）

```
DELETE /v1/prompts/{prompt_id}
```

| 属性 | 值 |
|---|---|
| 鉴权 | Identity（业务 Key） |
| 成功响应 | `204 No Content` |
| 模板不存在 | `404`，code=`prompt_not_found` |
| 幂等性 | 重复归档 → 204（archived 已为 1，无变化） |
| 不可逆 | 无恢复端点（恢复 = 新建同内容模板，spec Assumptions） |
| 关联保留 | 不删除任何版本行；usage_events 的 prompt_id/prompt_version 引用完整保留 |

## 归档后的行为矩阵（data-model.md §1 状态机 + R-2）

| 操作 | 归档前 | 归档后 |
|---|---|---|
| GET /v1/prompts（list） | 出现 | **不出现**（过滤 archived=0） |
| GET /v1/prompts/{id}（按 ID 查） | 正常 | 正常返回（PromptRecord 含 `archived: true` 字段——响应模型新增该字段，旧客户端忽略无害） |
| POST /v1/prompts（为该 id 新建版本） | 正常 | **422** code=`prompt_archived` |
| POST /v1/prompts/{id}/render | 正常 | 正常返回（按 ID 可查历史的延伸——渲染预览历史版本仍可用） |
| 请求 gateway_prompt 引用该模板 | 正常注入 | **404** code=`prompt_not_found`，message 明确含 "archived" 与模板 ID（SC-007） |
| 激活端点 | 正常 | **422** code=`prompt_archived` |

## PromptRecord 扩展

既有响应模型追加一个字段：

```jsonc
{
  "id": "...", "version": 3, "name": "...", "description": null,
  "role": "system", "content": "...", "is_active": true,
  "created_at": "...",
  "archived": false   // 新增：模板级归档标记（list 只返回 false；get 按需返回真实值）
}
```

## 前端消费约定

- 激活/新建/归档成功 → `invalidateQueries(['prompts'])`（列表与详情一起重取，R-12）
- 归档操作必须二次确认（UI 层；后端不可逆）
- 版本历史抽屉展示每个版本 + 激活徽标 + 「激活此版本」按钮（对 archived 模板禁用全部操作）
