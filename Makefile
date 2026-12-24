# ============================================================================
# 开发工作流入口：所有命令与 CLAUDE.md / CI（.github/workflows/ci.yml）保持一致，
# 统一走 uv（依赖锁定在 uv.lock，保证本地与 CI 环境一致）。
# 用法：make <target>，例如 make install / make test / make lint
# ============================================================================

.PHONY: install run test test-one lint typecheck check docker pre-commit clean console-install console-dev console-build

# 安装依赖（含 dev 工具链），按 uv.lock 精确恢复环境
install:
	uv sync --extra dev

# 本地运行（优先用 gateway.yaml，未复制时自动回退 example 配置）
run:
	uv run uvicorn app.main:app $(if $(wildcard .env),--env-file .env) --reload --port 8000

# 全量测试（含覆盖率门禁 ≥ 85%，与 CI 完全一致）
test:
	uv run pytest -q

# 运行单个测试：make test-one T=tests/test_gateway.py::test_xxx
test-one:
	uv run pytest "$(T)" -q --no-cov

# Ruff 风格检查（行宽 110，规则 E/F/I/B/UP）
lint:
	uv run ruff check .

# Pyright 类型检查（basic 档，含 app 和 tests）
typecheck:
	uv run pyright

# CI 同款全套质量门禁：lint → typecheck → test
check: lint typecheck test

# Docker 构建 + 启动（compose）
docker:
	docker compose up --build

# 本地挂钩全量跑一遍：安装后每次 git commit 自动执行 ruff（见 .pre-commit-config.yaml）
pre-commit:
	uv run pre-commit run --all-files

# 清理缓存与覆盖率产物
clean:
	rm -rf .pytest_cache .ruff_cache .coverage
	find . -type d -name __pycache__ -prune -exec rm -rf {} +

# ── 管理控制台前端（console/，独立 npm 包）──────────────────────────────
# 安装前端依赖（首次或 package.json 变更后）
console-install:
	cd console && npm install

# 前端开发服务器（5173，/v1 与 /admin 代理到本地网关 8000，需先 make run）
console-dev:
	cd console && npm run dev

# 前端类型检查 + 生产构建（门禁同款：tsc --noEmit + vite build）
console-build:
	cd console && npm run build
