// Talks to the E.Mesh server from inside Evani.App's sandboxed tab, through project files:
// requests are copies of project files into .evani/tabs/emesh/requests/ (the name carries the request),
// answers and progress come back in .evani/tabs/emesh/status.json (see backend/emesh/tab_bridge.py).

const TAB = '.evani/tabs/emesh'
const IMAGE_RE = /\.(png|jpe?g|webp)$/i
const PICTURE_FOLDERS = ['generated-images', 'inbox', 'emesh-inbox', '']
const SAVE_LIMIT = 24 * 1024 * 1024

function b64name(text) {
  const bytes = new TextEncoder().encode(text)
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function b64ToBytes(b64) {
  const bin = atob(b64)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

function extOf(path) {
  const m = /\.[A-Za-z0-9]{1,5}$/.exec(path)
  return m ? m[0].toLowerCase() : '.bin'
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// A model name travels in the request's file name (base64, at most 120 characters there, so 86 bytes of
// text). A longer name is cut at a word boundary and ends with "…", never in the middle of a word.
export function shortName(text, maxBytes = 86) {
  const t = String(text || '').replace(/\.(png|jpe?g|webp)$/i, '').trim()
  const enc = new TextEncoder()
  if (enc.encode(t).length <= maxBytes) return t
  let cut = ''
  for (const ch of t) {
    if (enc.encode(cut + ch).length > maxBytes - 3) break
    cut += ch
  }
  const at = Math.max(cut.lastIndexOf(' '), cut.lastIndexOf('-'), cut.lastIndexOf('_'))
  if (at > cut.length * 0.6) cut = cut.slice(0, at)
  return cut.replace(/[\s_-]+$/, '') + '…'
}

export class EvaniTransport {
  constructor() {
    this.kind = 'evani'
    this.canUpload = false
    this.canPrompt = true
    this.status = null
    this.saved = null
    this.records = []
    this.removed = new Set()
    this.recordsAt = 0
    this.cache = new Map()
  }

  async init() {
    await window.evani.ready
    this.env = await window.evani.env()
    try {
      const file = await window.evani.files.read(`${TAB}/saved-models.json`, 'text')
      this.saved = JSON.parse(file.text)
    } catch (e) {
      // The last status snapshot can still hold models in a project without an import catalog.
    }
    const first = await this.readStatus()
    if (!first) await this.hello()
    return this.health()
  }

  async readStatus() {
    try {
      const r = await window.evani.files.read(`${TAB}/status.json`, 'text')
      const s = JSON.parse(r.text)
      this.status = s
      return s
    } catch (e) {
      return null
    }
  }

  // The server only watches projects whose tab folder exists: a first copy makes it.
  async hello() {
    try {
      const top = await window.evani.files.list('')
      const file = (top.entries || []).filter((e) => e.type === 'file' && e.size > 0 && e.size < 1024 * 1024).sort((a, b) => a.size - b.size)[0]
      if (file) await this.request('hello', {}, file.name)
    } catch (e) {
      /* nothing to copy: the first picture request makes the folder */
    }
  }

  async health() {
    const s = await this.readStatus()
    if (!s) return { ok: false, reason: 'not-started' }
    if (s.server.state === 'stopped') return { ok: false, reason: 'stopped', server: s.server }
    // The server writes its heartbeat every 3 s: two missed beats and a bit mean it is gone.
    const age = Date.now() / 1000 - (s.server.alive_at || 0)
    if (age > 9) return { ok: false, reason: 'stopped', server: s.server }
    return { ok: true, server: s.server }
  }

  // Evani.App's launcher for E.Mesh (evani.service.status/start/stop/install), when this Evani.App has it. It only ever
  // runs E.Mesh's own launcher with one of those four words (backend/emesh/launcher.py); the tab passes nothing else.
  // Each call resolves with Evani.App's cleaned answer ({ok, state, message, install, ...}) or rejects with an Error that
  // carries `code` (-32007 needs a click, -32009 busy, -32014 this PC can't run it, -32015 E.Mesh's folder isn't usable,
  // -32016 no answer). Start, Stop and Install need a real click in the visible tab; status needs none.
  get service() {
    const svc = window.evani && window.evani.service
    return svc && typeof svc.start === 'function' && typeof svc.status === 'function' ? svc : null
  }

  // Whether one verb can be called here (an older Evani.App has none; a newer one might lack one).
  can(verb) {
    const svc = window.evani && window.evani.service
    return !!svc && typeof svc[verb] === 'function'
  }

  get serviceError() {
    return this.svcError || ''
  }

  // One status call at a time, never holding the page up: on a busy PC one can take seconds and the page looks
  // every 1.5 s, so after the first answer the last one stands in while the next is fetched.
  async serviceStatus() {
    if (!this.service) return null
    if (!this.svcPending) {
      const seq = (this.svcSeq = this.svcSeq || 0)
      this.svcPending = (async () => {
        try {
          const r = await this.service.status()
          if (seq === this.svcSeq) this.keepService(r) // an answer from before a Start or Stop is old news
          this.svcError = ''
        } catch (e) {
          this.svcLast = null
          this.svcError = String((e && e.message) || '').slice(0, 300) // Evani.App's own words: its folder isn't set, ...
        } finally {
          this.svcPending = null
        }
        return this.svcLast
      })()
    }
    return this.svcLast === undefined ? this.svcPending : this.svcLast
  }

  keepService(r) {
    if (r && typeof r === 'object' && typeof r.state === 'string') this.svcLast = r
    return r
  }

  // Start, Stop or Install: its own answer is the newest; a status answer asked for before it ends is dropped.
  async serviceAct(verb) {
    this.svcSeq = (this.svcSeq || 0) + 1
    const r = await this.service[verb]()
    this.svcSeq++
    return this.keepService(r)
  }

  async startServer() {
    if (!this.can('start')) throw new Error('This Evani.App can’t start E.Mesh from the tab yet.')
    return this.serviceAct('start')
  }

  async installServer() {
    if (!this.can('install')) throw new Error('This Evani.App can’t install E.Mesh from the tab yet.')
    return this.serviceAct('install')
  }

  // Stop at once: Evani.App's launcher ends the whole process tree from outside; without it, the server is
  // asked through the tab's mailbox and ends its own tree (the worker on the graphics card included).
  // The mailbox only has a reader while the server's heartbeat is live (online): an install, or a server still starting,
  // has none, so there a refusal from Evani.App stands in its own words (the install or the start carries on).
  // When the mailbox can't be used either, Evani.App's refusal is the one shown: it says why and what to do (try again).
  async stopServer({ install = false, online = true } = {}) {
    let refused = null
    if (this.can('stop')) {
      try {
        return await this.serviceAct('stop')
      } catch (e) {
        if (install || !online) throw e
        refused = e // fall back to the mailbox
      }
    }
    try {
      const top = await window.evani.files.list('')
      const file = (top.entries || []).filter((e) => e.type === 'file' && e.size > 0 && e.size < 1024 * 1024).sort((a, b) => a.size - b.size)[0]
      if (!file) throw new Error('E.Mesh could not be asked to stop from this project.')
      await this.request('stop', {}, file.name)
    } catch (e) {
      throw refused || e
    }
    return { ok: true }
  }

  async listModels(online) {
    if (Date.now() - this.recordsAt > 10000) {
      this.recordsAt = Date.now()
      await this.readViewerRecords()
    }
    const live = this.status?.models || []
    const entries = new Map()
    if (this.saved && !(this.status?.catalog_at >= this.saved.at)) {
      for (const model of this.saved.models) entries.set(model.id, model)
    }
    for (const model of live) entries.set(model.id, model)
    for (const model of this.records) {
      const current = entries.get(model.id)
      const active = online && ['queued', 'running'].includes(current?.state)
      if (!current || (!active && model.finished >= (current.finished || 0))) entries.set(model.id, model)
    }
    const models = Array.from(entries.values()).filter((m) => !this.removed.has(m.id))
      .sort((a, b) => b.created - a.created)
    if (online) return models
    return models.flatMap((m) => {
      if (!m.has_model) return []
      return m.state === 'queued' || m.state === 'running' ? [{ ...m, state: 'done' }] : [m]
    })
  }

  async readViewerRecords() {
    const folder = `${TAB}/models`
    try {
      const { entries } = await window.evani.files.list(folder)
      const ids = entries.filter((entry) => entry.type === 'folder' && /^\d{8}-\d{6}-[a-f0-9]{6}$/.test(entry.name))
      const records = []
      for (let start = 0; start < ids.length; start += 12) {
        const batch = await Promise.all(ids.slice(start, start + 12).map(async ({ name }) => {
          try {
            const file = await window.evani.files.read(`${folder}/${name}/viewer.json`, 'text')
            const model = JSON.parse(file.text)
            return model.id === name && model.has_model ? model : null
          } catch {
            return null
          }
        }))
        records.push(...batch.filter(Boolean))
      }
      this.records = records
      this.removed = new Set(entries.filter((entry) => entry.name.startsWith('.removed-'))
        .map((entry) => entry.name.slice('.removed-'.length)))
    } catch {
      // Older projects may have only a status snapshot or a saved-model catalog.
    }
  }

  canManage(model) {
    return this.status?.models?.some((m) => m.id === model.id)
  }

  newId() {
    return 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6)
  }

  async request(cmd, params, sourcePath, id = this.newId()) {
    const parts = [id, cmd, ...Object.entries(params).map(([k, v]) => `${k}=${v}`)]
    const name = parts.join('~') + extOf(sourcePath)
    await window.evani.files.copy(sourcePath, `${TAB}/requests/${name}`)
    return id
  }

  async answer(id, timeoutMs = 20000) {
    const until = Date.now() + timeoutMs
    while (Date.now() < until) {
      const s = await this.readStatus()
      const a = s && s.requests && s.requests[id]
      if (a) {
        if (!a.ok) throw new Error(a.error || 'The E.Mesh server refused that.')
        return a
      }
      await sleep(700)
    }
    throw new Error('E.Mesh did not answer. Is it running? Press Start E.Mesh.')
  }

  // views: more pictures of the same object from other angles (project pictures), up to 3. Each is copied
  // first as <id>~view~i=<2..4>; the gen request then says how many to wait for (v).
  async submitPicture(pic, opts, views = []) {
    const id = this.newId()
    for (let i = 0; i < views.length; i++) {
      await window.evani.files.copy(views[i].path, `${TAB}/requests/${id}~view~i=${i + 2}${extOf(views[i].path)}`)
    }
    await this.request('gen', {
      q: opts.quality, s: String(opts.seed), t: String(opts.textureSize),
      ...(views.length ? { v: String(views.length) } : {}),
      n: b64name(shortName(opts.name || pic.name || 'Picture')),
    }, pic.path, id)
    return this.answer(id, views.length ? 80000 : 20000)
  }

  // Text route: Evani's image maker (the owner's signed-in ChatGPT plan) makes the picture,
  // then it goes to the local 3D model like any other picture.
  async generatePicture(prompt) {
    const full = `${prompt}. One single object or character, whole and centred, facing the viewer in a three-quarter front view, plain empty background, soft even studio light, no text, no frame.`
    const r = await window.evani.images.generate({ prompt: full, transparent: true })
    const path = r.path.replace(/\\/g, '/')
    return { name: shortName(prompt), path, folder: path.split('/').slice(0, -1).join('/') }
  }

  async listPictures() {
    const out = []
    for (const folder of PICTURE_FOLDERS) {
      try {
        const r = await window.evani.files.list(folder)
        for (const e of r.entries || []) {
          if (e.type === 'file' && IMAGE_RE.test(e.name)) out.push({ name: e.name, path: folder ? `${folder}/${e.name}` : e.name, folder: folder || 'project', size: e.size })
        }
      } catch (e) {
        /* folder not in this project */
      }
    }
    return out.slice(0, 80)
  }

  async dataUrl(path) {
    if (this.cache.has(path)) return this.cache.get(path)
    const r = await window.evani.files.read(path, 'dataUrl')
    if (this.cache.size > 80) this.cache.delete(this.cache.keys().next().value)
    this.cache.set(path, r.dataUrl)
    return r.dataUrl
  }

  pictureUrl(pic) {
    return this.dataUrl(pic.path)
  }

  async thumbUrl(model) {
    const f = model.files.prepared || model.files.input
    return f ? this.dataUrl(f.path) : ''
  }

  async loadFile(model, kind) {
    const f = model.files[kind]
    if (!f) throw new Error('No such file')
    return this.readBig(f.path, f)
  }

  // A file of any size, in parts of at most 8 MB (Evani.App's limit for one read): evani.files.read(path, {offset,
  // version}). The first answer's version goes with every later call; when the file changes between two parts (a model
  // still being painted is rewritten) the call is refused with reason "changed" and the read starts over, three times.
  // An older Evani.App ignores the object and answers the whole file with no `length`; when it refuses a file over
  // 8 MB, a finished model still has its .partNNN copies (backend/emesh/tab_bridge.py), read by readParts.
  async readBig(path, f) {
    for (let attempt = 0; attempt < 3; attempt++) {
      const chunks = []
      let at = 0
      let version
      try {
        for (;;) {
          const r = await window.evani.files.read(path, { offset: at, version })
          if (r.length === undefined) {
            // Older Evani.App: the whole file in one answer.
            return (r.base64 !== undefined ? b64ToBytes(r.base64) : b64ToBytes((await window.evani.files.read(path, 'base64')).base64)).buffer
          }
          if (!(r.length > 0) && !r.done) throw new Error('Evani.App read nothing from the model file.')
          version = r.version
          chunks.push(b64ToBytes(r.base64))
          at += r.length
          if (r.done) break
        }
      } catch (e) {
        if (e?.data?.reason === 'changed') continue
        if (f?.parts?.length > 1) return this.readParts(f) // older Evani.App and a finished model: the .part files
        throw e
      }
      const out = new Uint8Array(at)
      let p = 0
      for (const c of chunks) {
        out.set(c, p)
        p += c.length
      }
      return out.buffer
    }
    const e = new Error('The model is still being saved; it will show when it is finished.')
    e.saving = true
    throw e
  }

  // The .partNNN copies of a file (each under 8 MB), read one by one and joined.
  async readParts(f) {
    const chunks = []
    for (const part of f.parts || [f.path]) {
      const r = await window.evani.files.read(part, 'base64')
      chunks.push(b64ToBytes(r.base64))
    }
    const total = chunks.reduce((n, c) => n + c.length, 0)
    const out = new Uint8Array(total)
    let at = 0
    for (const c of chunks) {
      out.set(c, at)
      at += c.length
    }
    return out.buffer
  }

  async download(model, kind, niceName) {
    const f = model.files[kind]
    if (f.size > SAVE_LIMIT) throw new Error(`This file is too big to save from the tab; it is in this project at ${f.path}`)
    const buf = await this.loadFile(model, kind)
    const mime = niceName.endsWith('.glb') ? 'model/gltf-binary' : 'application/octet-stream'
    return window.evani.files.save({ name: niceName, data: new Blob([buf], { type: mime }), mime })
  }

  async modelCommand(cmd, model, params) {
    const src = (model.files.input || model.files.prepared || {}).path
    if (!src) throw new Error('This model has no picture left to send the request with.')
    const id = await this.request(cmd, { j: model.id, ...params }, src)
    return this.answer(id)
  }

  // The animation library's list (the server writes it beside status.json when it changes).
  async animLibrary() {
    const r = await window.evani.files.read(`${TAB}/animlib.json`, 'text')
    return JSON.parse(r.text)
  }

  // Fit library clips to the model and add them to its animated downloads (add), or take them out (remove).
  anims(model, add = [], remove = []) {
    return this.modelCommand('anim', model, { ...(add.length ? { a: add.join('.') } : {}), ...(remove.length ? { r: remove.join('.') } : {}) })
  }

  // Convert to code: fit this tier's program, or (when it is there and refit is off) just open it on another seed.
  code(model, tier, seed, refit = false) {
    return this.modelCommand('code', model, { t: tier, s: String(seed >>> 0), ...(refit ? { r: '1' } : {}) })
  }

  async loadText(model, kind) {
    return new TextDecoder().decode(await this.loadFile(model, kind))
  }

  async readText(path) {
    return (await window.evani.files.read(path, 'text')).text
  }

  saveText(name, text, mime = 'text/html') {
    return window.evani.files.save({ name, data: new Blob([text], { type: mime }), mime })
  }

  rig(model, preset) { return this.modelCommand('rig', model, { a: preset }) }
  exportFormat(model, format) { return this.modelCommand('exp', model, { f: format }) }
  cancel(model) { return this.modelCommand('cancel', model, {}) }
  remove(model) { return this.modelCommand('del', model, {}) }
}
