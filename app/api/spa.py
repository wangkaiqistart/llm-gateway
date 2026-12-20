# ============================================================================
# SPA 静态托管：/console 前缀下的入口页 + 指纹资源 + 深链接回退。
#
# 在整体架构中的位置：
#   app/main.py 在 include_router(API 路由) 之后注册本路由——
#   FastAPI 按注册序匹配，/v1、/admin、/metrics 等永不被 catch-all 吞掉
#   （R-6：API 先行 + catch-all 限 /console 前缀，双重保险）。
#
# 托管契约（plan.md 部署契约 / R-5 / R-11）：
#   - 路径探测：镜像布局 /app/console/dist → 源码布局（仓库根推导）；
#     都缺失且 enabled=true → 启动告警，恒 404（不影响 API，SC-008）
#   - 命中真实文件：FileResponse；/console/assets/*（Vite 指纹文件名）
#     immutable 长缓存，其余文件 no-cache
#   - 非文件路径（/console/logs 等 SPA 前端路由）：回退 index.html（no-cache）
#   - 路径安全：resolve 后必须仍在 dist 内（防 ../ 逃逸）
#
# 为什么不用 StaticFiles(html=True)：它对未知路径直接 404，
# 不支持 SPA 深链接回退（R-5）；手写 30 行完全可控。
# ============================================================================

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

logger = logging.getLogger(__name__)

router = APIRouter()

# 镜像布局（Dockerfile COPY --from=console-build /console/dist /app/console/dist）
_IMAGE_DIST = Path("/app/console/dist")
# 源码布局：app/api/spa.py 向上三级到仓库根，再进 console/dist
_REPO_DIST = Path(__file__).resolve().parents[2] / "console" / "dist"

_dist_cache: Path | None | bool | None = None  # None=未探测；False=不存在；Path=已找到


def _dist_root() -> Path | None:
    """探测前端构建产物目录（幂等缓存）。测试用 monkeypatch 替换本函数。"""
    global _dist_cache
    if _dist_cache is None:
        for candidate in (_IMAGE_DIST, _REPO_DIST):
            if (candidate / "index.html").is_file():
                _dist_cache = candidate
                break
        else:
            _dist_cache = False
            logger.warning(
                "Console static assets not found (checked %s and %s); /console will return 404. "
                "Run `make console-build` or rebuild the image.",
                _IMAGE_DIST,
                _REPO_DIST,
            )
    return _dist_cache if isinstance(_dist_cache, Path) else None


def reset_dist_cache() -> None:
    """测试辅助：清空探测缓存（monkeypatch 后重探测）"""
    global _dist_cache
    _dist_cache = None


def _not_built() -> JSONResponse:
    """产物缺失的统一 404（OpenAI 风格错误体）"""
    return JSONResponse(
        {"error": {"message": "Console assets not built", "type": "not_found", "code": "console_not_built"}},
        status_code=404,
    )


def register_spa(app, *, enabled: bool) -> None:
    """把 /console catch-all 挂到应用上（enabled=false 时不注册，恒 404）"""
    if not enabled:
        return

    @app.get("/console/{spa_path:path}", include_in_schema=False)
    async def console_spa(spa_path: str, request: Request):
        dist = _dist_root()
        if dist is None:
            return _not_built()

        # 路径安全：resolve 消解 ../ 后必须仍在 dist 内
        target = (dist / spa_path).resolve()
        if not str(target).startswith(str(dist.resolve())):
            err: dict[str, object] = {
                "error": {"message": "Invalid path", "type": "invalid_request_error", "code": "invalid_path"}
            }
            return JSONResponse(err, status_code=400)

        if spa_path and target.is_file():
            # 指纹资源（Vite 产物带 hash 文件名）内容寻址，可永久缓存；
            # 其余（icons.svg 等 public 文件）保守 no-cache
            if spa_path.startswith("assets/"):
                return FileResponse(target, headers={"Cache-Control": "public, max-age=31536000, immutable"})
            return FileResponse(target, headers={"Cache-Control": "no-cache"})

        # SPA 深链接回退：任何非文件路径都返回入口页（前端路由接管）
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    # 无参路径（/console 与 /console/）：FastAPI 的 path 参数不匹配空串，
    # 单独注册一条
    @app.get("/console", include_in_schema=False)
    @app.get("/console/", include_in_schema=False)
    async def console_entry():
        dist = _dist_root()
        if dist is None:
            return _not_built()
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
