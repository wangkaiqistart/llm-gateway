# ============================================================================
# Prompt 模板模块：在 SQLite 中存储带版本号的 Prompt 模板，并用 Jinja2 沙箱渲染。
#
# 版本管理模型：
#   - 一个模板由 id 标识，每次“创建”都会生成一个新版本（version 从 1 开始递增），旧版本永远保留，
#     方便回溯、对比效果，以及随时把调用固定到某个历史版本。
#   - 同一个 id 同一时间最多只有一个“激活版本”（is_active=1）；请求里不指定 version 时就用它。
#   - 切换激活版本的方式：创建新版本时传 activate=True（默认值），旧的激活版本会自动失效。
#     本模块没有单独的“激活某个旧版本”接口。
#
# 在整体架构中的位置：
#   - /v1/prompts 系列接口直接调用本模块做增查和渲染预览
#   - GatewayService.prepare_body 在转发请求前，根据请求里的 gateway_prompt 调用 render()，
#     把渲染结果注入 messages 或 instructions
# ============================================================================

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

# StrictUndefined：模板引用了未传入的变量时直接报错，而不是悄悄渲染成空字符串
# SandboxedEnvironment：Jinja2 的沙箱环境，限制模板里能访问的属性和方法
import aiosqlite
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment

from app.core.errors import GatewayError
from app.schemas import PromptCreate, PromptRecord


