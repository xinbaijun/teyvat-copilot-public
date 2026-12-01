import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 构建产物直接输出到 Python 包里，由 FastAPI 的 StaticFiles 托管（用户运行时不需要 Node）。
const outDir = fileURLToPath(new URL('../src/teyvat_copilot/web/static', import.meta.url))
// 开发时把 /api 代理到本机后端（tc ui 默认 8765）。mock 模式下不会发出 /api 请求。
const backend = process.env.TC_BACKEND ?? 'http://127.0.0.1:8765'

export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: false,
    proxy: { '/api': { target: backend, changeOrigin: false } },
  },
  preview: { host: '127.0.0.1', port: 4173 },
  build: {
    outDir,
    emptyOutDir: true,
    target: 'es2022',
    assetsDir: 'assets',
    chunkSizeWarningLimit: 300,
  },
  test: {
    environment: 'jsdom',
    include: ['tests/**/*.test.ts'],
  },
})
