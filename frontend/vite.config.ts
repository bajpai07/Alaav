import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The deployed API allows CORS only from http://localhost:5173 until Phase 10, so the port is fixed.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  css: { postcss: {} }, // do not inherit a stray postcss/tailwind config from parent folders
  server: { port: 5173, strictPort: true },
})
