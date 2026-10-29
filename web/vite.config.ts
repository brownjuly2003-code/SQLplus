import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig, type Plugin } from 'vite'

// Golos Text is under OFL-1.1, which wants its copyright and licence with every
// copy of the font: the package's own LICENSE goes into assets/ next to the
// woff2 files, with a content hash in its name like every file there.
function fontLicence(): Plugin {
  const source = 'node_modules/@fontsource-variable/golos-text/LICENSE'
  return {
    name: 'sqlplus:font-licence',
    apply: 'build',
    generateBundle() {
      this.emitFile({
        type: 'asset',
        name: 'golos-text-OFL.txt',
        originalFileName: source,
        source: readFileSync(new URL(`./${source}`, import.meta.url)),
      })
    },
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss(), fontLicence()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      // The scroll lock of Radix overlays without a <style> element: see the module.
      'react-style-singleton': fileURLToPath(
        new URL('./src/lib/style-singleton.ts', import.meta.url),
      ),
    },
  },
  server: {
    strictPort: true,
    proxy: {
      '/api': process.env.SQLPLUS_API_ORIGIN ?? 'http://127.0.0.1:8765',
    },
  },
  preview: {
    strictPort: true,
    headers: {
      'Content-Security-Policy':
        "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
      'Strict-Transport-Security': 'max-age=31536000',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
    },
  },
})
