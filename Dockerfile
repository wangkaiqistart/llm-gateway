# ============================================================================
# 两阶段构建（specs/003 M4）：单镜像同时包含后端与前端构建产物。
# 阶段 1（node）：构建控制台静态产物——依赖层单独 COPY（层缓存友好，
#                  package-lock 不变时不重装 node_modules）。
# 阶段 2（python）：网关运行时 + 拷入 dist；node 工具链不进 runtime。
# 镜像内前后端同源构建（同一构建上下文），不引入独立前端版本号（宪法 VII）。
# ============================================================================

# ── 阶段 1：前端构建 ─────────────────────────────────────────────────────
FROM node:22-slim AS console-build
WORKDIR /console
COPY console/package.json console/package-lock.json ./
RUN npm ci
COPY console/ ./
# build 内含 tsc --noEmit + vite build（门禁同款）
RUN npm run build

# ── 阶段 2：Python 运行时 ───────────────────────────────────────────────
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    GATEWAY_CONFIG=/app/gateway.yaml

WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install .

# 控制台构建产物：app/api/spa.py 的镜像布局探测点（/app/console/dist）
COPY --from=console-build /console/dist ./console/dist

COPY gateway.example.yaml ./gateway.yaml
RUN mkdir -p /app/data && chown -R 10001:10001 /app

USER 10001
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
