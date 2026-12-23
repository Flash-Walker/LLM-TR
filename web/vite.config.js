import { defineConfig } from 'vite'
import uni from '@dcloudio/vite-plugin-uni'

// The project is intentionally H5-only for D1. Keep the dev server bound to
// loopback so the preview never becomes a network service by accident.
export default defineConfig({
  plugins: [uni()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      // Optional local-dev bridge: the backend serves web/dist on 127.0.0.1:8000
      // and has no cross-origin middleware.  Start with VITE_API_BASE=. to route
      // /api through this proxy so the 5173 preview uses only loopback.
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
    },
    watch: {
      // HBuilderX / editors sometimes leave short-lived temp directories in
      // src/; watching those on Windows can raise EBUSY and kill the dev server.
      ignored: ['**/.*.tmpdir/**', '**/.hbuilderx/**'],
    },
  },
})
