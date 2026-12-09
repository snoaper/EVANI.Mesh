// E.Mesh page logic, shared by the web page (HTTP to the local server) and the Evani tab (project-file mailbox).
import { Viewer } from './viewer.js'
import { HttpTransport } from './transport-http.js'
import { EvaniTransport } from './transport-evani.js'
import { checkTab } from './hardware.js'
import { CodePanel } from './code.js'
import { serverState, cardFor } from './server-control.js'

const $ = (s) => document.querySelector(s)
const $$ = (s) => Array.from(document.querySelectorAll(s))
const inEvani = typeof window.evani === 'object' && window.evani !== null
const T = inEvani ? new EvaniTransport() : new HttpTransport('')

const S = {
  models: [],
  selectedId: null,
  loadedKey: null,
  loading: false,
  viewKind: 'rigged',
  pending: null, // { kind: 'file', file, url } | { kind: 'pic', pic, url }
  views: [], // more pictures of the same object from other angles, the same shape as pending (up to 3)
  addingView: false, // in the Evani tab: the next picture picked below becomes another angle
  quality: 'standard',
  online: false,
  server: null,
  paused: false,
  thumbs: new Map(),
  deleteArmed: null,
  promptBusy: false,
  stats: null,
  lastState: {},
  lib: null, // the animation library: { clips, categories, ready, byId }
  libLoading: false,
  libOpen: false,
  libCat: 'all',
  libQuery: '',
  libSig: '',
  wantPlay: null, // the picked clip to play once it is loaded
  clipKeys: new Map(), // library clip name -> the file version loaded into the viewer
  syncing: false,
  // The server's state (server-control.js): when Start or Stop was pressed, and what Evani.App's launcher said.
  srv: { view: null, starting: 0, stopping: 0, installing: 0, wasOnline: false, service: null, busy: false, refusal: null, fetchProblem: '', fetchMsg: null },
}

const MAX_PICTURES = 4 // pictures of one object per model, the chosen one included
const FILE_NAMES = { glb: 'model.glb', obj: 'model-obj.zip', fbx: 'model.fbx', rigged: 'animated.glb', rigfbx: 'animated.fbx' }
const EXPORT_OF = { obj: 'obj', fbx: 'fbx', rigfbx: 'rigfbx' }
const LABEL = { glb: 'GLB', obj: 'OBJ', fbx: 'FBX', rigged: 'Animated GLB', rigfbx: 'Animated FBX' }

let viewer = null
let codePanel = null // "Convert to code" (code.js)

function msg(text, bad = false) {
  const el = $('#msg')
  el.textContent = text || ''
  el.classList.toggle('bad', !!bad)
  el.title = text || ''
}

function slug(text) {
  return (text || 'model').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'model'
}

