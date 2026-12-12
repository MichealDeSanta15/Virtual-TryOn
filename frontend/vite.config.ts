import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Built into edgeai/web/dist so the Python service can serve it directly with no
// separate Node process in production.
export default defineConfig({
  plugins: [react()],
  base: '/',
  build: {
    outDir: '../edgeai/web/dist',
    emptyOutDir: true,
    sourcemap: false,
    target: 'es2020',
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        manualChunks: {
          three: ['three'],
          mediapipe: ['@mediapipe/tasks-vision'],
          react: ['react', 'react-dom'],
        },
      },
    },
  },
  worker: {
    // The pose worker must be classic, not a module worker: MediaPipe loads its
    // WASM runtime with importScripts, which module workers reject. Keeping the
    // format explicit means a future default change cannot silently break that.
    format: 'iife',
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/models': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
    },
  },
});
