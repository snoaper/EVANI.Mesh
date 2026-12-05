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
    this.cache = new Map()
  }

  async init() {
    await window.evani.ready
    this.env = await window.evani.env()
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
    const age = Date.now() / 1000 - (s.server.alive_at || 0)
    if (age > 15) return { ok: false, reason: 'stopped', server: s.server }
    return { ok: true, server: s.server }
  }

  async listModels() {
    const s = this.status || (await this.readStatus())
    return (s && s.models) || []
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
    throw new Error('The E.Mesh server did not answer. Is it running? Start it with "emesh" in the EVANI.Mesh folder.')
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

  rig(model, preset) { return this.modelCommand('rig', model, { a: preset }) }
  exportFormat(model, format) { return this.modelCommand('exp', model, { f: format }) }
  cancel(model) { return this.modelCommand('cancel', model, {}) }
  remove(model) { return this.modelCommand('del', model, {}) }
}
