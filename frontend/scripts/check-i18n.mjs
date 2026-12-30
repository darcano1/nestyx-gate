// Fails when a translation is missing, left over, or uses other placeholders than English.
import { readFileSync } from 'node:fs'

const load = (code) =>
  JSON.parse(readFileSync(new URL(`../src/i18n/${code}.json`, import.meta.url), 'utf8'))

const flatten = (value, prefix = '') =>
  Object.entries(value).flatMap(([key, child]) =>
    typeof child === 'string' ? [[prefix + key, child]] : flatten(child, `${prefix}${key}.`),
  )

const variables = (text) => [...text.matchAll(/{{\s*(\w+)/g)].map((m) => m[1]).sort().join()

const source = new Map(flatten(load('en')))
const problems = []
for (const code of ['it']) {
  const target = new Map(flatten(load(code)))
  for (const [key, text] of source) {
    if (!target.has(key)) problems.push(`${code}: missing ${key}`)
    else if (variables(text) !== variables(target.get(key))) problems.push(`${code}: placeholders differ in ${key}`)
  }
  for (const key of target.keys()) if (!source.has(key)) problems.push(`${code}: unknown ${key}`)
}
if (problems.length) {
  console.error(problems.join('\n'))
  process.exit(1)
}
console.log(`i18n: ${source.size} strings, translations complete`)
