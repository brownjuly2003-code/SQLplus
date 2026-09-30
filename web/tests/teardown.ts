import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

export default function teardown() {
  execFileSync(process.execPath, ['scripts/e2e-api.mjs', '--cleanup'], {
    cwd: fileURLToPath(new URL('../', import.meta.url)),
    stdio: 'inherit',
  })
}
