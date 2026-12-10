/// <reference types="node" />
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
/** 后端端口。用 8210 而不是 8000：Windows WinNAT 把 7998–8097 列为保留区间，8000 绑不上（WinError 10013）。 */
const API_TARGET = 'http://127.0.0.1:8210'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    // 走代理转发，浏览器视角同源，不需要后端配 CORS。
    // 后端必须把路由挂到 /api 前缀下（app.include_router(api_router, prefix="/api")）。
    proxy: {
      '/api': {
        target: API_TARGET,
        changeOrigin: true,
      },
    },
  },
  preview: {
    port: 4173,
    proxy: {
      '/api': {
        target: API_TARGET,
        changeOrigin: true,
      },
    },
  },
})
