import { readFile, readdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'

const base = new URL('../src/', import.meta.url)
const locale = new URL('i18n/locales/', base)
const names = (await readdir(new URL('en/', locale))).filter(name => name.endsWith('.json'))
const persian = (await readdir(new URL('fa/', locale))).filter(name => name.endsWith('.json'))
const definitions = new Set()
const templateParts = (message) => [...message.matchAll(/{{(\w+)}}/g)].map((match) => match[1]).sort().join(',')
let errors = 0

function fail(message) {
  console.error(message)
  errors += 1
}

if (String(names.sort()) !== String(persian.sort())) fail('Locale namespaces must match.')
for (const name of names) {
  const en = JSON.parse(await readFile(new URL('en/' + name, locale), 'utf8'))
  const fa = JSON.parse(await readFile(new URL('fa/' + name, locale), 'utf8'))
  if (String(Object.keys(en).sort()) !== String(Object.keys(fa).sort()))
    fail('Locale keys do not match for ' + name)
  for (const [key, value] of Object.entries(en)) {
    const full = name.replace(/\.json$/, '') + ':' + key
    definitions.add(full)
    if (key.endsWith('_other') && typeof en[key.replace(/_other$/, '_one')] === 'string')
      definitions.add(full.replace(/_other$/, ''))
    if (typeof value !== 'string' || typeof fa[key] !== 'string' || !fa[key].trim() ||
        templateParts(value) !== templateParts(fa[key]))
      fail('Invalid message or interpolation for ' + full)
  }
}

const asset = await readdir(base, { recursive: true })
for (const file of asset) {
  if (!/\.tsx?$/.test(file) || /(^|\/)test\//.test(file)) continue
  const filename = fileURLToPath(new URL(file, base))
  const src = ts.createSourceFile(filename, await readFile(filename, 'utf8'), ts.ScriptTarget.Latest, true)
  function visit(node) {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === 'tr') {
      const argument = node.arguments[0]
      const values = ts.isConditionalExpression(argument) ? [argument.whenTrue, argument.whenFalse] : [argument]
      for (const key of values)
        if (ts.isStringLiteral(key) && !definitions.has(key.text)) fail(filename + ' uses missing key ' + key.text)
    }
    if (ts.isJsxText(node)) {
      const value = node.getText(src).trim()
      if (/[A-Za-z]/.test(value) && !['Service', 'Flow', 'English', 'ServiceFlow'].includes(value))
        fail(filename + ' contains untranslated JSX text ' + value)
    }
    ts.forEachChild(node, visit)
  }
  visit(src)
}

if (errors) process.exitCode = 1
else console.log('Translation keys, placeholders, and JSX text verified.')
