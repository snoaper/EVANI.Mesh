// Writes tab/index.html (the Evani tab's page: the bundle sits beside it) and the test harness page
// (the same page with a stand-in Evani bridge loaded first).
import fs from 'node:fs'
const html = fs.readFileSync('web/index.html', 'utf8').replace('src="dist/emesh.js"', 'src="emesh.js"')
if (!html.includes('src="emesh.js"')) throw new Error('bundle script tag not found')
fs.mkdirSync('tab', { recursive: true })
fs.writeFileSync('tab/index.html', html)
fs.writeFileSync('tests/tab_harness/index.html', html.replace('<script src="emesh.js">', '<script src="fake-evani.js"></script>\n<script src="emesh.js">'))
console.log('tab/index.html and tests/tab_harness/index.html written')
