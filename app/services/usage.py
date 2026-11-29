# ============================================================================
# 用量记录模块：把每次请求的 Token 用量、成本、延迟、重试与错误信息写进 SQLite，
# 同时负责保存和查询流式检查点（stream checkpoint）。
#
# 在整体架构中的位置：
#   GatewayService 在处理请求的过程中不断填充一个 UsageEvent 对象，
#   请求结束时（无论成功、失败还是被取消，都在 finally 中）调用 record() 写入一行记录。
#   GET /admin/usage 通过 recent() 查询最近的记录；
#   GET /v1/streams/{request_id}/checkpoint 通过 get_checkpoint() 查询检查点。
#
# 并发写入说明：
#   - 每个方法都单独打开、关闭一个 aiosqlite 连接（aiosqlite 把 SQLite 操作放到后台线程执行，
#     不会阻塞事件循环）。连接用完就关，实现简单，代价是每次都有建立连接的开销。
#   - SQLite 同一时刻只允许一个写入者，多个并发写入由 SQLite 的文件锁排队；
#     等锁超过默认超时（5 秒）会抛出 "database is locked" 错误。
#   - 调用方用 _record_usage_safely / _save_checkpoint_safely 包装调用，写入失败只记日志，
#     不影响已经返回给客户端的业务结果。
# ============================================================================

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from app.config import GatewayConfig


# 一次请求的用量记录，字段与 usage_events 表的列一一对应（metadata 对应 metadata_json 列）。
@dataclass
class UsageEvent:
    # 网关生成的请求 ID，格式为 req_<32 位十六进制>，同时也是表的主键
    request_id: str
    # 调用方身份指纹（API Key 或 IP 的 SHA-256 前 16 位），不保存明文 Key
    api_key_hash: str
    # 客户端调用的网关接口：/v1/chat/completions 或 /v1/responses
    endpoint: str
    # 客户端请求的模型别名
    requested_model: str
    # 最终处理请求的供应商；所有路由都失败时可能为 None
    provider: str | None = None
    # 最终使用的上游真实模型名；计算成本时按它查价格表
    upstream_model: str | None = None
    # 是否为流式请求
    stream: bool = False
    # 请求结果：success（成功）/ error（失败）/ cancelled（客户端中途断开）
    status: str = "success"
    # 返回给客户端的状态码；499 是业界惯例（源自 Nginx），表示客户端主动关闭了连接
    status_code: int = 200
    # 输入 Token 数（包含命中缓存的部分）
    input_tokens: int = 0
    # 输出 Token 数
    output_tokens: int = 0
    # 输入中命中提示词缓存的 Token 数
    cached_tokens: int = 0
    # 本次请求的成本，单位美元
    cost_usd: float = 0
    # 总耗时（毫秒），从网关开始处理到请求结束
    latency_ms: float = 0
    # 首 Token 延迟 TTFT（Time To First Token，毫秒）：流式请求从开始到收到第一块数据的耗时；
    # 非流式请求没有这个指标，为 None
    first_token_ms: float | None = None
    # 重试次数：包括同一路由的退避重试和结构化输出的修复重试
    retries: int = 0
    # 故障转移次数：成功的路由在候选列表中的下标，0 表示首选路由就成功了
    fallbacks: int = 0
    # 失败时的错误类型和错误信息
    error_type: str | None = None
    error_message: str | None = None
    # 本次请求使用的 Prompt 模板 ID 和版本，便于按模板版本统计效果和成本
    prompt_id: str | None = None
    prompt_version: int | None = None
    # 扩展元数据，以 JSON 字符串形式存进 metadata_json 列
    metadata: dict[str, Any] | None = None


