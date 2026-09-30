import { ArrowRight, Search, Table2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useReportSearch } from '@/components/shell'

export function HomePage() {
  const openSearch = useReportSearch()
  return (
    <div className="home-page">
      <div className="page-heading">
        <span className="eyebrow">ВАШИ ДАННЫЕ, ПОНЯТНО</span>
        <h1>Каталог отчётов</h1>
        <p className="muted">
          Найдите нужный отчёт и перейдите к работе с данными.
        </p>
      </div>
      <section className="search-panel" aria-labelledby="find-report-heading">
        <div className="search-panel-icon">
          <Table2 aria-hidden="true" size={30} />
        </div>
        <div>
          <span className="eyebrow">БЫСТРЫЙ ДОСТУП</span>
          <h2 id="find-report-heading">Нужный отчёт — рядом</h2>
          <p className="muted">
            Ищите по названию или описанию. <br />В результатах — отчёты,
            доступные вашей учётной записи.
          </p>
          <Button size="lg" onClick={openSearch}>
            <Search aria-hidden="true" size={17} />
            Открыть поиск
            <ArrowRight aria-hidden="true" size={17} />
          </Button>
        </div>
        <div className="search-panel-shortcut" aria-hidden="true">
          <kbd>Ctrl</kbd>
          <span>+</span>
          <kbd>K</kbd>
        </div>
      </section>
      <div className="workspace-guide">
        <span className="eyebrow">РАБОТА С КЛАВИАТУРЫ</span>
        <div>
          <span>
            <kbd>Ctrl K</kbd> найти отчёт
          </span>
          <span>
            <kbd>↑ Вверх</kbd>
            <kbd>↓ Вниз</kbd> выбрать
          </span>
          <span>
            <kbd>Enter</kbd> открыть
          </span>
        </div>
      </div>
    </div>
  )
}
