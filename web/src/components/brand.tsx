import { Database } from 'lucide-react'

export function Brand() {
  return (
    <a className="brand" href="/" aria-label="SQLplus — в каталог">
      <span className="brand-mark">
        <Database aria-hidden="true" size={20} />
      </span>
      <span>
        SQL<span className="brand-plus">plus</span>
      </span>
    </a>
  )
}
