import { useEffect } from 'react'

// Stands in for react-style-singleton (alias in vite.config.ts), same exports.
// The scroll lock of every modal Radix overlay (react-remove-scroll) wrote its
// rules into a <style> element, which `style-src 'self'` blocks: each open was
// a CSP violation and the page behind the overlay kept scrolling. A
// constructed sheet in document.adoptedStyleSheets is CSSOM, which style-src
// does not govern, so the policy stays without 'unsafe-inline'.
export function stylesheetSingleton() {
  let counter = 0
  let sheet: CSSStyleSheet | null = null
  return {
    add(style: string) {
      if (counter === 0) {
        sheet = new CSSStyleSheet()
        sheet.replaceSync(style)
        document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet]
      }
      counter++
    },
    remove() {
      counter--
      if (counter === 0 && sheet) {
        const removed = sheet
        document.adoptedStyleSheets = document.adoptedStyleSheets.filter(
          (item) => item !== removed,
        )
        sheet = null
      }
    },
  }
}

export function styleHookSingleton() {
  const sheet = stylesheetSingleton()
  return (styles: string, isDynamic?: boolean) => {
    useEffect(() => {
      sheet.add(styles)
      return () => sheet.remove()
    }, [styles && isDynamic])
  }
}

export function styleSingleton() {
  const useStyle = styleHookSingleton()
  return function Sheet({
    styles,
    dynamic,
  }: {
    styles: string
    dynamic?: boolean
  }) {
    useStyle(styles, dynamic)
    return null
  }
}