function fmtBytes(n) {
  if (!n) return ''
  return n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

function ago(t) {
  const s = Math.max(0, Date.now() / 1000 - t)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  return new Date(t * 1000).toLocaleDateString()
}

const selected = () => S.models.find((m) => m.id === S.selectedId) || null
const active = (m) => m && (m.state === 'queued' || m.state === 'running')
const canManage = (m) => S.online && !!m && (!inEvani || T.canManage(m))
const START_SERVER = 'E.Mesh is stopped: press Start E.Mesh in the middle of the tab.'
const serverActionHint = () => S.online ? 'The E.Mesh server has not loaded this saved model yet.' : START_SERVER
// A readable name from a file name: 'SES-how-to-keep-apples' -> 'How to keep apples',
// 'Screenshot 2026-12-04 135214' -> 'Screenshot, 4 Dec 2026'. The full name stays on hover.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
function niceName(raw) {
  let n = String(raw || 'Model').replace(/\.(png|jpe?g|webp)$/i, '').replace(/^eval-/i, '')
  const shot = /^screenshot[ _-]*(\d{4})-(\d{2})-(\d{2})/i.exec(n)
  if (shot) return `Screenshot, ${Number(shot[3])} ${MONTHS[Number(shot[2]) - 1] || ''} ${shot[1]}`.trim()
  // A leading date and time stamp ('2026-12-01_2131_robot') says nothing the list's own "5 h ago" doesn't.
  const stamp = /^\d{4}-\d{2}-\d{2}(?:[ _-]+\d{4,6})?[ _-]+(?=\S)/.exec(n)
  if (stamp && n.length > stamp[0].length + 2) n = n.slice(stamp[0].length)
  n = n.replace(/^[A-Z]{2,4}[-_ ]+(?=[a-z])/, '').replace(/[-_]+/g, ' ').replace(/\s+/g, ' ').trim()
  return n ? n.charAt(0).toUpperCase() + n.slice(1) : 'Model'
}
// Rigging said "not a standing character" (now a calm result; older jobs saved it as a failure).
const rigRefused = (m) => !!(m && m.task === 'rig' &&
  ((m.result && m.result.rig && m.result.rig.refused) || (m.state === 'failed' && /standing character/i.test(m.error || ''))))
const notCharacter = (m) => !!(m && m.has_model && !m.files.rigged &&
  ((m.result && m.result.character && m.result.character.standing === false) || rigRefused(m)))

function taskWords(m) {
  if (m.task === 'rig') return 'Rigging'
  if (m.task === 'export') return 'Exporting'
  if (m.task === 'anim') return 'Adding animations'
  if (m.task === 'code') return 'Converting to code'
  return 'Making the 3D model'
}

// ------------------------------------------------------------------ status and history
// The pill is a short live status only (stopped, starting, running, installing, error); the details are on hover.
function renderStatus() {
  const box = $('#status')
  const text = $('#status-text')
  const view = S.srv.view || serverState({})
  box.classList.remove('ok', 'working', 'off', 'starting', 'stopping', 'installing')
  // 'working', not 'busy': .busy is the progress overlay over the viewer.
  const cls = { running: S.server?.busy ? 'working' : 'ok', starting: 'starting', stopping: 'stopping', installing: 'installing' }
  box.classList.add(cls[view.state] || 'off')
  text.textContent = view.pill
  let more = view.note || ''
  if (view.state === 'running') {
    const s = S.server || {}
    const card = s.gpu ? s.gpu.replace(/^NVIDIA\s+/i, '').replace(/GeForce\s+/i, '') : 'no graphics card'
    more = `${s.busy ? 'Working' : 'Ready'} · ${s.model || s.engine} · ${card}${s.blender ? '' : ' · rigging needs setup'}`
  }
  box.title = more ? `E.Mesh: ${view.pill}. ${more}` : `E.Mesh: ${view.pill}`
  text.title = box.title
  $('#srv-stop').hidden = !view.canStop
  $('#srv-stop').textContent = view.state === 'installing' ? 'Stop install' : 'Stop E.Mesh' // Stop ends an install too (ctl stop)
  $('#srv-stop').disabled = false // Stop always works, even while a Start is still on its way
}

// A refused Start, Stop or Install (Evani.App's own words: busy, needs a click, can't run here, ...) follows one rule.
// Where: in the centred card while one covers the work area (it hides the actions bar and its #msg); with no card
// (E.Mesh running, where Stop is the only server button) right under the Stop button that was just pressed, above
// everything, since #msg may be under Convert to code or far below at narrow widths.
// How long: until a later Start, Stop or Install is answered, the server's state moves on by itself (the first state
// after the refusal is noted, any other one clears it), or the owner closes the words. While an action is on its way
// the old words step aside: its own answer replaces them.
// S.srv.refusal = { action, text, state } (state '' until the first settled look after the refusal).
function refuse(action, error) {
  const text = String((error && error.message) || '').trim() || `E.Mesh’s ${action === 'install' ? 'Install' : action === 'stop' ? 'Stop' : 'Start'} did not go through.`
  S.srv.refusal = { action, text, state: '' }
}

// Install refused because E.Mesh's own files couldn't be got (Evani.App's reason: offline, private or
// gone, a download that isn't E.Mesh, a folder with other files): its words get a card of their own with Retry (0.5.7).
const FETCH_REASONS = ['fetch-failed', 'offline', 'no-access', 'bad-source', 'bad-download', 'folder-not-empty', 'stopped']
function fetchRefusal(action, e) {
  const reason = e && e.data && e.data.reason
  return action === 'install' && typeof reason === 'string' && FETCH_REASONS.includes(reason)
}

function noteRefusalState(view) {
  const r = S.srv.refusal
  if (!r || S.srv.busy) return
  if (!r.state) r.state = view.state
  else if (r.state !== view.state) S.srv.refusal = null // the launcher moved on by itself: the words are stale
}

// The words of a fetch refusal stay on the card (also through installing -> not-installed) until the next Install click
// is answered, Evani.App's status shows another message, or E.Mesh is installed or found elsewhere (0.5.9).
function setFetchProblem(text) {
  S.srv.fetchProblem = text
  S.srv.fetchMsg = null // the status message at the first look after the refusal; a different one later is a new message
}
function keepFetchProblem(view, service) {
  if (!S.srv.fetchProblem) return
  if (view.state === 'not-installed') {
    const m = (service && service.message) || ''
    if (S.srv.fetchMsg === null) S.srv.fetchMsg = m
    else if (m && m !== S.srv.fetchMsg) setFetchProblem('')
  } else if (view.state !== 'installing') setFetchProblem('') // installed or found elsewhere: the reason is old
}

function renderSaid(text) {
  $('#srv-said').hidden = !text
  $('#srv-said-text').textContent = text || ''
}

// The big centred card over the work area: Install, Start, the install's progress, or how it stopped.
function renderServerCard() {
  const view = S.srv.view || serverState({})
  const svc = S.srv.service
  const canStart = T.can('start')
  const c = cardFor(view, { canStart, canInstall: T.can('install'), downloadWords: svc?.download || '', fetchProblem: S.srv.busy ? '' : S.srv.fetchProblem })
  let refusal = S.srv.busy || !S.srv.refusal ? '' : S.srv.refusal.text
  if (refusal && c.status && refusal === c.status) refusal = '' // the same words already show under the button (an install refused with the status words)
  const box = $('#srv')
  box.hidden = !c.title
  box.dataset.state = view.state
  renderSaid(c.title ? '' : refusal)
  if (!c.title) return
  const set = (id, text) => {
    const el = $(id)
    el.hidden = !text
    el.textContent = text || ''
  }
  $('#srv-title').textContent = c.title
  set('#srv-note', c.note)
  set('#srv-text', c.text)
  set('#srv-status', c.status)
  set('#srv-small', c.small)
  set('#srv-hint', [refusal, c.hint].filter(Boolean).join(' '))
  $('#srv-hint').classList.toggle('bad', !!refusal)
  $('#srv-spin').hidden = !c.spin
  $('#srv-bar-box').hidden = c.bar == null
  if (c.bar != null) $('#srv-bar').style.width = `${Math.max(2, Math.min(100, c.bar))}%`
  const go = $('#srv-go')
  go.hidden = !c.button
  go.textContent = c.button || ''
  go.dataset.action = c.action || ''
  go.disabled = !!c.disabled || S.srv.busy
}

async function serverAction(action) {
  if (S.srv.busy && action !== 'stop') return
  const before = S.srv.view // shown again at once if this one is refused, not the "Starting…" or "Stopping…" stand-in
  S.srv.busy = true
  renderStatus()
  renderServerCard()
  try {
    if (action === 'stop') {
      S.srv.stopping = Date.now()
      S.srv.starting = 0
      const install = before?.state === 'installing'
      if (!install) { // stopping an install keeps its card until the launcher says it ended
        S.srv.installing = 0
        S.srv.view = serverState({ health: { ok: true, server: S.server || {} }, stopping: S.srv.stopping })
        renderStatus()
        renderServerCard()
      }
      await T.stopServer({ install, online: S.online })
      // Only now is the "installer getting ready" hold let go: if Stop was refused, Evani.App still holds the install
      // and the tab must keep showing it (with Stop install), not fall back to Install.
      S.srv.installing = 0
    } else if (action === 'start') {
      S.srv.starting = Date.now()
      S.srv.stopping = 0
      S.srv.wasOnline = false
      S.srv.view = serverState({ starting: S.srv.starting })
      renderStatus()
      renderServerCard()
      const r = await T.startServer()
      if (r && r.ok === false) throw new Error(r.message || 'E.Mesh did not start.')
    } else if (action === 'install') {
      const r = await T.installServer()
      if (r && r.ok === false) throw new Error(r.message || 'The install did not start.')
      S.srv.service = r && r.state ? r : S.srv.service
      // Evani.App's own answer while the installer is still getting ready (no install progress yet): hold "installing".
      S.srv.installing = r && r.state === 'installing' && !r.install ? Date.now() : 0
    }
    S.srv.refusal = null // answered: an earlier refusal's words are stale
    setFetchProblem('')
  } catch (e) {
    if (action === 'start') S.srv.starting = 0
    if (action === 'stop') S.srv.stopping = 0
    if (before && (action === 'start' || (action === 'stop' && before.state !== 'installing'))) S.srv.view = before
    if (fetchRefusal(action, e)) {
      S.srv.refusal = null
      setFetchProblem(String(e.message || '').trim() || 'E.Mesh’s files couldn’t be downloaded.')
    } else {
      refuse(action, e)
      if (action === 'install') setFetchProblem('') // this click was answered (refused otherwise): the old fetch words are stale
    }
  } finally {
    S.srv.busy = false
  }
  renderStatus()
  renderServerCard()
  refresh()
}

async function thumb(m) {
  const key = `${m.id}:${(m.files.prepared || m.files.input || {}).size || 0}`
  if (S.thumbs.has(key)) return S.thumbs.get(key)
  const p = T.thumbUrl(m).catch(() => '')
  S.thumbs.set(key, p)
  return p
}

function renderHistory() {
  const list = $('#hist')
  $('#hist-count').textContent = S.models.length ? String(S.models.length) : ''
  if (!S.models.length) {
    list.innerHTML = '<li class="none">Nothing yet. Pick a picture or describe something, then make it in 3D.</li>'
    return
  }
  const keep = new Map(Array.from(list.children).map((li) => [li.dataset.id, li]))
  const frag = document.createDocumentFragment()
  for (const m of S.models) {
    let li = keep.get(m.id)
    if (!li) {
      li = document.createElement('li')
      li.className = 'item'
      li.dataset.id = m.id
      li.innerHTML = '<img alt=""><div class="t"><div class="n"></div><div class="s"></div><div class="mini"><i></i></div></div><button class="x" title="Delete" aria-label="Delete">&times;</button>'
      li.addEventListener('click', (e) => {
        if (e.target.closest('.x')) return
        select(m.id)
      })
      li.querySelector('.x').addEventListener('click', (e) => {
        e.stopPropagation()
        removeModel(li.dataset.id, li.querySelector('.x'))
      })
      thumb(m).then((url) => { if (url) li.querySelector('img').src = url })
    }
    li.classList.toggle('on', m.id === S.selectedId)
    li.querySelector('.n').textContent = niceName(m.name)
    li.querySelector('.n').title = m.name
    const s = li.querySelector('.s')
    let line = ''
    if (m.state === 'queued') line = m.queue_position > 1 ? `Waiting (${m.queue_position} in line)` : m.task === 'anim' || m.task === 'code' ? 'Waiting' : 'Waiting for the graphics card'
    else if (m.state === 'running') line = `${m.stage || taskWords(m)}: ${Math.round(m.progress * 100)}%` // the overlay's words
    else if (rigRefused(m)) line = `Ready · ${ago(m.finished || m.created)}`
    else if (m.state === 'failed') line = m.has_model ? `${m.task === 'rig' ? 'Rigging' : m.task === 'anim' ? 'Animation' : m.task === 'code' ? 'Converting to code' : 'Export'} failed` : 'Failed'
    else if (m.state === 'cancelled') line = m.has_model ? 'Ready' : 'Cancelled'
    else line = `${m.files.rigged ? 'Animated' : 'Ready'}${(m.settings && m.settings.views) > 1 ? ` · ${m.settings.views} pictures` : ''} · ${ago(m.finished || m.created)}`
    s.textContent = line
    s.title = rigRefused(m) ? 'Not a character, so it can’t be rigged' : m.error || line
    s.classList.toggle('bad', m.state === 'failed' && !rigRefused(m))
    const bar = li.querySelector('.mini')
    bar.hidden = !active(m)
    bar.querySelector('i').style.width = `${Math.round((m.progress || 0) * 100)}%`
    li.querySelector('.x').hidden = active(m) || !canManage(m)
    frag.appendChild(li)
  }
  list.replaceChildren(frag)
}

async function removeModel(id, btn) {
  if (S.deleteArmed !== id) {
    S.deleteArmed = id
    btn.textContent = 'Delete?'
    btn.style.fontSize = '12px'
    setTimeout(() => {
      if (S.deleteArmed === id) {
        S.deleteArmed = null
        btn.innerHTML = '&times;'
        btn.style.fontSize = ''
      }
    }, 3000)
    return
  }
  S.deleteArmed = null
  const m = S.models.find((x) => x.id === id)
  if (!m) return
  try {
    await T.remove(m)
    if (S.selectedId === id) {
      S.selectedId = null
      S.loadedKey = null
      viewer.clear()
    }
    await refresh()
  } catch (e) {
    msg(e.message, true)
  }
}

// ------------------------------------------------------------------ selection and viewer
function select(id) {
  if (id !== S.selectedId && codePanel) codePanel.modelChanged()
  S.selectedId = id
  S.loadedKey = null
  renderHistory()
  renderSelected()
}

function wantedKind(m) {
  return S.viewKind === 'rigged' && m.files.rigged ? 'rigged' : 'glb'
}

async function renderSelected() {
  const m = selected()
  const busy = $('#busy')
  if (m) {
    const was = S.lastState[m.id]
    S.lastState[m.id] = m.state
    if (was && was !== m.state && (m.state === 'done' || m.state === 'cancelled')) msg('')
  }
  $('#empty').hidden = !!(m && (m.has_model || active(m)))
  emptyWords(m)
  if (!m) {
    busy.hidden = true
    renderActions(null)
    return
  }
  if (active(m) && (m.task === 'generate' || !m.has_model)) {
    busy.hidden = false
    $('#busy-stage').textContent = m.state === 'queued'
      ? (m.queue_position > 1 ? `Waiting for the graphics card (${m.queue_position} in line)` : 'Waiting for the graphics card')
      : m.stage || taskWords(m)
    $('#busy-stage').title = $('#busy-stage').textContent
    $('#busy-bar').style.width = `${Math.round(m.progress * 100)}%`
    $('#busy-pct').textContent = `${Math.round(m.progress * 100)}%`
    const url = await thumb(m)
    if (url && $('#busy-img').getAttribute('src') !== url) $('#busy-img').src = url
  } else {
    busy.hidden = true
  }
  if (m.state === 'failed' && !m.has_model) msg(`That one failed: ${m.error || 'unknown error'}`, true)
  // A model still being painted is rewritten as it goes (and is too big to read in one go): it shows once it is done.
  if (m.has_model && !(active(m) && m.task === 'generate')) {
    const kind = wantedKind(m)
    const f = m.files[kind]
    const key = `${m.id}:${kind}:${f && f.size}`
    if (f && key !== S.loadedKey && !S.loading) {
      S.loading = true
      try {
        const buf = await T.loadFile(m, kind)
        const stats = await viewer.loadArrayBuffer(buf)
        $('#viewer').classList.remove('no-model')
        S.loadedKey = key
        S.stats = stats
        S.paused = false
        if (S.loadMsg && $('#msg').textContent === S.loadMsg) msg('') // a leftover "Could not show the model"
        S.loadMsg = ''
        renderAnim(stats)
        renderStats(m, stats)
      } catch (e) {
        // A file that is still being rewritten is not an error: it is tried again at the next look.
        S.loadMsg = e.saving ? e.message : `Could not show the model: ${e.message}`
        msg(S.loadMsg, !e.saving)
      } finally {
        S.loading = false
      }
    }
  } else if (viewer.root && !S.loading) {
    // This one has no model (still making, cancelled or failed): don't leave the last model on show.
    // (select() has already forgotten loadedKey, so ask the viewer what it holds.)
    viewer.clear()
    $('#viewer').classList.add('no-model')
    S.loadedKey = null
    S.stats = null
    renderAnim(null)
    renderStats(m, null)
  }
  renderActions(m)
  renderLib()
  if (m.has_model && !S.loading) syncClips(m)
}

// What the empty viewer says: the usual hint, or plainly that this job was cancelled or failed.
function emptyWords(m) {
  let title = 'Your 3D model shows here.'
  let sub = 'Drag to turn it, scroll to zoom, right-drag to move.'
  if (m && !m.has_model && m.state === 'cancelled') {
    // Say what to do from where the page is now: its picture may already be the chosen one.
    const go = $('#go').textContent || 'Make 3D model'
    const p = S.pending
    const chosen = p ? niceName(p.kind === 'file' ? p.file.name : p.pic.name) : ''
    title = 'This one was cancelled before its model was made.'
    sub = chosen && chosen === niceName(m.name)
      ? `Its picture is chosen on the left: press ${go} to make it again.`
      : `Choose its picture on the left, then press ${go} to make it again.`
  } else if (m && !m.has_model && m.state === 'failed') {
    title = 'This one couldn’t be made.'
    sub = 'The reason is under the buttons below. Try its picture again, or pick Fast quality.'
  }
  $('#empty-title').textContent = title
  $('#empty-sub').textContent = sub
}

function renderStats(m, stats) {
  const glb = (m.result && m.result.generate && m.result.generate.glb) || {}
  const parts = []
  if (stats) parts.push(`${stats.triangles.toLocaleString()} triangles`)
  if (stats && stats.textured) parts.push(glb.has_metal_rough_texture ? 'PBR textures' : 'textured')
  if (m.result && m.result.generate && m.result.generate.seconds) parts.push(`made in ${Math.round(m.result.generate.seconds)} s`)
  if ((m.settings && m.settings.views) > 1) parts.push(`from ${m.settings.views} pictures`)
  $('#stats').textContent = parts.join(' · ')
}

function renderAnim(stats) {
  const anim = $('#anim')
  const m = selected()
  const hasRig = !!(m && m.files.rigged)
  anim.hidden = !hasRig
  $$('#which .seg-btn').forEach((b) => b.classList.toggle('on', b.dataset.w === wantedKind(m || { files: {} })))
  const clip = $('#clip')
  clip.replaceChildren(...(stats ? stats.clips : []).map((n) => new Option(n, n)))
  const showingClips = stats && stats.clips.length > 0
  clip.hidden = !showingClips
  $('#play').hidden = !showingClips
  $('#bones').hidden = !showingClips
  if (showingClips) {
    viewer.play(stats.clips[0])
    $('#play').textContent = 'Pause'
  }
}

function renderActions(m) {
  const ready = !!(m && m.has_model)
  const busy = active(m)
  const canEdit = canManage(m)
  for (const b of $$('[data-dl]')) {
    const kind = b.dataset.dl
    const file = m && m.files[dlKind(m, kind)]
    const have = !!file
    const making = busy && m.task === 'export' && (m.settings._task_opts || {}).format === EXPORT_OF[kind]
    if (kind === 'glb') {
      b.disabled = !ready
      b.textContent = LABEL[kind]
    } else if (kind === 'rigged') {
      b.disabled = !have
      b.textContent = LABEL[kind]
    } else {
      const needsRig = kind === 'rigfbx' && !(m && m.files.rigged)
      b.disabled = !ready || needsRig || (!have && (busy || !canEdit))
      b.textContent = have ? LABEL[kind] : making ? 'Making…' : `Make ${LABEL[kind]}`
    }
    const extra = m && m.files.riglib && (kind === 'rigged' || kind === 'rigfbx') ? `, with ${pickedIds(m).length} library animation${pickedIds(m).length === 1 ? '' : 's'}` : ''
    b.title = have ? `Download ${LABEL[kind]} (${fmtBytes(file.size)}${extra})`
      : ready && !canEdit ? serverActionHint() : b.textContent
  }
  const rig = $('#rig')
  // Not a standing character (the server's check after making it, or a rigging that said so): grey out, calm note.
  const ch = (m && m.result && m.result.character) || {}
  const notChar = notCharacter(m)
  rig.disabled = !ready || busy || !canEdit || !S.server?.blender || notChar
  rig.textContent = busy && m.task === 'rig' ? `Rigging… ${Math.round(m.progress * 100)}%` : m && m.files.rigged ? 'Rig again' : 'Rig and animate'
  rig.title = notChar ? ch.reason || 'This doesn’t look like a standing character, so it can’t be rigged.'
    : ready && !canEdit ? serverActionHint()
      : S.server && !S.server.blender ? 'Rigging needs Blender: run "emesh setup"' : 'Adds a skeleton and preset animations (for characters and four-legged animals)'
  const note = $('#rig-note')
  note.hidden = !notChar || busy
  note.title = notChar ? rig.title : ''
  if (m && m.state === 'failed' && m.has_model && m.error && !rigRefused(m)) msg(`${m.task === 'rig' ? 'Rigging' : m.task === 'anim' ? 'Adding the animation' : m.task === 'code' ? 'Converting to code' : 'Export'} failed: ${m.error}`, true)
  if (codePanel) codePanel.render()
}

// ------------------------------------------------------------------ animation library
// Rigged characters can pick clips from the library (Meshy's, downloaded once). A pick is fitted to the selected
// character on the server (its size, its feet on the ground), shown here and added to its animated downloads.
const CLIP_RE = /^clip(\d+)$/
const PRESET_CLIPS = new Set(['Idle', 'Walk', 'Wave', 'Jump'])
const pickedIds = (m) => (m ? Object.keys(m.files).map((k) => CLIP_RE.exec(k)).filter(Boolean).map((x) => Number(x[1])) : [])
const libClip = (id) => (S.lib && S.lib.byId.get(id)) || null
// The name a picked clip has in the viewer and in the animated files (a preset may already be called that).
function clipLabel(id) {
  const c = libClip(id)
  const n = c ? c.name : `Animation ${id}`
  return PRESET_CLIPS.has(n) ? `${n} (library)` : n
}
const animBusy = (m) => !!(m && active(m) && m.task === 'anim')
// Which skeleton a rigged model has: four-legged animals ("quadruped") only see four-legged library clips.
const rigKind = (m) => (m && m.result && m.result.rig && m.result.rig.kind) || 'biped'
const QUAD_GAITS = 'Idle, Walk, Trot, Canter, Gallop and Jump'

async function loadLibrary() {
  if (S.lib || S.libLoading) return
  S.libLoading = true
  try {
    const data = await T.animLibrary()
    S.lib = { ...data, byId: new Map(data.clips.map((c) => [c.id, c])) }
  } catch (e) {
    S.lib = null
  } finally {
    S.libLoading = false
  }
}

// While the library is open, the 3D picture moves over to the part of the viewer it leaves free.
function libInset() {
  if (!viewer) return
  const lib = $('#lib')
  viewer.setInsetRight(S.libOpen && !lib.hidden ? lib.getBoundingClientRect().width + 20 : 0)
}

function openLibrary(on) {
  S.libOpen = on
  $('#lib').hidden = !on
  $('#lib-open').setAttribute('aria-pressed', String(on))
  libInset()
  if (on) {
    loadLibrary().then(() => renderLib(true))
    setTimeout(() => $('#lib-search').focus(), 0)
  }
}

function renderLib(force = false) {
  const m = selected()
  const canUse = !!(m && m.files.rigged)
  $('#lib-open').hidden = !canUse
  if (!canUse && S.libOpen) openLibrary(false)
  if (!S.libOpen) return
  const busy = active(m)
  const picked = pickedIds(m)
  // what is being fitted right now
  const work = $('#lib-work')
  work.hidden = !animBusy(m)
  if (animBusy(m)) {
    $('#lib-work-text').textContent = m.state === 'queued' ? 'Waiting to start…' : `${m.stage || 'Fitting'} · ${Math.round(m.progress * 100)}%`
    $('#lib-work-text').title = $('#lib-work-text').textContent
    $('#lib-work-bar').style.width = `${Math.round(m.progress * 100)}%`
  }
  const canEdit = canManage(m)
  const kind = rigKind(m)
  const sig = JSON.stringify([m && m.id, S.libQuery, S.libCat, picked, busy, canEdit, S.lib && S.lib.ready, kind])
  if (!force && sig === S.libSig) return
  S.libSig = sig
  if (!S.lib) {
    $('#lib-count').textContent = ''
    $('#lib-cats').replaceChildren()
    $('#lib-picked').hidden = true
    $('#lib-list').innerHTML = `<div class="lib-none">${S.libLoading ? 'Loading the library…' : 'The animation library isn’t on this PC yet.'}</div>`
    return
  }
  const fits = S.lib.clips.filter((c) => (c.rig || 'biped') === kind)
  $('#lib-count').textContent = `${fits.length} animations${kind === 'quadruped' ? ' for animals' : ''}`
  const el = (tag, cls, text) => Object.assign(document.createElement(tag), cls ? { className: cls } : {}, text != null ? { textContent: text } : {})
  // category chips (only those with clips for this model's skeleton)
  const myCats = S.lib.categories.filter((c) => (c.rig || 'biped') === kind)
  if (S.libCat !== 'all' && !myCats.some((c) => c.cat === S.libCat)) S.libCat = 'all'
  const cats = [{ cat: 'all', name: 'All', count: fits.length }, ...myCats]
  $('#lib-cats').replaceChildren(...cats.map((c) => {
    const b = el('button', `chip${S.libCat === c.cat ? ' on' : ''}`, c.name)
    b.setAttribute('role', 'tab')
    b.setAttribute('aria-selected', String(S.libCat === c.cat))
    b.title = `${c.name}: ${c.count}`
    b.addEventListener('click', () => { S.libCat = c.cat; renderLib() })
    return b
  }))
  // picked for this character
  const pk = $('#lib-picked')
  pk.hidden = !picked.length
  pk.replaceChildren(el('span', '', `In the downloads (${picked.length}):`), ...picked.map((id) => {
    const t = el('span', 'tag')
    const n = el('span', '', clipLabel(id))
    n.title = `Play ${clipLabel(id)}`
    n.style.cursor = 'pointer'
    n.addEventListener('click', () => playClip(clipLabel(id)))
    const x = el('button', 'x', '×')
    x.title = `Take ${clipLabel(id)} out of the downloads`
    x.setAttribute('aria-label', x.title)
    x.disabled = busy || !canEdit
    x.addEventListener('click', () => unpick(id))
    t.append(n, x)
    return t
  }))
  // the list, grouped by category
  const q = S.libQuery.trim().toLowerCase()
  const words = q.split(/\s+/).filter(Boolean)
  const shown = fits.filter((c) => (S.libCat === 'all' || c.cat === S.libCat) &&
    words.every((w) => `${c.name} ${c.group} ${c.catName}`.toLowerCase().includes(w)))
  const frag = document.createDocumentFragment()
  let last = null
  for (const c of shown) {
    if (c.cat !== last) {
      last = c.cat
      frag.append(el('div', 'lib-cat', c.catName))
    }
    const on = picked.includes(c.id)
    const b = el('button', `lib-item${on ? ' on' : ''}`)
    b.setAttribute('role', 'listitem')
    const n = el('span', 'n', c.name)
    const g = el('span', 'g', c.group)
    const d = el('span', 'd', on ? '✓ added' : c.dur ? `${c.dur < 10 ? c.dur.toFixed(1) : Math.round(c.dur)} s` : '')
    b.append(n, d, g)
    b.title = on ? `${c.name}: in the downloads; click to play it` : `${c.name} (${c.group}): fit it to this character and add it`
    b.disabled = !on && (busy || !canEdit)
    if (!on && !canEdit) b.title = serverActionHint()
    b.addEventListener('click', () => pick(c.id))
    frag.append(b)
  }
  if (!fits.length && kind === 'quadruped') {
    frag.append(el('div', 'lib-none', `Four-legged library animations aren’t on this PC yet. This animal already has its own: ${QUAD_GAITS}; pick them in the player.`))
  } else if (!shown.length) frag.append(el('div', 'lib-none', 'No animation matches that.'))
  $('#lib-list').replaceChildren(frag)
}

async function pick(id) {
  const m = selected()
  if (!m) return
  if (pickedIds(m).includes(id)) {
    playClip(clipLabel(id))
    return
  }
  try {
    S.wantPlay = clipLabel(id)
    if (S.viewKind !== 'rigged') { // the clip plays on the animated model
      S.viewKind = 'rigged'
      S.loadedKey = null
    }
    await T.anims(m, [id], [])
    msg(`Fitting ${libClip(id) ? libClip(id).name : 'the animation'} to this character; it plays here when it is ready.`)
    refresh()
  } catch (e) {
    msg(e.message, true)
  }
}

async function unpick(id) {
  const m = selected()
  if (!m) return
  try {
    await T.anims(m, [], [id])
    msg(`${clipLabel(id)} is taken out of the animated downloads.`)
    refresh()
  } catch (e) {
    msg(e.message, true)
  }
}

function playClip(name) {
  if (!viewer.clips.some((c) => c.name === name)) return
  $('#clip').value = name
  viewer.play(name)
  if (S.paused) {
    S.paused = false
    viewer.pause(false)
    $('#play').textContent = 'Pause'
  }
}

// Picked clips are loaded into the viewer (small files, the model stays as it is) and dropped when taken out.
async function syncClips(m) {
  if (!m || !viewer.root || S.syncing || S.loadedKey == null || !S.loadedKey.startsWith(`${m.id}:rigged:`)) return
  S.syncing = true
  try {
    if (!S.lib) await loadLibrary()
    const want = new Map(pickedIds(m).map((id) => [clipLabel(id), `clip${id}`]))
    let changed = false
    for (const name of Array.from(viewer.libraryClips)) {
      if (!want.has(name)) {
        viewer.removeClip(name)
        changed = true
      }
    }
    for (const [name, kind] of want) {
      const key = `${m.id}:${kind}:${m.files[kind].size}`
      if (viewer.libraryClips.has(name) && S.clipKeys.get(name) === key) continue
      const buf = await T.loadFile(m, kind)
      if (selected() !== m && (!selected() || selected().id !== m.id)) return
      await viewer.addClip(buf, name)
      S.clipKeys.set(name, key)
      changed = true
    }
    if (changed) {
      const clip = $('#clip')
      const keep = clip.value
      clip.replaceChildren(...viewer.clips.map((c) => new Option(c.name, c.name)))
      const show = viewer.clips.length > 0
      clip.hidden = !show
      $('#play').hidden = !show
      $('#bones').hidden = !show
      if (S.wantPlay && viewer.clips.some((c) => c.name === S.wantPlay)) {
        playClip(S.wantPlay)
        S.wantPlay = null
      } else if (viewer.clips.some((c) => c.name === keep)) {
        clip.value = keep
      } else if (viewer.clips.length) {
        playClip(viewer.clips[0].name)
      }
    }
  } catch (e) {
    msg(`Could not show the animation: ${e.message}`, true)
  } finally {
    S.syncing = false
  }
}

// The animated downloads include the picked library clips when there are any (files made for them).
function dlKind(m, kind) {
  if (m && m.files.riglib) {
    if (kind === 'rigged') return 'riglib'
    if (kind === 'rigfbx') return 'riglibfbx'
  }
  return kind
}

// ------------------------------------------------------------------ input
function setPending(p) {
  S.pending = p
  $('#go').disabled = !p || !S.online
  goWords()
  $('#selected').hidden = !p
  if (p) {
    $('#selected-img').src = p.url || ''
    $('#selected-name').textContent = p.kind === 'file' ? p.file.name || 'Pasted picture' : p.pic.name
    $('#selected-name').title = $('#selected-name').textContent
  }
  for (const el of $$('.pic')) {
    const chosen = p?.kind === 'pic' && el.dataset.path === p.pic.path
    el.classList.toggle('on', chosen)
    el.setAttribute('aria-pressed', String(chosen))
  }
  renderViews()
}

// ------------------------------------------------------------------ other angles of the same object
const itemId = (it) => (it.kind === 'file' ? `file:${it.file.name}:${it.file.size}` : `pic:${it.pic.path}`)
const itemName = (it) => (it.kind === 'file' ? it.file.name || 'Pasted picture' : it.pic.name)

function renderViews() {
  const box = $('#views')
  box.hidden = !S.pending
  if (!S.pending) {
    S.addingView = false
    return
  }
  const row = $('#views-row')
  row.replaceChildren()
  S.views.forEach((v, i) => {
    const cell = document.createElement('div')
    cell.className = 'view'
    cell.title = itemName(v)
    const img = document.createElement('img')
    img.alt = itemName(v)
    img.src = v.url || ''
    const tag = document.createElement('span')
    tag.className = 'tag'
    tag.textContent = itemName(v)
    const x = document.createElement('button')
    x.className = 'view-x'
    x.type = 'button'
    x.innerHTML = '&times;'
    x.title = 'Remove this picture'
    x.setAttribute('aria-label', `Remove ${itemName(v)}`)
    x.addEventListener('click', () => {
      S.views.splice(i, 1)
      renderViews()
    })
    cell.append(img, tag, x)
    row.appendChild(cell)
  })
  const total = 1 + S.views.length
  if (total < MAX_PICTURES) {
    const add = document.createElement('button')
    add.type = 'button'
    add.className = 'view-add' + (S.addingView ? ' armed' : '')
    add.innerHTML = S.addingView ? '<b>&#8593;</b><span>Pick it above</span>' : '<b>+</b><span>Add angle</span>'
    add.title = T.canUpload ? 'Add another picture of the same object' : 'Then pick another picture of the same object in the list above'
    add.addEventListener('click', () => {
      if (T.canUpload) {
        $('#view-file').click()
      } else {
        S.addingView = !S.addingView
        renderViews()
      }
    })
    row.appendChild(add)
  }
  $('#views-count').textContent = `${total} of ${MAX_PICTURES}`
  $('#views-hint').textContent = S.addingView
    ? 'Now pick another picture of the same object in the list above.'
    : 'Up to 4 pictures in all, of one object from different sides (front, side, three-quarter, top), each on a plain background.'
}

function addView(item) {
  if (!S.pending) {
    setPending(item)
    return
  }
  S.addingView = false
  const ids = [S.pending, ...S.views].map(itemId)
  if (ids.includes(itemId(item))) {
    msg('That picture is already chosen.')
  } else if (1 + S.views.length >= MAX_PICTURES) {
    msg(`Use at most ${MAX_PICTURES} pictures of one object.`, true)
  } else {
    S.views.push(item)
    msg('')
  }
  renderViews()
}

function takeViewFiles(list) {
  for (const file of Array.from(list || [])) {
    if (!/^image\/(png|jpeg|webp)$/.test(file.type)) {
      msg('Please use PNG, JPG or WebP pictures.', true)
      continue
    }
    addView({ kind: 'file', file, url: URL.createObjectURL(file) })
  }
}

function opts(name) {
  return {
    quality: S.quality,
    textureSize: Number($('#texture').value),
    seed: Math.max(0, Number($('#seed').value) || 0),
    name,
  }
}

async function takeFile(file) {
  if (!file || !/^image\/(png|jpeg|webp)$/.test(file.type)) {
    msg('Please use a PNG, JPG or WebP picture.', true)
    return
  }
  if (!T.canUpload) {
    // The Evani tab can't hand bytes to the server: offer to save it into the project, then it shows in the list.
    $('#drop-note').hidden = false
    $('#drop-note').innerHTML = ''
    const t = document.createElement('div')
    t.textContent = 'In Evani the picture has to be in this project first. Save it into the project’s inbox folder (make one if needed); it then shows below.'
    const b = document.createElement('button')
    b.className = 'btn'
    b.style.marginTop = '6px'
    b.textContent = 'Save into the project…'
    b.addEventListener('click', async () => {
      try {
        const r = await window.evani.files.save({ name: file.name || 'picture.png', data: file, mime: file.type })
        if (r && r.saved) {
          $('#drop-note').hidden = true
          await loadPictures(r.name)
        }
      } catch (e) {
        msg(e.message, true)
      }
    })
    $('#drop-note').append(t, b)
    return
  }
  setPending({ kind: 'file', file, url: URL.createObjectURL(file) })
  msg('')
}

// Several files at once (chosen or dropped together): the first is the main picture, the rest other angles.
async function takeFiles(list) {
  const files = Array.from(list || [])
  if (!files.length) return
  await takeFile(files[0])
  if (files.length > 1 && T.canUpload && S.pending) {
    S.views = []
    takeViewFiles(files.slice(1))
  }
}

async function loadPictures(autoPick) {
  const box = $('#pics')
  $('#pics-title').textContent = inEvani ? 'Pictures in this project' : 'From the inbox folder'
  let pics = []
  try {
    pics = await T.listPictures()
  } catch (e) {
    pics = []
  }
  if (!pics.length) {
    box.innerHTML = `<div class="none">${inEvani ? 'None yet: make one in the Text tab, or save pictures into an inbox folder.' : 'Pictures saved in the EVANI.Mesh inbox folder show here.'}</div>`
    return
  }
  box.replaceChildren()
  for (const pic of pics) {
    const b = document.createElement('button')
    b.className = 'pic'
    b.dataset.path = pic.path
    b.title = pic.name
    b.setAttribute('aria-label', pic.name)
    b.setAttribute('aria-pressed', 'false')
    b.innerHTML = '<span class="preview"><img alt="" loading="lazy"></span><span class="nm"></span>'
    b.querySelector('.nm').textContent = niceName(pic.name)
    box.appendChild(b)
    Promise.resolve(T.pictureUrl(pic)).then((url) => { b.querySelector('img').src = url; b._url = url }).catch(() => {})
    b.addEventListener('click', async () => {
      const url = b._url || (await T.pictureUrl(pic))
      if (S.addingView && S.pending) addView({ kind: 'pic', pic, url })
      else setPending({ kind: 'pic', pic, url })
    })
    if (autoPick && pic.name === autoPick) b.click()
  }
  if (S.pending && S.pending.kind === 'pic') setPending(S.pending)
}

async function go() {
  const p = S.pending
  if (!p || !S.online) return
  $('#go').disabled = true
  msg('Sending to the graphics card…')
  try {
    let created
    const views = S.views.slice()
    const name = itemName(p).replace(/\.[^.]+$/, '')
    if (p.kind === 'file' || views.some((v) => v.kind === 'file')) {
      // A file from this computer goes up as an upload; inbox pictures beside it go up the same way.
      const files = await Promise.all([p, ...views].map((v) => T.asFile(v)))
      created = await T.submitUpload(files[0], opts(name), files.slice(1))
    } else {
      created = await T.submitPicture(p.pic, opts(name), views.map((v) => v.pic))
    }
    const id = created.id || created.model
    msg('')
    await refresh()
    if (id) select(id)
  } catch (e) {
    msg(e.message, true)
  } finally {
    $('#go').disabled = !S.pending || !S.online
  }
}

// While the card is busy a new picture joins the queue: say so on the button, and name the chosen picture.
function goWords() {
  const busy = !!(S.online && S.server?.busy)
  $('#go').textContent = !S.online ? 'Start E.Mesh to make 3D' : busy ? 'Add to queue' : 'Make 3D model'
  $('#go').title = !S.online ? START_SERVER : busy ? 'A model is being made now; this one waits its turn' : ''
  const prompt = $('#prompt-go')
  if (!S.promptBusy) {
    prompt.disabled = !S.online
    prompt.textContent = S.online ? 'Make picture, then 3D' : 'Start E.Mesh to make 3D'
    prompt.title = S.online ? '' : START_SERVER
  }
  const strong = $('#drop').querySelector('strong')
  if (!strong.dataset.base) strong.dataset.base = strong.textContent
  const p = S.pending
  const name = p ? (p.kind === 'file' ? p.file.name : p.pic.name) : ''
  strong.textContent = name ? `Chosen: ${name}` : strong.dataset.base
  strong.title = strong.textContent
}

async function promptGo() {
  if (!S.online) return
  const text = $('#prompt').value.trim()
  if (!text) {
    msg('Describe what you want first.', true)
    return
  }
  if (!T.canPrompt) {
    msg('Text prompts use Evani’s image maker: open the E.Mesh tab inside Evani.App for this.', true)
    return
  }
  if (S.promptBusy) return
  S.promptBusy = true
  const btn = $('#prompt-go')
  btn.disabled = true
  btn.textContent = 'Evani is drawing the picture…'
  msg('')
  try {
    const pic = await T.generatePicture(text)
    const url = await T.pictureUrl(pic)
    $('#prompt-pic').hidden = false
    $('#prompt-img').src = url
    btn.textContent = 'Sending to the graphics card…'
    const created = await T.submitPicture(pic, opts(text))
    await refresh()
    if (created.model) select(created.model)
    loadPictures()
  } catch (e) {
    const code = e && (e.code || (e.data && e.data.reason))
    msg(code === -32007 ? 'Click the button again: Evani needs a fresh click to make a picture.' : `The picture could not be made: ${e.message}`, true)
  } finally {
    S.promptBusy = false
    goWords()
  }
}

// ------------------------------------------------------------------ polling
async function refresh() {
  const [h, service] = await Promise.all([T.health(), T.serviceStatus ? T.serviceStatus() : null])
  S.srv.service = service
  // E.Mesh's own install (or anything else) took over: not Evani.App's "getting ready" answer, nor a plain not-installed.
  if (service && !(service.state === 'not-installed' || (service.state === 'installing' && !service.install))) S.srv.installing = 0
  const view = serverState({ health: h, service, starting: S.srv.starting, stopping: S.srv.stopping, wasOnline: S.srv.wasOnline, installing: S.srv.installing, serviceError: T.serviceError })
  S.srv.view = view
  noteRefusalState(view)
  keepFetchProblem(view, service)
  if (view.state === 'running') {
    S.srv.starting = 0
    S.srv.wasOnline = true
  } else if (view.state === 'stopped' || view.state === 'error') {
    // Keep the Stop in mind until the server's own heartbeat is gone too (up to 9 s), or the old heartbeat
    // would show it running again for a moment.
    if (!h.ok) S.srv.stopping = 0
    if (view.state === 'error') S.srv.starting = 0
  }
  S.online = view.state === 'running'
  S.server = h.server || S.server
  renderServerCard()
  renderStatus() // the pill says the state at once, not after the model list (slow on a busy PC)
  if (h.ok || inEvani) {
    try {
      S.models = await T.listModels(h.ok)
    } catch (e) {
      /* keep the last list */
    }
  }
  if (!selected()) {
    S.selectedId = S.models[0]?.id || null
    if (!S.selectedId && S.loadedKey) {
      viewer.clear()
      $('#viewer').classList.add('no-model')
      S.loadedKey = null
    }
  }
  renderStatus()
  renderHistory()
  renderSelected()
  $('#go').disabled = !S.pending || !S.online
  goWords()
}

function wire() {
  // Stop is at once, no "are you sure": it ends any job that runs (the owner's choice, Dec 2026).
  $('#srv-stop').addEventListener('click', () => serverAction('stop'))
  $('#srv-go').addEventListener('click', (e) => serverAction(e.currentTarget.dataset.action || 'start'))
  $('#srv-said-x').addEventListener('click', () => {
    S.srv.refusal = null
    renderServerCard()
  })
  $$('.create > .seg .seg-btn').forEach((b) => b.addEventListener('click', () => {
    $$('.create > .seg .seg-btn').forEach((x) => x.classList.toggle('on', x === b))
    $('.src-picture').hidden = b.dataset.src !== 'picture'
    $('.src-text').hidden = b.dataset.src !== 'text'
    $('#go').hidden = b.dataset.src !== 'picture'
    $('#selected').hidden = b.dataset.src !== 'picture' || !S.pending
  }))
  $$('#quality .seg-btn').forEach((b) => b.addEventListener('click', () => {
    S.quality = b.dataset.q
    $$('#quality .seg-btn').forEach((x) => x.classList.toggle('on', x === b))
  }))
  $('#dice').addEventListener('click', () => { $('#seed').value = String(Math.floor(Math.random() * 1e6)) })
  $('#go').addEventListener('click', go)
  $('#prompt-go').addEventListener('click', promptGo)
  $('#pics-refresh').addEventListener('click', () => loadPictures())

  const drop = $('#drop')
  const file = $('#file')
  if (T.canUpload) {
    $('#pick').addEventListener('click', (e) => { e.stopPropagation(); file.click() })
    drop.addEventListener('click', () => file.click())
    drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') file.click() })
    file.addEventListener('change', () => takeFiles(file.files))
    $('#view-file').addEventListener('change', (e) => {
      takeViewFiles(e.target.files)
      e.target.value = ''
    })
  } else {
    drop.classList.add('off')
    drop.querySelector('strong').textContent = 'Pick a picture below'
    drop.querySelector('.drop-inner span').textContent = 'or make one from text in the Text tab'
    drop.querySelector('.hint').hidden = true // the list below says where its pictures come from
  }
  ;['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over') }))
  ;['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove('over')))
  drop.addEventListener('drop', (e) => { e.preventDefault(); takeFiles(e.dataTransfer.files) })
  window.addEventListener('dragover', (e) => e.preventDefault())
  window.addEventListener('drop', (e) => {
    e.preventDefault()
    const into = e.target && e.target.closest ? e.target : document.body
    if (into.closest('#drop')) return // the drop box handles its own
    if (into.closest('#views') && S.pending) takeViewFiles(e.dataTransfer.files)
    else if (e.dataTransfer.files[0]) takeFiles(e.dataTransfer.files)
  })
  window.addEventListener('paste', (e) => {
    const item = Array.from(e.clipboardData ? e.clipboardData.items : []).find((i) => i.type.startsWith('image/'))
    if (item) takeFile(item.getAsFile())
  })

  $$('#mode .seg-btn').forEach((b) => b.addEventListener('click', () => {
    $$('#mode .seg-btn').forEach((x) => x.classList.toggle('on', x === b))
    viewer.setMode(b.dataset.m)
  }))
  $('#spin').addEventListener('click', () => {
    const on = $('#spin').getAttribute('aria-pressed') !== 'true'
    $('#spin').setAttribute('aria-pressed', String(on))
    viewer.setAutoRotate(on)
  })
  $('#refit').addEventListener('click', () => viewer.frame())
  $('#busy-cancel').addEventListener('click', async () => {
    const m = selected()
    if (m) {
      try { await T.cancel(m) } catch (e) { msg(e.message, true) }
      refresh()
    }
  })
  $('#clip').addEventListener('change', () => { viewer.play($('#clip').value) })
  $('#play').addEventListener('click', () => {
    S.paused = !S.paused
    viewer.pause(S.paused)
    $('#play').textContent = S.paused ? 'Play' : 'Pause'
  })
  $('#bones').addEventListener('click', () => {
    const on = $('#bones').getAttribute('aria-pressed') !== 'true'
    $('#bones').setAttribute('aria-pressed', String(on))
    viewer.showSkeleton(on)
  })
  $$('#which .seg-btn').forEach((b) => b.addEventListener('click', () => {
    S.viewKind = b.dataset.w
    S.loadedKey = null
    renderSelected()
  }))
  $('#lib-open').addEventListener('click', () => openLibrary(!S.libOpen))
  new ResizeObserver(libInset).observe($('#lib'))
  $('#lib-close').addEventListener('click', () => openLibrary(false))
  $('#lib-search').addEventListener('input', () => { S.libQuery = $('#lib-search').value; renderLib() })
  $('#lib').addEventListener('keydown', (e) => { if (e.key === 'Escape') openLibrary(false) })
  $('#rig').addEventListener('click', async () => {
    const m = selected()
    if (!m) return
    try {
      msg('Rigging takes a minute or two: a skeleton is fitted and the preset animations are added.')
      S.viewKind = 'rigged'
      await T.rig(m, 'humanoid')
      refresh()
    } catch (e) {
      msg(e.message, true)
    }
  })
  for (const b of $$('[data-dl]')) {
    b.addEventListener('click', async () => {
      const m = selected()
      if (!m) return
      const kind = b.dataset.dl
      const k = dlKind(m, kind)
      if (m.files[k]) {
        try {
          await T.download(m, k, `${slug(m.name)}-${FILE_NAMES[kind]}`)
        } catch (e) {
          msg(e.message, true)
        }
        return
      }
      if (EXPORT_OF[kind]) {
        try {
          await T.exportFormat(m, EXPORT_OF[kind])
          msg(`Making the ${LABEL[kind]} file; the button turns into a download when it is ready.`)
          refresh()
        } catch (e) {
          msg(e.message, true)
        }
      }
    })
  }
}

