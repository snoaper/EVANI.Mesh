import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const web = path.join(root, 'plugins/evani-mesh/web')
const font = path.join(root,'node_modules/@fontsource-variable/inter')
await fs.mkdir(path.join(web,'dist'), {recursive:true})
for (const [source,filename] of [['files/inter-latin-wght-normal.woff2','inter.woff2'],['LICENSE','LICENSE-INTER.txt']]) {
  const contents = await fs.readFile(path.join(font,source))
  const dest = path.join(web,'dist',filename)
  if (process.argv.includes('--check')) {
    if (!contents.equals(await fs.readFile(dest))) throw new Error(filename + ' is stale')
  } else await fs.writeFile(dest, contents)
}
const result = await build({
  entryPoints: [path.join(web, 'src/main.js')],
  outfile: path.join(web, 'dist/evani.js'),
  bundle: true, minify: true, format: 'iife', target: 'es2020',
  legalComments: 'external', write: false
})
for (const file of result.outputFiles) {
  if (process.argv.includes('--check')) {
    if ((await fs.readFile(file.path, 'utf8')).replaceAll('\r\n', '\n') !== file.text) {
      throw new Error('Viewer bundle is stale. Run npm run build.')
    }
  } else {
    await fs.mkdir(path.dirname(file.path), {recursive: true})
    await fs.writeFile(file.path, file.contents)
  }
  console.log(path.basename(file.path), file.contents.length, 'bytes')
}
