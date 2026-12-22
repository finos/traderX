// The upstream standalone bundle inlines an older DOMPurify. Bundle the
// modular core instead, using the exact npm lock installed by the generator.
import { build } from 'esbuild'
import { copyFileSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const [policyFile, destination] = process.argv.slice(2)
const read = file => JSON.parse(readFileSync(file, 'utf8'))
const pins = read(policyFile).npm.browserAssets
const { packages } = read('package-lock.json')
for (const name of ['swagger-ui', 'dompurify']) {
  const { version, integrity } = pins[name]
  const entry = packages['node_modules/' + name]
  if (!integrity || entry.version !== version || entry.integrity !== integrity) {
    throw new Error(name + ' version or integrity differs from the browser asset policy')
  }
}

const result = await build({
  stdin: {
    contents: 'import SwaggerUI from "swagger-ui"; window.SwaggerUIBundle = SwaggerUI;',
    resolveDir: process.cwd()
  },
  bundle: true,
  platform: 'browser',
  minify: true,
  legalComments: 'external',
  metafile: true,
  outfile: join(destination, 'swagger-ui-bundle.js')
})
const inputs = Object.keys(result.metafile.inputs)
const sanitizers = inputs.filter(path => path.includes('node_modules/dompurify/'))
if (!inputs.includes('node_modules/swagger-ui/dist/swagger-ui-es-bundle-core.js') ||
    sanitizers.length !== 1 || !sanitizers[0].startsWith('node_modules/dompurify/')) {
  throw new Error('Expected Swagger UI core and the pinned DOMPurify module')
}
for (const file of ['dist/swagger-ui.css', 'dist/swagger-ui-standalone-preset.js', 'LICENSE', 'NOTICE']) {
  copyFileSync(join('node_modules/swagger-ui', file), join(destination, file.split('/').pop()))
}
copyFileSync('node_modules/dompurify/LICENSE', join(destination, 'LICENSE-DOMPurify'))
