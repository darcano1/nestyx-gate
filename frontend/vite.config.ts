import tailwindcss from '@tailwindcss/vite'
import basicSsl from '@vitejs/plugin-basic-ssl'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

/** The gateway the dev server talks to. The certificate is self-signed. */
const target = process.env.NESTYX_GATE_DEV_TARGET ?? 'https://localhost:8443'

export default defineConfig({
  // HTTPS in development: the session cookie is `__Host-` and Secure.
  plugins: [react(), tailwindcss(), basicSsl()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    port: Number(process.env.PORT ?? 5173),
    strictPort: true,
    proxy: { '/api': { target, secure: false } },
  },
  build: {
    // The CSP allows fonts and scripts from 'self' only, so nothing becomes a data: URL.
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
  },
})