// In Evani, E.Mesh is only offered on a PC that can run it: until the check passes, the tab shows the gate.
async function hardwareGate() {
  $('#app').hidden = true
  $('#gate').hidden = false
  $('#gate-foot').hidden = true
  $('#gate-needs-box').hidden = true
  $('#gate-title').textContent = 'Checking this PC…'
  $('#gate-text').textContent = 'E.Mesh makes 3D models on this PC’s own graphics card, so it first checks the card and memory.'
  const v = await checkTab(T.status, (name, args) => window.evani.callTool(name, args))
  window.__emesh = { state: S, gate: v } // for headless checks
  if (v.state === 'ok') {
    $('#gate').hidden = true
    $('#app').hidden = false
    // Another maker's card with enough memory: the tab opens, with one plain line on what needs NVIDIA for now.
    $('#hw-note').textContent = v.note || ''
    $('#hw-note').hidden = !v.note
    return true
  }
  const el = (tag, cls, text) => Object.assign(document.createElement(tag), cls ? { className: cls } : {}, text != null ? { textContent: text } : {})
  const MARK = { ok: '✓', missing: '✗', unchecked: '–' }
  const SAY = { ok: 'has it', missing: 'missing', unchecked: 'not checked here' }
  const keep = (s) => s.replace(/(\d) (GB)/g, '$1 $2') // "5 GB" never splits over two lines
  $('#gate-needs').replaceChildren(...v.rows.map((r) => {
    const tr = el('tr', r.mark)
    const mark = el('td', 'mark', MARK[r.mark])
    mark.title = SAY[r.mark]
    mark.setAttribute('aria-label', SAY[r.mark])
    const need = el('td', 'need', keep(r.label))
    if (r.sub) need.append(el('span', 'sub', keep(r.sub)))
    tr.append(mark, need, el('td', 'pc', keep(r.detail)))
    return tr
  }))
  $('#gate-needs-box').hidden = false
  $('#gate-foot').hidden = false
  if (v.state === 'cant') {
    const n = v.rows.filter((r) => r.mark === 'missing').length
    $('#gate-title').textContent = 'This PC can’t run E.Mesh'
    $('#gate-text').textContent = n
      ? `E.Mesh makes 3D models on this PC’s own graphics card. This PC is missing ${n === 1 ? 'one thing it needs' : `${n} things it needs`}, marked ✗ below.`
      : 'E.Mesh makes 3D models on this PC’s own graphics card, and its server found that this PC can’t run it.'
    $('#gate-hint').textContent = 'After a change to this PC, check again.'
  } else {
    $('#gate-title').textContent = 'E.Mesh needs to check this PC first'
    if (v.code === -32002 || v.code === -32001) {
      $('#gate-text').replaceChildren(
        'Allow this tab to “see how busy this computer is” in Evani.App (',
        el('span', 'nowrap', 'Settings › Tabs › E.Mesh'),
        '). E.Mesh reads the graphics card and memory from it and only opens on a PC that can run it.')
    } else {
      $('#gate-text').textContent = 'The hardware check did not answer, so E.Mesh stays closed for now.'
    }
    $('#gate-hint').textContent = ''
  }
  return false
}

