import { copyFile, mkdir } from 'node:fs/promises'

const django = new URL('../../backend/static/serviceflow/fonts/', import.meta.url)
const licenses = new URL('../dist/licenses/', import.meta.url)
const fontPackages = [
  ['dm-sans', 'dm-sans-latin-wght-normal.woff2'],
  ['vazirmatn', 'vazirmatn-arabic-wght-normal.woff2'],
]

await Promise.all([mkdir(django, { recursive: true }), mkdir(licenses, { recursive: true })])
for (const [name, file] of fontPackages) {
  const source = new URL('../node_modules/@fontsource-variable/' + name + '/', import.meta.url)
  await Promise.all([
    copyFile(new URL('files/' + file, source), new URL(name + '.woff2', django)),
    copyFile(new URL('LICENSE', source), new URL(name + '-OFL.txt', django)),
    copyFile(new URL('LICENSE', source), new URL(name + '-OFL.txt', licenses)),
  ])
}
