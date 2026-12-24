import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// 无尾斜杠时内部补齐 /console/，保留时间范围等查询参数。
// Vite dev server 对 base 路径的无斜杠访问返回提示文本而非 SPA HTML，
// 刷新/直链会白屏——生产环境由 FastAPI SPA 挂载层处理（M4），dev 这里补齐。
function baseSlashRedirect(): Plugin {
  return {
    name: 'base-slash-redirect',
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        if (req.url?.split('?')[0] === '/console') {
          req.url = req.url.replace('/console', '/console/')
        }
        next()
      })
    },
  }
}

// 前端挂在 /console 子路径（绝不挂根路径——根留给 OpenAPI docs 与未来的落地页，
// 也避免 SPA fallback 与 /v1、/admin 等真 API 竞争）。
// 开发期 dev server 监听 5173，/v1 与 /admin 代理到本地网关 8000——
// Cookie 经 proxy 转发，开发/生产行为完全同源一致（登录方案 B 依赖这一点）。
export default defineConfig({
  base: '/console/',
  plugins: [react(), baseSlashRedirect()],
  server: {
    port: 5173,
    proxy: {
      '/v1': 'http://localhost:8000',
      '/admin': 'http://localhost:8000',
    },
  },
})
