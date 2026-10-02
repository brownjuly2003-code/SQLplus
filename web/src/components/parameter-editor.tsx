import type { Parameter, Scalar } from '@/api/report-types'
import { wireValid } from '@/lib/report-state'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Label } from './ui/label'
import { parameterWire } from './parameter-fields'

const uiTypes: Record<Parameter['pg_type'], Parameter['ui_type']> = {
  text: 'text',
  smallint: 'number',
  integer: 'number',
  bigint: 'number',
  numeric: 'number',
  boolean: 'boolean',
  date: 'date',
  timestamptz: 'datetime',
  uuid: 'text',
}
export type ParameterRow = Pick<Parameter, 'name' | 'pg_type' | 'required'> & {
  defaultText: string
  noDefault: boolean
  allowedText: string
}
export function parameterRows(parameters: Parameter[]): ParameterRow[] {
  return [...parameters]
    .sort((a, b) => a.position - b.position)
    .map((parameter) => ({
      name: parameter.name,
      pg_type: parameter.pg_type,
      required: parameter.required,
      defaultText:
        parameter.default_value === null ? '' : String(parameter.default_value),
      noDefault: parameter.default_value === null,
      allowedText:
        parameter.allowed_values === null
          ? ''
          : JSON.stringify(parameter.allowed_values),
    }))
}
export class ParameterDefinitionError extends Error {
  constructor(
    public index: number,
    public field: string,
    public reason: string,
  ) {
    super(reason)
  }
}
export function compileParameters(rows: ParameterRow[]): Parameter[] {
  const names = new Set<string>()
  return rows.map((row, position) => {
    function fail(field: string, reason: string): never {
      throw new ParameterDefinitionError(position, field, reason)
    }
    if (
      !/^[A-Za-z_][A-Za-z0-9_]{0,127}$/.test(row.name) ||
      row.name.startsWith('__sqlplus_')
    )
      fail(
        'name',
        'Имя: латинские буквы, цифры и _, до 128 символов; первый символ — буква или _. Префикс __sqlplus_ зарезервирован.',
      )
    if (names.has(row.name))
      fail('name', 'Имена параметров не должны повторяться.')
    names.add(row.name)
    const parameter: Parameter = {
      name: row.name,
      pg_type: row.pg_type,
      ui_type: uiTypes[row.pg_type],
      required: row.required,
      default_value: null,
      allowed_values: null,
      sensitivity: 'none',
      position,
    }
    if (row.allowedText.trim()) {
      let values: unknown
      try {
        values = JSON.parse(row.allowedText)
      } catch {
        fail('allowed', 'Укажите JSON-массив допустимых значений.')
      }
      if (
        !Array.isArray(values) ||
        values.length > 1000 ||
        !values.every((value) => wireValid(parameter, value))
      )
        fail(
          'allowed',
          'Допустимо не более 1000 значений в формате выбранного типа.',
        )
      parameter.allowed_values = values as Scalar[]
    }
    if (!row.noDefault) {
      const value = parameterWire(
        { ...parameter, allowed_values: null, required: true },
        row.defaultText,
      )
      if (
        value === null ||
        !wireValid(parameter, value) ||
        (parameter.allowed_values && !parameter.allowed_values.includes(value))
      )
        fail(
          'default',
          'Проверьте значение по умолчанию и список допустимых значений.',
        )
      parameter.default_value = value
    }
    return parameter
  })
}

export function ParameterEditor({
  rows,
  onChange,
  error,
}: {
  rows: ParameterRow[]
  onChange: (rows: ParameterRow[]) => void
  error: ParameterDefinitionError | null
}) {
  function update(index: number, fields: Partial<ParameterRow>) {
    onChange(rows.map((row, n) => (n === index ? { ...row, ...fields } : row)))
  }
  function move(index: number, step: number) {
    const next = [...rows]
    ;[next[index], next[index + step]] = [next[index + step]!, next[index]!]
    onChange(next)
  }
  return (
    <section aria-label="Определение параметров" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2>Параметры</h2>
        <Button
          variant="outline"
          disabled={rows.length >= 100}
          onClick={() =>
            onChange([
              ...rows,
              {
                name: '',
                pg_type: 'text',
                required: false,
                defaultText: '',
                noDefault: true,
                allowedText: '',
              },
            ])
          }
        >
          Добавить параметр
        </Button>
      </div>
      {rows.map((row, index) => {
        const id = `definition-${index}`
        function field(key: string) {
          return {
            id: `${id}-${key}`,
            'aria-invalid': error?.index === index && error.field === key,
            'aria-describedby':
              error?.index === index && error.field === key
                ? 'definition-error'
                : undefined,
          }
        }
        return (
          <fieldset
            key={index}
            className="min-w-0 space-y-3 rounded-md border p-4"
          >
            <legend className="px-1 text-sm font-medium">
              Параметр {index + 1}
            </legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="grid gap-2">
                <Label htmlFor={`${id}-name`}>Имя</Label>
                <Input
                  {...field('name')}
                  value={row.name}
                  onChange={(e) => update(index, { name: e.target.value })}
                />
              </div>
              <div className="grid gap-2">
                <Label htmlFor={`${id}-type`}>Тип PostgreSQL</Label>
                <select
                  {...field('type')}
                  className="author-select"
                  value={row.pg_type}
                  onChange={(e) =>
                    update(index, {
                      pg_type: e.target.value as Parameter['pg_type'],
                    })
                  }
                >
                  {Object.keys(uiTypes).map((type) => (
                    <option key={type}>{type}</option>
                  ))}
                </select>
              </div>
              <div className="grid gap-2">
                <Label htmlFor={`${id}-ui`}>Поле ввода</Label>
                <select
                  id={`${id}-ui`}
                  className="author-select"
                  value={uiTypes[row.pg_type]}
                  disabled
                >
                  <option>{uiTypes[row.pg_type]}</option>
                </select>
              </div>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={row.required}
                  onChange={(e) =>
                    update(index, { required: e.target.checked })
                  }
                />
                Обязательный
              </label>
            </div>
            <div className="grid gap-2">
              <Label htmlFor={`${id}-default`}>По умолчанию</Label>
              <Input
                {...field('default')}
                value={row.defaultText}
                onChange={(e) =>
                  update(index, {
                    defaultText: e.target.value,
                    noDefault: false,
                  })
                }
              />
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={row.noDefault}
                  onChange={(e) =>
                    update(index, {
                      noDefault: e.target.checked,
                      defaultText: e.target.checked ? '' : row.defaultText,
                    })
                  }
                />
                Без значения по умолчанию
              </label>
            </div>
            <div className="grid gap-2">
              <Label htmlFor={`${id}-allowed`}>
                Допустимые значения (JSON)
              </Label>
              <Input
                {...field('allowed')}
                value={row.allowedText}
                placeholder="Без ограничения"
                onChange={(e) => update(index, { allowedText: e.target.value })}
              />
              <p className="muted text-sm">
                Числа bigint и numeric — строки в кавычках. Например: ["1.25",
                "2.50"].
              </p>
            </div>
            {error?.index === index && (
              <p id="definition-error" className="text-sm" role="alert">
                {error.reason}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                disabled={index === 0}
                onClick={() => move(index, -1)}
              >
                Выше
              </Button>
              <Button
                variant="outline"
                disabled={index === rows.length - 1}
                onClick={() => move(index, 1)}
              >
                Ниже
              </Button>
              <Button
                variant="outline"
                onClick={() => onChange(rows.filter((_, n) => n !== index))}
              >
                Удалить
              </Button>
            </div>
          </fieldset>
        )
      })}
    </section>
  )
}
