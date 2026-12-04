// E.Mesh page logic, shared by the web page (HTTP to the local server) and the Evani tab (project-file mailbox).
import { Viewer } from './viewer.js'
import { HttpTransport } from './transport-http.js'
import { EvaniTransport } from './transport-evani.js'
import { checkTab } from './hardware.js'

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
}

const MAX_PICTURES = 4 // pictures of one object per model, the chosen one included
const FILE_NAMES = { glb: 'model.glb', obj: 'model-obj.zip', fbx: 'model.fbx', rigged: 'animated.glb', rigfbx: 'animated.fbx' }
const EXPORT_OF = { obj: 'obj', fbx: 'fbx', rigfbx: 'rigfbx' }
const LABEL = { glb: 'GLB', obj: 'OBJ', fbx: 'FBX', rigged: 'Animated GLB', rigfbx: 'Animated FBX' }

let viewer = null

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
// A readable name from a file name: 'SES-how-to-keep-apples' -> 'How to keep apples',
// 'Screenshot 2026-12-04 135214' -> 'Screenshot, 4 Dec 2026'. The full name stays on hover.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
function niceName(raw) {
  let n = String(raw || 'Model').replace(/\.(png|jpe?g|webp)$/i, '')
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
  return 'Making the 3D model'
}

// ------------------------------------------------------------------ status and history
function renderStatus() {
  const box = $('#status')
  const text = $('#status-text')
  box.classList.remove('ok', 'working', 'off')
  if (!S.online) {
    box.classList.add('off')
    text.textContent = inEvani
      ? 'E.Mesh server is not running: start it with "emesh" in the EVANI.Mesh folder'
      : 'E.Mesh server is not answering'
  } else {
    const s = S.server || {}
    const card = s.gpu ? s.gpu.replace(/^NVIDIA\s+/i, '').replace(/GeForce\s+/i, '') : 'no graphics card'
    // 'working', not 'busy': .busy is the progress overlay over the viewer.
    box.classList.add(s.busy ? 'working' : 'ok')
    text.textContent = `${s.busy ? 'Working' : 'Ready'} · ${s.model || s.engine} · ${card}${s.blender ? '' : ' · rigging needs setup'}`
  }
  text.title = text.textContent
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
    if (m.state === 'queued') line = m.queue_position > 1 ? `Waiting (${m.queue_position} in line)` : 'Waiting for the graphics card'
    else if (m.state === 'running') line = `${m.stage || taskWords(m)}: ${Math.round(m.progress * 100)}%` // the overlay's words
    else if (rigRefused(m)) line = `Ready · ${ago(m.finished || m.created)}`
    else if (m.state === 'failed') line = m.has_model ? `${m.task === 'rig' ? 'Rigging' : 'Export'} failed` : 'Failed'
    else if (m.state === 'cancelled') line = m.has_model ? 'Ready' : 'Cancelled'
    else line = `${m.files.rigged ? 'Animated' : 'Ready'}${(m.settings && m.settings.views) > 1 ? ` · ${m.settings.views} pictures` : ''} · ${ago(m.finished || m.created)}`
    s.textContent = line
    s.title = rigRefused(m) ? 'Not a character, so it can’t be rigged' : m.error || line
    s.classList.toggle('bad', m.state === 'failed' && !rigRefused(m))
    const bar = li.querySelector('.mini')
    bar.hidden = !active(m)
    bar.querySelector('i').style.width = `${Math.round((m.progress || 0) * 100)}%`
    li.querySelector('.x').hidden = active(m)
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
  if (m.has_model) {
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
        renderAnim(stats)
        renderStats(m, stats)
      } catch (e) {
        msg(`Could not show the model: ${e.message}`, true)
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
  for (const b of $$('[data-dl]')) {
    const kind = b.dataset.dl
    const have = !!(m && m.files[kind])
    const making = busy && m.task === 'export' && (m.settings._task_opts || {}).format === EXPORT_OF[kind]
    if (kind === 'glb') {
      b.disabled = !ready
      b.textContent = LABEL[kind]
    } else if (kind === 'rigged') {
      b.disabled = !have
      b.textContent = LABEL[kind]
    } else {
      const needsRig = kind === 'rigfbx' && !(m && m.files.rigged)
      b.disabled = !ready || needsRig || (busy && !have)
      b.textContent = have ? LABEL[kind] : making ? 'Making…' : `Make ${LABEL[kind]}`
    }
    b.title = have ? `Download ${LABEL[kind]} (${fmtBytes(m.files[kind].size)})` : b.textContent
  }
  const rig = $('#rig')
  // Not a standing character (the server's check after making it, or a rigging that said so): grey out, calm note.
  const ch = (m && m.result && m.result.character) || {}
  const notChar = notCharacter(m)
  rig.disabled = !ready || busy || !S.server || !S.server.blender || notChar
  rig.textContent = busy && m.task === 'rig' ? `Rigging… ${Math.round(m.progress * 100)}%` : m && m.files.rigged ? 'Rig again' : 'Rig and animate'
  rig.title = notChar ? ch.reason || 'This doesn’t look like a standing character, so it can’t be rigged.'
    : S.server && !S.server.blender ? 'Rigging needs Blender: run "emesh setup"' : 'Adds a skeleton and preset animations (for characters)'
  const note = $('#rig-note')
  note.hidden = !notChar || busy
  note.title = notChar ? rig.title : ''
  if (m && m.state === 'failed' && m.has_model && m.error && !rigRefused(m)) msg(`${m.task === 'rig' ? 'Rigging' : 'Export'} failed: ${m.error}`, true)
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
  $$('.pic').forEach((el) => el.classList.toggle('on', !!(p && p.kind === 'pic' && el.dataset.path === p.pic.path)))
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
    b.title = `${pic.folder}/${pic.name}`
    b.innerHTML = '<img alt="" loading="lazy"><span class="nm"></span>'
    b.querySelector('.nm').textContent = pic.name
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
  if (!p) return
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
  const busy = !!(S.server && S.server.busy)
  $('#go').textContent = busy ? 'Add to queue' : 'Make 3D model'
  $('#go').title = busy ? 'A model is being made now; this one waits its turn' : ''
  const strong = $('#drop').querySelector('strong')
  if (!strong.dataset.base) strong.dataset.base = strong.textContent
  const p = S.pending
  const name = p ? (p.kind === 'file' ? p.file.name : p.pic.name) : ''
  strong.textContent = name ? `Chosen: ${name}` : strong.dataset.base
  strong.title = strong.textContent
}

async function promptGo() {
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
    btn.disabled = false
    btn.textContent = 'Make picture, then 3D'
  }
}

// ------------------------------------------------------------------ polling
async function refresh() {
  const h = await T.health()
  S.online = h.ok
  S.server = h.server || S.server
  if (h.ok) {
    try {
      S.models = await T.listModels()
    } catch (e) {
      /* keep the last list */
    }
  }
  if (!S.selectedId && S.models.length) S.selectedId = S.models[0].id
  renderStatus()
  renderHistory()
  renderSelected()
  $('#go').disabled = !S.pending || !S.online
  goWords()
}

function wire() {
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
      if (m.files[kind]) {
        try {
          await T.download(m, kind, `${slug(m.name)}-${FILE_NAMES[kind]}`)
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
  window.__emesh = { ...(window.__emesh || {}), viewer, state: S, transport: T } // for headless checks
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
