import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// Dev: `npm run dev` serves the UI on :5173 and forwards server routes to the FastAPI app on :8792.
const backend = process.env.YTTRIAGE_BACKEND ?? 'http://127.0.0.1:8792';
const proxied = ['/api', '/oauth', '/out/', '/favicon.svg', '^/outputs/\\d+\\.md$'];

export default defineConfig({
  plugins: [react()],
  server: { proxy: Object.fromEntries(proxied.map((p) => [p, { target: backend, changeOrigin: false }])) },
  build: { outDir: 'dist', emptyOutDir: true, sourcemap: false },
});
