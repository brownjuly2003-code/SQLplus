import type { Parameter, Scalar } from '@/api/report-types'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

export function displayParameter(parameter: Parameter, value: Scalar) {
  return value === null
    ? ''
    : parameter.allowed_values
      ? JSON.stringify(value)
      : String(value)
}

export function parameterWire(parameter: Parameter, value: string): Scalar {
  if (value === '' && !parameter.required) return null
  if (parameter.allowed_values)
    return value === '' ? null : (JSON.parse(value) as Scalar)
  if (parameter.pg_type === 'boolean')
    return value === 'true' ? true : value === 'false' ? false : null
  if (parameter.pg_type === 'smallint' || parameter.pg_type === 'integer')
    return value === '' ? null : Number(value)
  return value
}

export function ParameterFields({
  parameters,
  values,
  onChange,
  prefix = 'parameter',
}: {
  parameters: Parameter[]
  values: Record<string, string>
  onChange: (name: string, value: string) => void
  prefix?: string
}) {
  return (
    <div className="report-fields">
      {parameters.map((parameter) => {
        const id = `${prefix}-${parameter.name}`
        const common = {
          id,
          name: parameter.name,
          value: values[parameter.name] ?? '',
          'aria-required': parameter.required,
          onChange: (
            event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>,
          ) => onChange(parameter.name, event.target.value),
        }
        return (
          <div className="report-field" key={parameter.name}>
            <Label htmlFor={id}>{parameter.name}</Label>
            {parameter.allowed_values ? (
              <select {...common}>
                <option value="">Не задано</option>
                {parameter.allowed_values
                  .filter((value) => value !== null)
                  .map((value) => (
                    <option
                      key={JSON.stringify(value)}
                      value={JSON.stringify(value)}
                    >
                      {String(value)}
                    </option>
                  ))}
              </select>
            ) : parameter.pg_type === 'boolean' ? (
              <select {...common}>
                <option value="">Не задано</option>
                <option value="true">Да</option>
                <option value="false">Нет</option>
              </select>
            ) : (
              <Input
                {...common}
                type={
                  parameter.ui_type === 'date'
                    ? 'date'
                    : parameter.pg_type === 'integer' ||
                        parameter.pg_type === 'smallint'
                      ? 'number'
                      : 'text'
                }
                inputMode={
                  parameter.pg_type === 'numeric' ||
                  parameter.pg_type === 'bigint'
                    ? 'decimal'
                    : undefined
                }
                placeholder={
                  parameter.ui_type === 'datetime'
                    ? '2026-09-30T12:00:00Z'
                    : undefined
                }
              />
            )}
          </div>
        )
      })}
      {!parameters.length && <p className="muted">Отчёт без параметров</p>}
    </div>
  )
}
