import type { TFunction } from 'i18next'

const CHOICE = /^[A-Za-z0-9._@:/+-]+(?:\|[A-Za-z0-9._@:/+-]+)+$/

/**
 * The rules of the gateway for command templates, applied line by line: the API only reports the
 * first bad template and not its line. The gateway still has the last word on save.
 */
export function templateErrors(text: string, t: TFunction): string[] {
  return text.split('\n').flatMap((raw, index) => {
    const line = raw.trim()
    if (!line) return []
    const at = (message: string) => [t('policy.line', { line: index + 1, message })]
    const words = split(line)
    if (!words) return at(t('policy.template.quotes'))
    if (words[0]?.includes('{')) return at(t('policy.template.program'))
    // Quoted arguments and placeholders aside, shell syntax is refused: there is no shell.
    const syntax = /[;|&<>()$`*?~#]/.exec(line.replace(/'[^']*'|"[^"$`]*"|\{[^{}\s]*\}/g, ''))
    if (syntax) return at(t('policy.template.shell', { character: syntax[0] }))
    const unknown = words.find((word) => {
      const inner = /^\{(.*)\}$/.exec(word)?.[1]
      return inner !== undefined && !['int', 'word', 'path'].includes(inner) && !CHOICE.test(inner)
    })
    return unknown ? at(t('policy.template.placeholder', { word: unknown.slice(0, 40) })) : []
  })
}

/** Words as a POSIX shell would split them; null for an unclosed quote. */
function split(line: string): string[] | null {
  const words: string[] = []
  const pattern = /\s*((?:[^\s'"\\]+|'[^']*'|"(?:[^"\\]|\\.)*"|\\.)+)/y
  let match: RegExpExecArray | null
  let end = 0
  while ((match = pattern.exec(line))) {
    end = pattern.lastIndex
    words.push((match[1] ?? '').replace(/'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)/g, '$1$2$3'))
  }
  return line.slice(end).trim() ? null : words
}
