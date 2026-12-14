// Packs the code runtime that every converted model carries (plugins/evani-mesh/backend/emesh/codegen/page.min.js).
//   node tools/build-codegen.mjs
// The converter (Python) only reads the packed file, so converting never needs Node. Run this after
// changing plugins/evani-mesh/backend/emesh/codegen/runtime.js or page.js; tests/test_codegen.py fails if it is stale.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const DIR = path.join(REPO, 'plugins/evani-mesh/backend/emesh/codegen')

// Shader text marked /*glsl*/ loses its comments, indentation and the spaces around punctuation.
// The "#version" line keeps its own line break, as GLSL requires.
export function packShaders(source) {
  return source.replace(/\/\*glsl\*\/`([^`]*)`/g, (_, code) => {
    let head = ''
    let body = code
    const version = /^#version[^\n]*\n/.exec(code)
    if (version) {
      head = version[0]
      body = code.slice(head.length)
    }
    body = body.replace(/\/\/[^\n]*/g, '').replace(/\s+/g, ' ')
      .replace(/ ?([=,;(){}+\-*/<>?:&|!]) ?/g, '$1').trim()
    if (/[`\\$]/.test(body)) throw new Error('shader text needs escaping')
    return '`' + head + body + '`'
  })
}

export const glslPlugin = {
  name: 'pack-glsl',
  setup(b) {
    b.onLoad({ filter: /codegen[\\/]runtime\.js$/ }, async (args) => ({
      contents: packShaders(await fs.promises.readFile(args.path, 'utf8')), loader: 'js',
    }))
  },
}

export async function packPage() {
  const out = await build({
    entryPoints: [path.join(DIR, 'page.js')], bundle: true, format: 'iife', minify: true, write: false,
    target: 'es2022', define: { REFERENCE: 'false' }, plugins: [glslPlugin], logLevel: 'silent', charset: 'utf8',
  })
  const code = out.outputFiles[0].text.trim()
  if (code.includes('</script') || code.includes('{{')) throw new Error('the packed code cannot sit in the page as it is')
  return code
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const code = await packPage()
  if (process.argv.includes('--check')) {
    const have = fs.existsSync(path.join(DIR, 'page.min.js')) ? fs.readFileSync(path.join(DIR, 'page.min.js'), 'utf8') : ''
    if (have.replace(/\r\n/g, '\n') !== code + '\n') { // a checkout may have turned the line end into CRLF
      console.error('plugins/evani-mesh/backend/emesh/codegen/page.min.js is stale: run node tools/build-codegen.mjs')
      process.exit(1)
    }
    console.log('page.min.js is up to date')
  } else {
    fs.writeFileSync(path.join(DIR, 'page.min.js'), code + '\n')
    console.log(`page.min.js written: ${Buffer.byteLength(code)} bytes`)
  }
}
