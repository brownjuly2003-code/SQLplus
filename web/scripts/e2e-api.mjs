import { spawn } from 'node:child_process'
import { resolve } from 'node:path'
import { python, repository } from './python.mjs'

const child = spawn(
  python,
  [resolve(repository, 'web/tests/api_fixture.py'), ...process.argv.slice(2)],
  {
    cwd: repository,
    stdio: 'inherit',
    windowsHide: true,
  },
)
child.on('error', (error) => {
  console.error(error.message)
  process.exitCode = 1
})
child.on('exit', (code) => {
  process.exitCode = code ?? 1
})
