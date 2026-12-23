import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

// Separate root/output; never overwrite the Kiosk dist or expose the demo entry.
export default defineConfig({
  root: fileURLToPath(new URL('./admin-entry/', import.meta.url)),
  base: '/',
  publicDir: false,
  plugins: [react(), tailwindcss()],
  build: { outDir: fileURLToPath(new URL('./dist-admin/', import.meta.url)), emptyOutDir: true, sourcemap: false },
});
