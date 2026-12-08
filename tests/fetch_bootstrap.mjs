// E.Mesh's own files onto a PC with none (tools/emesh-fetch.mjs, the step Evani.App runs before `emesh.cmd ctl install`).
//   node tests/fetch_bootstrap.mjs            local checks (a clone of this repo over file://, a zip like GitHub's)
//   node tests/fetch_bootstrap.mjs --online   also asks GitHub for a repo that doesn't exist (no-access), git and zip
// Everything happens in .evani/tmp/emesh-install-fetch/ (throwaway folders); nothing outside it is written.
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { fetchEmesh, gitReason, isEmesh, parseSource, zipDownload, WORDS } from '../tools/emesh-fetch.mjs'

const REPO = path.resolve(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), '..')
const TMP = path.join(REPO, '.evani', 'tmp', 'emesh-install-fetch', `t${Date.now()}`)
fs.mkdirSync(TMP, { recursive: true })
let failed = 0
const check = (name, ok, extra = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${extra ? `  (${extra})` : ''}`)
  if (!ok) failed++
}
const leftovers = (dest) => fs.readdirSync(path.dirname(dest)).filter((n) => n.startsWith(`${path.basename(dest)}.download-`))
const fileUrl = `file:///${REPO.split(path.sep).join('/')}`

// Addresses
check('a GitHub address is taken', parseSource('https://github.com/snoaper/EVANI.Mesh')?.git === 'https://github.com/snoaper/EVANI.Mesh.git')
check('…with .git too', parseSource('https://github.com/snoaper/EVANI.Mesh.git')?.zip === 'https://codeload.github.com/snoaper/EVANI.Mesh/zip/refs/heads/main')
check('anything else is refused', ['http://github.com/a/b', 'https://evil.com/a/b', 'https://github.com/a/b/c', 'https://github.com/a/..', 'C:/x', 'https://github.com/a/b?x=1'].every((s) => parseSource(s) === 'bad'))
check('file:// only for tests', parseSource(fileUrl) === 'bad' && parseSource(fileUrl, { allowFile: true })?.kind === 'file')
check('git words: offline', gitReason("fatal: unable to access 'https://github.com/a/b.git/': Could not resolve host: github.com") === 'offline')
check('git words: private or gone', gitReason("fatal: could not read Username for 'https://github.com': terminal prompts disabled") === 'no-access' && gitReason('remote: Repository not found.') === 'no-access')

// No address, a bad one, a folder with something in it: plain words, nothing touched.
let a = await fetchEmesh({ source: '', dest: path.join(TMP, 'none', 'E.Mesh') })
check('no address: no-source, nothing made', !a.ok && a.reason === 'no-source' && a.message === WORDS['no-source'] && !fs.existsSync(path.join(TMP, 'none')))
a = await fetchEmesh({ source: 'https://example.com/x.git', dest: path.join(TMP, 'bad', 'E.Mesh') })
check('bad address: bad-source', !a.ok && a.reason === 'bad-source' && !fs.existsSync(path.join(TMP, 'bad')))
const full = path.join(TMP, 'full', 'E.Mesh')
fs.mkdirSync(full, { recursive: true })
fs.writeFileSync(path.join(full, 'owner-file.txt'), 'mine')
a = await fetchEmesh({ source: fileUrl, dest: full, allowFile: true })
check('a folder with files in it is left alone', !a.ok && a.reason === 'folder-not-empty' && fs.readdirSync(full).join() === 'owner-file.txt' && leftovers(full).length === 0)

// A clone (git): into a new download folder, checked, then placed; the download folder is gone.
const dest = path.join(TMP, 'clean', 'E.Mesh')
fs.mkdirSync(dest, { recursive: true }) // Evani.App's own E.Mesh folder may already exist, empty
const status = path.join(TMP, 'clean', 'fetch-status.json')
a = await fetchEmesh({ source: fileUrl, dest, status, allowFile: true })
const head = spawnSync('git', ['-C', REPO, 'rev-parse', 'HEAD'], { encoding: 'utf8' }).stdout.trim()
check('git clone into an empty folder', a.ok && a.method === 'git' && isEmesh(dest), JSON.stringify(a))
check('…the latest commit, one commit deep', a.commit === head && spawnSync('git', ['-C', dest, 'rev-list', '--count', 'HEAD'], { encoding: 'utf8' }).stdout.trim() === '1')
check('…no download folder left', leftovers(dest).length === 0)
check('…its status says done', JSON.parse(fs.readFileSync(status, 'utf8')).state === 'done')
check('…the big files stay out (no models, no .venv)', !fs.existsSync(path.join(dest, 'models')) && !fs.existsSync(path.join(dest, '.venv')))
a = await fetchEmesh({ source: fileUrl, dest, allowFile: true })
check('a second fetch never overwrites it', !a.ok && a.reason === 'folder-not-empty')

// A zip like GitHub's (one top folder), served locally: unpacked with Windows' tar, checked, placed.
const zipFile = path.join(TMP, 'served.zip')
spawnSync('git', ['-C', REPO, 'archive', '--format=zip', '--prefix=EVANI.Mesh-main/', '-o', zipFile, 'HEAD'])
const srv = http.createServer((req, res) => {
  if (req.url === '/ok.zip') { res.writeHead(200, { 'content-length': fs.statSync(zipFile).size }); fs.createReadStream(zipFile).pipe(res) }
  else if (req.url === '/junk.zip') { res.writeHead(200); res.end('not a zip') }
  else { res.writeHead(404); res.end() }
})
await new Promise((r) => srv.listen(0, '127.0.0.1', r))
const base = `http://127.0.0.1:${srv.address().port}`
for (const [name, url, want] of [['zip like GitHub’s', '/ok.zip', null], ['a zip that isn’t one', '/junk.zip', 'bad-download'], ['a 404 (private or gone)', '/missing.zip', 'no-access']]) {
  const st = path.join(TMP, `zip-${want || 'ok'}`)
  fs.mkdirSync(st, { recursive: true })
  const r = await zipDownload(`${base}${url}`, st, () => {})
  check(name, want ? !r.ok && r.reason === want : r.ok && isEmesh(r.tree), JSON.stringify(r))
}
srv.close()
const off = path.join(TMP, 'zip-offline')
fs.mkdirSync(off)
const r = await zipDownload('http://127.0.0.1:9/none.zip', off, () => {})
check('zip with nothing answering: offline', !r.ok && r.reason === 'offline')

if (process.argv.includes('--online')) {
  for (const git of [true, false]) {
    const d = path.join(TMP, `online-${git ? 'git' : 'zip'}`, 'E.Mesh')
    const o = await fetchEmesh({ source: 'https://github.com/evani-no-such-owner-7f3a/no-such-repo-7f3a', dest: d, git })
    check(`GitHub, a repo that doesn't exist (${git ? 'git' : 'zip'}): no-access`, !o.ok && o.reason === 'no-access' && leftovers(d).length === 0 && !fs.existsSync(d), JSON.stringify(o))
  }
}
console.log(failed ? `${failed} FAILED` : 'all passed')
process.exitCode = failed ? 1 : 0
