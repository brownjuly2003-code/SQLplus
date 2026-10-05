import { useEffect, useRef } from 'react'
import { EditorState, RangeSetBuilder, StateField } from '@codemirror/state'
import {
  Decoration,
  EditorView,
  lineNumbers,
  type DecorationSet,
} from '@codemirror/view'
import { sql, PostgreSQL } from '@codemirror/lang-sql'
import { syntaxHighlighting } from '@codemirror/language'
import { classHighlighter } from '@lezer/highlight'
import styles from './sql-view.css?inline'

// A unified diff carries its own markers; the class only adds colour to them.
// The two file headers are told from removed and added lines by their place.
const diffLines = StateField.define<DecorationSet>({
  create(state) {
    const builder = new RangeSetBuilder<Decoration>()
    for (let number = 1; number <= state.doc.lines; number++) {
      const line = state.doc.line(number)
      const kind =
        number <= 2 && /^(---|\+\+\+) /.test(line.text)
          ? 'file'
          : line.text.startsWith('@@')
            ? 'hunk'
            : line.text.startsWith('+')
              ? 'add'
              : line.text.startsWith('-')
                ? 'remove'
                : null
      if (kind)
        builder.add(
          line.from,
          line.from,
          Decoration.line({ class: `cm-diff-${kind}` }),
        )
    }
    return builder.finish()
  },
  update: (value) => value,
  provide: (field) => EditorView.decorations.from(field),
})

// Read-only text of a sealed revision: the SQL itself or a unified diff.
export function SqlView({
  value,
  label,
  diff = false,
}: {
  value: string
  label: string
  diff?: boolean
}) {
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const root =
      host.current!.shadowRoot ?? host.current!.attachShadow({ mode: 'open' })
    const sheet = new CSSStyleSheet()
    sheet.replaceSync(styles)
    root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet]
    const view = new EditorView({
      root,
      parent: root,
      state: EditorState.create({
        doc: value,
        extensions: [
          ...(diff
            ? [diffLines]
            : [
                lineNumbers(),
                sql({ dialect: PostgreSQL }),
                syntaxHighlighting(classHighlighter),
              ]),
          EditorState.readOnly.of(true),
          EditorView.editable.of(false),
          EditorView.contentAttributes.of({
            'aria-label': label,
            'aria-multiline': 'true',
            tabindex: '0',
          }),
        ],
      }),
    })
    return () => {
      view.destroy()
      root.adoptedStyleSheets = root.adoptedStyleSheets.filter(
        (item) => item !== sheet,
      )
    }
  }, [value, label, diff])
  return <div className="min-w-0" ref={host} />
}
