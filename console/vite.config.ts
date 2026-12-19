import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 前端挂在 /console 子路径（绝不挂根路径——根留给 OpenAPI docs 与未来的落地页，
// 也避免 SPA fallback 与 /v1、/admin 等真 API 竞争）。
// 开发期 dev server 监听 5173，/v1 与 /admin 代理到本地网关 8000——
// Cookie 经 proxy 转发，开发/生产行为完全同源一致（登录方案 B 依赖这一点）。
export default defineConfig({
  base: '/console/',
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/v1': 'http://localhost:8000',
      '/admin': 'http://localhost:8000',
    },
  },
})
