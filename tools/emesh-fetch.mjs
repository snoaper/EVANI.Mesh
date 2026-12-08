// E.Mesh's own files onto a PC that has none yet: the step Install needs before `emesh.cmd ctl install` can run.
//
//   node tools/emesh-fetch.mjs --source <address> --dest <E.Mesh folder> [--status <file>] [--allow-file]
//
// This is the reference for Evani.App's side (it can't run anything from E.Mesh's folder while that folder is empty, so the
// fetch has to live there; Evani.App ports or carries this file, standard Node only, no packages). What it does:
//   1. --source: https://github.com/<owner>/<repo>[.git] (file:///... only with --allow-file, for tests). No address: a
//      plain "no-source" answer, nothing touched.
//   2. --dest must not exist yet, or be an empty folder. A folder with anything in it is never touched ("folder-not-empty").
//   3. Downloads into a NEW, empty folder beside it (<dest>.download-<random>), never into --dest itself:
//      git on PATH: `git clone --depth 1 --single-branch --no-tags` (a private repo uses the PC's own git or gh sign-in
//      through git's credential helper; nothing is asked for, stored or printed: GIT_TERMINAL_PROMPT=0, GCM_INTERACTIVE=never);
//      no git: GitHub's zip of the main branch (public repos only), unpacked with Windows' own tar.exe.
//   4. Checks what came down is E.Mesh (emesh.cmd, the launcher, setup, the tab), running nothing from it.
//   5. Only then puts it in place: a rename of the checked folder to --dest. The download folder is removed afterwards,
//      and on any failure (it is this program's own, made empty a moment before).
// Progress (and the end) is written to --status as JSON: {state: "fetching"|"done"|"failed", pct, text, ...}.
// Last line on stdout: one line of JSON {ok, method, dest, commit, reason, message}. The address is never printed with
// anything a credential helper might add to it.
import { spawn, spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

export const REQUIRED = ['emesh.cmd', 'backend/emesh/launcher.py', 'setup/setup.py', 'tab/manifest.json']
export const FETCH_TIMEOUT_MS = 15 * 60 * 1000

export const WORDS = {
  'no-source': 'E.Mesh’s files aren’t published anywhere Evani.App can fetch them from yet, so Install can’t get them. Nothing was changed on this PC.',
  'bad-source': 'E.Mesh’s download address isn’t a GitHub address Evani.App can use. Nothing was changed on this PC.',
  offline: 'E.Mesh’s files couldn’t be downloaded: this PC can’t reach GitHub right now. Check the internet connection, then click Retry.',
  'no-access': 'E.Mesh’s files couldn’t be downloaded: the place they are kept is private or gone, and this PC isn’t signed in to it. Nothing was changed on this PC.',
  'folder-not-empty': 'E.Mesh’s folder on this PC already has other files in it, so Install leaves it alone. Nothing was changed.',
  'bad-download': 'What was downloaded isn’t E.Mesh, so it wasn’t used. Click Retry; if it happens again, the download address needs checking.',
  failed: 'E.Mesh’s files couldn’t be downloaded. Click Retry.',
}

/** The one address form taken: https://github.com/<owner>/<repo>[.git] (and file:/// for tests). null: not usable. */
export function parseSource(raw, { allowFile = false } = {}) {
  const s = typeof raw === 'string' ? raw.trim() : ''
  if (!s) return null
  const gh = /^https:\/\/github\.com\/([A-Za-z0-9-]{1,39})\/([A-Za-z0-9._-]{1,100}?)(?:\.git)?\/?$/.exec(s)
  if (gh && gh[2] !== '.' && gh[2] !== '..') {
    return { kind: 'github', git: `https://github.com/${gh[1]}/${gh[2]}.git`, zip: `https://codeload.github.com/${gh[1]}/${gh[2]}/zip/refs/heads/main` }
  }
  if (allowFile && /^file:\/\/\//i.test(s)) return { kind: 'file', git: s, zip: null }
  return 'bad'
}

/** Why git failed, from its own words (stderr), as one of WORDS' keys. */
export function gitReason(stderr) {
  const t = String(stderr || '')
  if (/could not resolve host|failed to connect|connection (?:timed out|refused|reset)|unable to access .*(?:timed out|resolve)|network is unreachable|SSL_connect|schannel/i.test(t)) return 'offline'
  if (/repository not found|authentication failed|could not read (?:username|password)|terminal prompts disabled|access denied|403|404/i.test(t)) return 'no-access'
  if (/does not appear to be a git repository|not found/i.test(t)) return 'no-access'
  return 'failed'
}

export function isEmesh(dir) {
  return REQUIRED.every((f) => {
    try {
      return fs.statSync(path.join(dir, f)).isFile()
    } catch {
      return false
    }
  })
}

function emptyOrMissing(dir) {
  try {
    const st = fs.lstatSync(dir)
    if (!st.isDirectory() || st.isSymbolicLink()) return false
    return fs.readdirSync(dir).length === 0
  } catch (e) {
    return e && e.code === 'ENOENT'
  }
}

function hasGit() {
  try {
    const r = spawnSync('git', ['--version'], { windowsHide: true, timeout: 20000, encoding: 'utf8' })
    return r.status === 0 && /git version/i.test(r.stdout || '')
  } catch {
    return false
  }
}

function writeStatus(file, data) {
  if (!file) return
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true })
    const tmp = `${file}.${process.pid}.tmp`
    fs.writeFileSync(tmp, JSON.stringify({ ...data, at: Date.now() }))
    fs.renameSync(tmp, file)
  } catch {
    // progress is only a nicety; the answer line is what counts
  }
}

