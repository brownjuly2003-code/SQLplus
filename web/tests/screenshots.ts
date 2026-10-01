import { fileURLToPath } from 'node:url'

export function screenshotPath(filename: string): string {
  const directory =
    process.env.SQLPLUS_UPDATE_SCREENSHOTS === '1'
      ? '../../docs/img/'
      : '../test-results/screenshots/'
  return fileURLToPath(new URL(directory + filename, import.meta.url))
}
