import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ command, isPreview, mode }) => ({
  plugins: [react(), tailwindcss()],
  define: { __KIOSK_DEVELOPMENT__: JSON.stringify(command === 'serve' && !isPreview) },
  server: {
    proxy: command === 'serve' && !isPreview
      ? { '/api': { target: loadEnv(mode, process.cwd(), 'KIOSK_').KIOSK_BACKEND_TARGET || 'http://127.0.0.1:8000', changeOrigin: true } }
      : undefined,
  },
}));
