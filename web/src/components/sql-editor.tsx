import { useEffect, useRef } from 'react'
import { EditorState, Prec } from '@codemirror/state'
import { EditorView, keymap, lineNumbers } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { sql, PostgreSQL } from '@codemirror/lang-sql'
import { syntaxHighlighting } from '@codemirror/language'
import { classHighlighter } from '@lezer/highlight'
import { setDiagnostics } from '@codemirror/lint'
import styles from './sql-editor.css?inline'

export function SqlEditor({
  value,
  onChange,
  onPreview,
  diagnostic,
}: {
  value: string
  onChange: (value: string) => void
  onPreview?: () => void
  diagnostic?: {
    message: string
    position: { line: number; column: number } | null
  } | null
}) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<EditorView | null>(null)
  const change = useRef(onChange)
  change.current = onChange
  const preview = useRef(onPreview)
  preview.current = onPreview
  useEffect(() => {
    const root =
      host.current!.shadowRoot ?? host.current!.attachShadow({ mode: 'open' })
    const sheet = new CSSStyleSheet()
    sheet.replaceSync(styles)
    root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet]
    const editor = new EditorView({
      root,
      parent: root,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(),
          history(),
          // defaultKeymap binds Mod-Enter to insertBlankLine and only calls
          // preventDefault, never stopPropagation: the window listener below
          // would run Preview after a blank line was already inserted.
          // Handle the shortcut here first.
          Prec.highest(
            keymap.of([
              {
                key: 'Mod-Enter',
                run: () => {
                  if (!preview.current) return false
                  preview.current()
                  return true
                },
              },
            ]),
          ),
          keymap.of([...defaultKeymap, ...historyKeymap]),
          sql({ dialect: PostgreSQL }),
          syntaxHighlighting(classHighlighter),
          EditorView.contentAttributes.of({
            'aria-label': 'SQL запроса',
            'aria-multiline': 'true',
            tabindex: '0',
          }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) change.current(update.state.doc.toString())
          }),
        ],
      }),
    })
    view.current = editor
    return () => {
      editor.destroy()
      view.current = null
      root.adoptedStyleSheets = root.adoptedStyleSheets.filter(
        (item) => item !== sheet,
      )
    }
  }, [])
  useEffect(() => {
    const editor = view.current
    if (editor && editor.state.doc.toString() !== value)
      editor.dispatch({
        changes: { from: 0, to: editor.state.doc.length, insert: value },
      })
  }, [value])
  useEffect(() => {
    const editor = view.current
    if (!editor) return
    if (!diagnostic) {
      editor.dispatch(setDiagnostics(editor.state, []))
      return
    }
    if (!diagnostic.position) {
      // No position to point at: keep the cursor where the author left it.
      editor.dispatch(setDiagnostics(editor.state, []))
      editor.focus()
      return
    }
    // API line/column are 1-based Unicode characters, CodeMirror uses UTF-16 offsets.
    const line = editor.state.doc.line(
      Math.min(editor.state.doc.lines, Math.max(1, diagnostic.position.line)),
    )
    const from =
      line.from +
      [...line.text]
        .slice(0, Math.max(0, diagnostic.position.column - 1))
        .join('').length
    editor.dispatch(
      setDiagnostics(editor.state, [
        {
          from,
          to: Math.min(from + 1, editor.state.doc.length),
          severity: 'error',
          message: diagnostic.message,
        },
      ]),
      { selection: { anchor: from }, scrollIntoView: true },
    )
    editor.focus()
  }, [diagnostic])
  return <div className="min-w-0" ref={host} />
}
