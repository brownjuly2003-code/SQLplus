// What a production build puts into web/dist, for tools/notices.py (S14a3c).
// Runs the real Vite config into OUT_DIR with one more plugin that only reads
// the finished bundle, and writes INVENTORY_JSON: every module of every chunk
// with the length it renders (0 = tree-shaken, or CSS extracted into a .css
// file) and the source files of every emitted asset. Paths are relative to
// web/; a virtual module of a bundler keeps its \0 prefix.
//
//   node scripts/bundle-inventory.mjs OUT_DIR INVENTORY_JSON
import { writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'

const [outDir, report] = process.argv.slice(2)
if (!outDir || !report) {
  console.error(
    'usage: node scripts/bundle-inventory.mjs OUT_DIR INVENTORY_JSON',
  )
  process.exit(2)
}
const web = fileURLToPath(new URL('../', import.meta.url)).replaceAll('\\', '/')

function relative(id) {
  const path = id.replaceAll('\\', '/')
  return path.startsWith(web) ? path.slice(web.length) : path
}

const byKey = (key) => (a, b) =>
  key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0

const inventory = { format: 1, chunks: [], assets: [] }
await build({
  root: web,
  configFile: resolve(web, 'vite.config.ts'),
  logLevel: 'warn',
  build: { outDir: resolve(outDir), emptyOutDir: true },
  plugins: [
    {
      name: 'sqlplus:bundle-inventory',
      enforce: 'post',
      writeBundle(_options, bundle) {
        for (const [file, item] of Object.entries(bundle)) {
          if (item.type === 'chunk') {
            const modules = Object.entries(item.modules).map(([id, module]) => [
              relative(id),
              module.renderedLength,
            ])
            modules.sort(byKey((module) => module[0]))
            inventory.chunks.push({ file, modules })
          } else {
            const sources = (item.originalFileNames ?? []).map(relative)
            inventory.assets.push({ file, sources: sources.sort() })
          }
        }
      },
    },
  ],
})
inventory.chunks.sort(byKey((chunk) => chunk.file))
inventory.assets.sort(byKey((asset) => asset.file))
writeFileSync(report, JSON.stringify(inventory, null, 1) + '\n')
console.log(
  `bundle-inventory: ${inventory.chunks.length} chunks, ${inventory.assets.length} assets`,
)
