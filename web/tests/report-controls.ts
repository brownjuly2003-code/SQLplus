import { execFile, spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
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
  action:
    | 'idle'
    | 'drift'
    | 'restore'
    | 'wait-for-slot'
    | 'baseline'
    | 'baseline-1m'
    | 'reap'
    | 'retention',
) {
  // A control is a new Python process; with Defender scanning, Windows took
  // up to 16 s to start one and import psycopg (S13). The time bounds of a
  // control are its own deadlines in report_controls.py.
  const { stdout } = await execute(
    python,
    [fileURLToPath(new URL('report_controls.py', import.meta.url)), action],
    { encoding: 'utf8', timeout: 60_000, windowsHide: true },
  )
  return JSON.parse(stdout) as Record<string, unknown>
}

export async function observeSlot() {
  const child = spawn(
    python,
    [
      fileURLToPath(new URL('report_controls.py', import.meta.url)),
      'observe-slot',
    ],
    { windowsHide: true, timeout: 10_000 },
  )
  const closed = once(child, 'close')
  const lines = createInterface({ input: child.stdout })
  const iterator = lines[Symbol.asyncIterator]()
  async function next() {
    const line = await Promise.race([
      iterator.next(),
      closed.then(() => {
        throw new Error('Slot observer exited before its signal')
      }),
    ])
    if (line.done) throw new Error('Slot observer did not signal')
    return JSON.parse(line.value) as Record<string, unknown>
  }
  try {
    if ((await next()).ready !== true)
      throw new Error('Slot observer was not ready')
  } catch (error) {
    child.kill()
    await closed
    lines.close()
    throw error
  }
  return {
    occupied: next(),
    async close() {
      const [code] = await closed
      lines.close()
      if (code !== 0) throw new Error(`Slot observer exited with ${code}`)
    },
  }
}