class PromptRepository:
    # 参数 database_path：SQLite 数据库文件路径（与 UsageRepository 共用同一个文件）
    def __init__(self, database_path: str) -> None:
        self.database_path = database_path
        # 为什么必须用沙箱：模板内容是通过 HTTP 接口提交的，属于不可信输入。
        # 普通 Jinja2 环境下，模板可以写 {{ ''.__class__.__mro__[1].__subclasses__() }} 这类表达式，
        # 一路访问到 Python 内部对象，最终执行任意代码，这种攻击叫服务端模板注入（SSTI）。
        # 沙箱会拦截以下划线开头的属性和不安全的调用，遇到时抛出 SecurityError。
        # undefined=StrictUndefined：变量漏传时立即报错，避免把残缺的提示词发给模型。
        # autoescape=False：输出的是纯文本提示词而不是 HTML，不需要把 < > & 转义成 HTML 实体，
        # 否则模板里的代码片段、比较符号都会被改坏。
        self.env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False)

    # 建表（应用启动时调用，可重复执行）。
    # prompts 表结构：
    #   id           模板 ID
    #   version      版本号；(id, version) 组成联合主键，保证同一模板的版本号不重复
    #   name / description / role / content   模板元信息和 Jinja2 正文
    #   is_active    是否为激活版本，1 = 是，0 = 否（SQLite 没有布尔类型，用整数表示）
    #   created_at   创建时间，ISO 8601 格式的 UTC 时间字符串
    # 索引 idx_prompts_active(id, is_active)：加速“查某个 id 的激活版本”这个最常用的查询
    async def initialize(self) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS prompts (
                    id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (id, version)
                )
                """
            )
            await db.execute("CREATE INDEX IF NOT EXISTS idx_prompts_active ON prompts(id, is_active)")
            await db.commit()

    # 为模板创建一个新版本。
    # 参数 prompt：POST /v1/prompts 的请求体
    # 返回值：新版本的完整记录
    # 注意：这里不校验模板语法，语法错误要到 render() 渲染时才会暴露
    async def create_version(self, prompt: PromptCreate) -> PromptRecord:
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.database_path) as db:
            # BEGIN IMMEDIATE：开启事务的同时立刻拿到数据库写锁。
            # 下面是“先读出最大版本号再插入”的两步操作，如果不先锁住，两个并发请求可能
            # 读到同一个最大版本号，算出相同的新版本号，第二个插入就会违反主键约束而失败。
            # 拿到写锁后，其他写入者必须等这个事务提交，版本号分配因此是串行的。
            await db.execute("BEGIN IMMEDIATE")
            # 新版本号 = 当前最大版本号 + 1；该 id 还没有任何版本时 MAX 返回 NULL，
            # COALESCE 把 NULL 换成 0，所以第一个版本号是 1
            cursor = await db.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM prompts WHERE id = ?", (prompt.id,)
            )
            # COALESCE 保证结果恒非 NULL；fetchone 的类型注解是 tuple | None，
            # 这里用断言把取值收窄成 tuple（查询只有一列一行的聚合结果，不可能为 None）
            row = await cursor.fetchone()
            assert row is not None
            version = int(row[0])
            # 新版本要激活时，先把该 id 下所有版本设为非激活，保证只有一个激活版本
            if prompt.activate:
                await db.execute("UPDATE prompts SET is_active = 0 WHERE id = ?", (prompt.id,))
            # 用 ? 占位符做参数化查询：值由驱动安全地传入，不会被当成 SQL 语句执行，可防止 SQL 注入
            await db.execute(
                "INSERT INTO prompts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    prompt.id,
                    version,
                    prompt.name,
                    prompt.description,
                    prompt.role,
                    prompt.content,
                    int(prompt.activate),
                    now,
                ),
            )
            # 提交事务：更新旧版本状态和插入新版本同时生效，同时释放写锁
            await db.commit()
        return PromptRecord(
            id=prompt.id,
            version=version,
            name=prompt.name,
            description=prompt.description,
            role=prompt.role,
            content=prompt.content,
            is_active=prompt.activate,
            created_at=now,
        )

    # 查询模板的某个版本。
    # 参数：
    #   prompt_id  模板 ID
    #   version    版本号；None 表示查当前激活版本
    # 返回值：PromptRecord
    # 可能抛出：GatewayError（404，prompt_not_found），模板或指定版本不存在，或该模板没有激活版本
    async def get(self, prompt_id: str, version: int | None = None) -> PromptRecord:
        query = (
            "SELECT id, version, name, description, role, content, is_active, created_at "
            "FROM prompts WHERE id = ?"
        )
        params: tuple[Any, ...] = (prompt_id,)
        if version is None:
            # 查激活版本。正常情况下只会有一条；加上 ORDER BY version DESC LIMIT 1 作为兜底，
            # 万一数据异常出现多个激活版本，也确定地取最新的那个
            query += " AND is_active = 1 ORDER BY version DESC LIMIT 1"
        else:
            query += " AND version = ?"
            params = (prompt_id, version)
        async with aiosqlite.connect(self.database_path) as db:
            # row_factory = aiosqlite.Row：查询结果可以按列名访问，dict(row) 能直接转成字典
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(query, params)
            row = await cursor.fetchone()
        if row is None:
            raise GatewayError(
                f"Prompt {prompt_id!r} version {version or 'active'} was not found",
                status_code=404,
                error_type="invalid_request_error",
                code="prompt_not_found",
            )
        # 列名与 PromptRecord 的字段名一一对应，可以直接解包构造
        return PromptRecord(**dict(row))

    # 列出所有模板的所有版本：按 id 升序，同一 id 内按版本号降序（最新版本排在前面）
    async def list(self) -> list[PromptRecord]:
        async with aiosqlite.connect(self.database_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id, version, name, description, role, content, is_active, created_at "
                "FROM prompts ORDER BY id, version DESC"
            )
            rows = await cursor.fetchall()
        return [PromptRecord(**dict(row)) for row in rows]

    # 渲染模板。
    # 参数：
    #   prompt_id  模板 ID
    #   variables  模板变量，例如 {"language": "Python"}
    #   version    版本号；None 表示使用激活版本
    # 返回值：(模板记录, 渲染后的文本)。返回模板记录是因为调用方还需要 role、version 等信息
    # 可能抛出：
    #   GatewayError 404 prompt_not_found     模板不存在（由 get 抛出）
    #   GatewayError 422 prompt_render_error  模板语法错误、缺少变量、触发了沙箱安全限制等
    async def render(
        self, prompt_id: str, variables: dict[str, Any], version: int | None = None
    ) -> tuple[PromptRecord, str]:
        prompt = await self.get(prompt_id, version)
        try:
            # from_string 把模板文本编译成模板对象，render 代入变量生成最终文本
            rendered = self.env.from_string(prompt.content).render(**variables)
        # 渲染时可能出现多种异常（TemplateSyntaxError、UndefinedError、SecurityError 等），
        # 这里统一包装成 422，告诉客户端是模板或变量有问题，而不是网关内部故障（500）
        except Exception as exc:
            raise GatewayError(
                f"Prompt rendering failed: {exc}",
                status_code=422,
                error_type="invalid_request_error",
                code="prompt_render_error",
            ) from exc
        return prompt, rendered