function gitClone(src, into, onPct) {
  return new Promise((resolve) => {
    const env = { ...process.env, GIT_TERMINAL_PROMPT: '0', GCM_INTERACTIVE: 'never', GIT_ASKPASS: '', SSH_ASKPASS: '', GIT_LFS_SKIP_SMUDGE: '1' }
    const args = ['-c', 'core.longpaths=true', '-c', 'credential.interactive=false', '-c', 'core.autocrlf=false',
      'clone', '--depth', '1', '--single-branch', '--no-tags', '--progress', src, into]
    let err = ''
    let child
    try {
      child = spawn('git', args, { windowsHide: true, env, stdio: ['ignore', 'ignore', 'pipe'] })
    } catch (e) {
      resolve({ ok: false, stderr: String(e && e.message) })
      return
    }
    const timer = setTimeout(() => {
      err += '\nconnection timed out'
      try { child.kill() } catch {}
    }, FETCH_TIMEOUT_MS)
    child.stderr.on('data', (d) => {
      const t = d.toString('utf8')
      err = (err + t).slice(-8000)
      const m = /Receiving objects:\s+(\d+)%/.exec(t)
      if (m) onPct(Number(m[1]))
    })
    child.on('error', (e) => { err += `\n${e.message}` })
    child.on('close', (code) => {
      clearTimeout(timer)
      resolve({ ok: code === 0, stderr: err })
    })
  })
}

export async function zipDownload(url, staging, onPct) {
  let res
  try {
    res = await fetch(url, { redirect: 'follow', signal: AbortSignal.timeout(FETCH_TIMEOUT_MS), headers: { 'User-Agent': 'Evani.App E.Mesh install' } })
  } catch {
    return { ok: false, reason: 'offline' }
  }
  if (res.status === 404 || res.status === 403 || res.status === 401) return { ok: false, reason: 'no-access' }
  if (!res.ok || !res.body) return { ok: false, reason: 'failed' }
  const total = Number(res.headers.get('content-length') || 0)
  const zip = path.join(staging, 'emesh.zip')
  const out = fs.createWriteStream(zip)
  let got = 0
  try {
    for await (const chunk of res.body) {
      got += chunk.length
      if (total) onPct(Math.round((100 * got) / total))
      if (!out.write(chunk)) await new Promise((r) => out.once('drain', r))
    }
  } catch {
    out.destroy()
    return { ok: false, reason: 'offline' }
  }
  await new Promise((r) => out.end(r))
  const unpacked = path.join(staging, 'unpacked')
  fs.mkdirSync(unpacked)
  const tar = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe')
  const r = spawnSync(tar, ['-xf', zip, '-C', unpacked], { windowsHide: true, timeout: 10 * 60 * 1000 })
  fs.rmSync(zip, { force: true })
  if (r.status !== 0) return { ok: false, reason: 'bad-download' }
  const tops = fs.readdirSync(unpacked)
  if (tops.length !== 1) return { ok: false, reason: 'bad-download' }
  return { ok: true, tree: path.join(unpacked, tops[0]) }
}

