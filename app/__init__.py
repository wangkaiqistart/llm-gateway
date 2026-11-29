# app 包：统一 LLM 网关（Unified LLM Gateway）的应用代码根目录。
# 子包划分：
#   - app/api       HTTP 路由层，对外暴露 OpenAI 兼容接口
#   - app/core      横切能力（与具体业务无关、每个请求都要经过的能力）：错误对象、鉴权、限流
#   - app/services  业务核心：路由选择、上游调用、结构化输出校验、Prompt 模板、用量记录
"""Unified LLM Gateway."""

# 包版本号，与 pyproject.toml 中的 version 保持一致。
# app/main.py 创建 FastAPI 应用时会把它写进 OpenAPI 文档的 version 字段。
__version__ = "0.1.0"
