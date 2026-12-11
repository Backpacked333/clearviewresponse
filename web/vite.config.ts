import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

const here = (p: string) => fileURLToPath(new URL(p, import.meta.url));

export default defineConfig({
  // Relative asset paths: the build works from any subpath (or as a standalone static demo).
  base: './',
  server: {
    proxy: {
      '/api': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
    // demo.html bundles ../data/buildings/*.json
    fs: { allow: ['..'] },
  },
  build: {
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      input: {
        index: here('./index.html'),
        caller: here('./caller.html'),
        demo: here('./demo.html'),
      },
    },
  },
});