class UsageRepository:
    # 参数：
    #   database_path  SQLite 文件路径（与 PromptRepository 共用）
    #   config         网关配置，计算成本时需要读取其中的 pricing 价格表
    def __init__(self, database_path: str, config: GatewayConfig) -> None:
        self.database_path = database_path
        self.config = config

    # 建表和建索引（应用启动时调用，IF NOT EXISTS 保证可以重复执行）。
    # usage_events 表：每次请求一行，共 23 列，含义见上面 UsageEvent 的字段注释。
    #   - SQLite 没有布尔类型，stream 列用 INTEGER 存 0/1
    #   - created_at 存 ISO 8601 格式的 UTC 时间字符串。这种格式按字符串排序就等于按时间排序，
    #     所以 ORDER BY created_at 能得到正确的时间顺序
    #   - 索引 idx_usage_created：加速“按时间倒序取最近 N 条”的查询
    #   - 索引 idx_usage_model：加速“按模型别名统计用量”这类查询
    # stream_checkpoints 表：每个流式请求一行，保存已生成的文本，可以反复覆盖更新。
    #   status 取值为 streaming（进行中）、success、error、cancelled
    async def initialize(self) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_events (
                    request_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    api_key_hash TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    requested_model TEXT NOT NULL,
                    provider TEXT,
                    upstream_model TEXT,
                    stream INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    cached_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    latency_ms REAL NOT NULL,
                    first_token_ms REAL,
                    retries INTEGER NOT NULL,
                    fallbacks INTEGER NOT NULL,
                    error_type TEXT,
                    error_message TEXT,
                    prompt_id TEXT,
                    prompt_version INTEGER,
                    metadata_json TEXT
                )
                """
            )
            await db.execute("CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_events(created_at)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_usage_model ON usage_events(requested_model)")
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS stream_checkpoints (
                    request_id TEXT PRIMARY KEY,
                    api TEXT NOT NULL,
                    model TEXT NOT NULL,
                    status TEXT NOT NULL,
                    content TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.commit()

    # 计算一次请求的成本（美元）。
    # 参数：
    #   model          上游真实模型名（不是别名），用来查 pricing 价格表
    #   input_tokens   输入 Token 总数（包含命中缓存的部分）
    #   output_tokens  输出 Token 数
    #   cached_tokens  输入中命中缓存的 Token 数
    # 返回值：成本，保留 10 位小数；模型没有配置价格时返回 0
    # 计算公式：
    #   成本 = (输入 - 缓存) × 输入单价 / 100万
    #        + 缓存 × 缓存单价（未配置时用输入单价）/ 100万
    #        + 输出 × 输出单价 / 100万
    # 例：输入 10、输出 5、无缓存，输入单价 3、输出单价 4 → 10×3/1e6 + 5×4/1e6 = 0.00005
    def calculate_cost(
        self, model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0
    ) -> float:
        price = self.config.pricing.get(model)
        if price is None:
            return 0
        # 未命中缓存的输入 Token 数；用 max(0, ...) 防止上游数据异常（缓存数大于输入数）时出现负数
        fresh_input = max(0, input_tokens - cached_tokens)
        cached_rate = price.cached_input_per_million
        cost = fresh_input * price.input_per_million / 1_000_000
        cost += (
            cached_tokens * (cached_rate if cached_rate is not None else price.input_per_million) / 1_000_000
        )
        cost += output_tokens * price.output_per_million / 1_000_000
        # 单次请求的成本通常很小（如 0.00005），保留 10 位小数，既不丢精度，又能消掉浮点运算的尾差
        return round(cost, 10)

    # 写入一条用量记录。
    # 参数 event：已填充完毕的 UsageEvent
    # 可能抛出：aiosqlite / sqlite3 的数据库异常（调用方会捕获并只记日志）
    async def record(self, event: UsageEvent) -> None:
        # asdict 把 dataclass 转成普通字典，方便按字段名取值
        values = asdict(event)
        # 记录时间统一用 UTC，避免服务器时区不同导致排序和统计混乱
        created_at = datetime.now(timezone.utc).isoformat()
        # metadata 是字典，SQLite 不能直接存，序列化成 JSON 字符串；
        # 为空（None 或空字典）时存 NULL
        metadata_json = json.dumps(values.pop("metadata"), ensure_ascii=False) if event.metadata else None
        async with aiosqlite.connect(self.database_path) as db:
            # INSERT OR REPLACE：主键 request_id 已存在时先删旧行再插入新行，所以同一请求重复写入也不会报错。
            # 23 个 ? 占位符按建表时的列顺序依次对应，元组里值的顺序必须和列顺序完全一致
            await db.execute(
                "INSERT OR REPLACE INTO usage_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    values["request_id"],
                    created_at,
                    values["api_key_hash"],
                    values["endpoint"],
                    values["requested_model"],
                    values["provider"],
                    values["upstream_model"],
                    int(values["stream"]),
                    values["status"],
                    values["status_code"],
                    values["input_tokens"],
                    values["output_tokens"],
                    values["cached_tokens"],
                    values["cost_usd"],
                    values["latency_ms"],
                    values["first_token_ms"],
                    values["retries"],
                    values["fallbacks"],
                    values["error_type"],
                    values["error_message"],
                    values["prompt_id"],
                    values["prompt_version"],
                    metadata_json,
                ),
            )
            await db.commit()

    # 查询最近的用量记录，供 GET /admin/usage 使用。
    # 参数 limit：返回条数，最多 1000 条
    # 返回值：字典列表，按创建时间倒序（最新的排在前面）；stream 列是 0/1，metadata_json 是 JSON 字符串
    async def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.database_path) as db:
            # 让查询结果可以按列名访问，dict(row) 能直接得到 {列名: 值}
            db.row_factory = aiosqlite.Row
            # 接口层已经用 Query(le=1000) 限制过，这里再用 min 兜底一次，防止内部调用传入过大的值
            cursor = await db.execute(
                "SELECT * FROM usage_events ORDER BY created_at DESC LIMIT ?", (min(limit, 1000),)
            )
            rows = await cursor.fetchall()
        # 在 with 块外面转换：此时连接已关闭，但 fetchall 已经把数据全部取到内存里了
        return [dict(row) for row in rows]

    # 保存（新建或覆盖）一个流式检查点。
    # 参数：
    #   request_id  请求 ID（主键）
    #   api         "chat" 或 "responses"
    #   model       客户端请求的模型别名
    #   status      streaming（流式进行中）或最终状态 success / error / cancelled
    #   content     到目前为止累计生成的文本（已按 max_chars 截断）
    # 流式过程中会按 flush_interval_seconds 的间隔反复调用，请求结束时再调用一次写入最终状态。
    async def save_checkpoint(
        self,
        request_id: str,
        api: str,
        model: str,
        status: str,
        content: str,
    ) -> None:
        updated_at = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.database_path) as db:
            # upsert（有则更新、无则插入）：第一次插入新行；request_id 已存在时触发
            # ON CONFLICT 分支，只更新 status、content、updated_at 三列。
            # excluded 是 SQLite 的特殊表名，指“这次本来要插入的那行值”。
            # 与 INSERT OR REPLACE 不同，它不会删除旧行，api、model 等不变的列会保留。
            await db.execute(
                """
                INSERT INTO stream_checkpoints(request_id, api, model, status, content, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(request_id) DO UPDATE SET
                    status = excluded.status,
                    content = excluded.content,
                    updated_at = excluded.updated_at
                """,
                (request_id, api, model, status, content, updated_at),
            )
            await db.commit()

    # 查询流式检查点。
    # 参数 request_id：请求 ID（客户端可以从流式响应头 X-Request-ID 拿到）
    # 返回值：检查点字典；不存在时返回 None（接口层会转成 404）
    async def get_checkpoint(self, request_id: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.database_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT request_id, api, model, status, content, updated_at "
                "FROM stream_checkpoints WHERE request_id = ?",
                (request_id,),
            )
            row = await cursor.fetchone()
        return dict(row) if row else None


# 从上游响应中提取 Token 用量，同时兼容两种 API 的字段名。
# 参数 payload：上游响应体（非流式的完整响应，或流式中的某一个事件）
# 返回值：(输入 Token 数, 输出 Token 数, 缓存命中 Token 数)；没有 usage 字段时全部返回 0
# 字段对照：
#   Chat Completions：usage.prompt_tokens / completion_tokens / prompt_tokens_details.cached_tokens
#   Responses API：   usage.input_tokens  / output_tokens     / input_tokens_details.cached_tokens
def usage_from_payload(payload: dict[str, Any]) -> tuple[int, int, int]:
    # "or {}" 同时处理 usage 字段缺失和值为 null 两种情况
    usage = payload.get("usage") or {}
    # 先找 Chat 的字段名，找不到再找 Responses 的字段名；
    # 末尾的 "or 0" 把 None 转成 0，int() 把字符串形式的数字转成整数
    input_tokens = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
    output_tokens = int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
    details = usage.get("prompt_tokens_details", usage.get("input_tokens_details", {})) or {}
    cached_tokens = int(details.get("cached_tokens", 0) or 0)
    return input_tokens, output_tokens, cached_tokens