async function openApp() {
  viewer = new Viewer($('#viewer'), {})
  codePanel = new CodePanel({ $, T, S, inEvani, selected, active, canManage, msg, refresh, niceName, slug })
  window.__emesh = { ...(window.__emesh || {}), viewer, state: S, transport: T, code: codePanel } // for headless checks
  await refresh()
  loadPictures()
  setInterval(refresh, 1500)
}

async function start() {
  wire()
  if (inEvani) {
    try {
      const env = await window.evani.env()
      document.documentElement.classList.toggle('light', env.theme === 'light')
      window.evani.on('theme', ({ theme }) => document.documentElement.classList.toggle('light', theme === 'light'))
    } catch (e) { /* default theme */ }
    $('#prompt-hint').textContent = 'Evani’s image maker (your ChatGPT plan) draws the picture, then this PC turns it into 3D.'
  } else {
    $('#prompt-hint').textContent = 'Text prompts use Evani’s image maker: open the E.Mesh tab inside Evani.App to use them. Here, use a picture.'
  }
  try {
    await T.init()
  } catch (e) { /* shown by the status pill */ }
  // The local page is served by the E.Mesh server, which only starts on a PC that passed the same check.
  if (inEvani && !(await hardwareGate())) {
    $('#gate-again').onclick = async () => {
      try { await T.init() } catch (e) { /* the gate says what it can */ }
      if (await hardwareGate()) openApp()
    }
    return
  }
  await openApp()
}

start()
