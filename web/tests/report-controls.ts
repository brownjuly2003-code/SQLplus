import { execFile } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const execute = promisify(execFile)
const python =
  process.env.SQLPLUS_PYTHON ??
  fileURLToPath(
    new URL(
      process.platform === 'win32'
        ? '../../api/.venv/Scripts/python.exe'
        : '../../api/.venv/bin/python',
      import.meta.url,
    ),
  )

export async function fixtureControl(
  action: 'idle' | 'drift' | 'restore' | 'wait-for-slot' | 'baseline',
) {
  const { stdout } = await execute(
    python,
    [fileURLToPath(new URL('report_controls.py', import.meta.url)), action],
    { encoding: 'utf8', timeout: 10_000, windowsHide: true },
  )
  return JSON.parse(stdout) as Record<string, unknown>
}
