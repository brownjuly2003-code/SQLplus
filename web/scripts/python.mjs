import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export const repository = fileURLToPath(new URL('../../', import.meta.url))
export const python =
  process.env.SQLPLUS_PYTHON ??
  fileURLToPath(
    new URL(
      process.platform === 'win32'
        ? '../../api/.venv/Scripts/python.exe'
        : '../../api/.venv/bin/python',
      import.meta.url,
    ),
  )
if (!existsSync(python))
  throw new Error('Set SQLPLUS_PYTHON to the API Python environment.')