/** Fetches E.Mesh into dest. Never throws; resolves with the answer object. */
export async function fetchEmesh({ source, dest, status = '', allowFile = false, git = hasGit() }) {
  const answer = (o) => {
    const a = { ok: !!o.ok, method: o.method || null, dest, commit: o.commit || null, reason: o.reason || null, message: o.message || WORDS[o.reason] || '' }
    writeStatus(status, { state: a.ok ? 'done' : 'failed', pct: a.ok ? 100 : 0, text: a.ok ? 'E.Mesh’s files are in place' : a.message, reason: a.reason, method: a.method })
    return a
  }
  const src = parseSource(source, { allowFile })
  if (!src) return answer({ reason: 'no-source' })
  if (src === 'bad') return answer({ reason: 'bad-source' })
  if (typeof dest !== 'string' || !path.isAbsolute(dest)) return answer({ reason: 'failed', message: 'E.Mesh’s folder isn’t a full path.' })
  if (!emptyOrMissing(dest)) return answer({ reason: 'folder-not-empty' })
  if (!git && !src.zip) return answer({ reason: 'failed', message: 'Getting E.Mesh’s files needs git on this PC for this address.' })

  // A new, empty folder of our own beside E.Mesh's folder (same drive, so placing it is one rename).
  const staging = `${dest.replace(/[\\/]+$/, '')}.download-${crypto.randomBytes(4).toString('hex')}`
  try {
    fs.mkdirSync(path.dirname(staging), { recursive: true })
    fs.mkdirSync(staging) // fails if it exists: never a folder we didn't just make
  } catch {
    return answer({ reason: 'failed', message: 'E.Mesh’s download folder couldn’t be made on this PC.' })
  }
  const method = git ? 'git' : 'zip'
  const progress = (pct) => writeStatus(status, { state: 'fetching', pct: Math.max(0, Math.min(99, pct)), text: 'Getting E.Mesh’s files', method })
  progress(0)
  try {
    let tree
    if (git) {
      tree = path.join(staging, 'EVANI.Mesh')
      const r = await gitClone(src.git, tree, progress)
      if (!r.ok) return answer({ method, reason: gitReason(r.stderr) })
    } else {
      const r = await zipDownload(src.zip, staging, progress)
      if (!r.ok) return answer({ method, reason: r.reason })
      tree = r.tree
    }
    if (!isEmesh(tree)) return answer({ method, reason: 'bad-download' })
    let commit = null
    if (git) {
      const h = spawnSync('git', ['-C', tree, 'rev-parse', 'HEAD'], { windowsHide: true, encoding: 'utf8', timeout: 20000 })
      commit = h.status === 0 ? h.stdout.trim() : null
    }
    // Placed only now, and only if E.Mesh's folder is still missing or empty.
    if (!emptyOrMissing(dest)) return answer({ method, reason: 'folder-not-empty' })
    try {
      fs.rmdirSync(dest)
    } catch {
      // it didn't exist
    }
    fs.renameSync(tree, dest)
    return answer({ ok: true, method, commit, message: 'E.Mesh’s files are in place.' })
  } catch (e) {
    return answer({ method, reason: 'failed', message: `${WORDS.failed} (${String(e && e.code || 'error')})` })
  } finally {
    fs.rmSync(staging, { recursive: true, force: true, maxRetries: 3 })
  }
}

// ---- command line
const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'))
if (isMain) {
  const arg = (n) => {
    const i = process.argv.indexOf(`--${n}`)
    return i > 0 ? process.argv[i + 1] : undefined
  }
  const flag = (n) => process.argv.includes(`--${n}`)
  const git = flag('no-git') ? false : undefined
  const a = await fetchEmesh({ source: arg('source') || '', dest: arg('dest') || '', status: arg('status') || '', allowFile: flag('allow-file'), ...(git === false ? { git } : {}) })
  process.stdout.write(`${JSON.stringify(a)}\n`)
  process.exitCode = a.ok ? 0 : 1
}
