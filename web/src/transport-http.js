// Talks to the E.Mesh server directly (the page opened at http://127.0.0.1:8931/app/).

async function json(res) {
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(body.error || body.detail || `HTTP ${res.status}`)
  return body
}

export class HttpTransport {
  constructor(base = '') {
    this.kind = 'http'
    this.base = base
    this.canUpload = true
    this.canPrompt = false
  }

  async init() {
    return this.health()
  }

  async health() {
    try {
      const info = await json(await fetch(this.base + '/api/health', { cache: 'no-store' }))
      return { ok: true, server: info }
    } catch (e) {
      return { ok: false, reason: 'The E.Mesh server is not answering.' }
    }
  }

  // The local page can stop the server it is served by (it can't start it again: use the Evani tab or emesh.cmd).
  get service() { return null }
  async serviceStatus() { return null }
  can() { return false }
  get serviceError() { return '' }
  async stopServer() {
    const r = await fetch(this.base + '/api/shutdown', { method: 'POST', headers: { 'X-EMesh': 'stop' } })
    return json(r)
  }

  async listModels() {
    const items = await json(await fetch(this.base + '/api/models', { cache: 'no-store' }))
    return items.map((m) => ({ ...m, files: Object.fromEntries(Object.entries(m.urls || {}).map(([k, url]) => [k, { url, size: (m.sizes || {})[k] || 0, name: url.split('/').pop() }])) }))
  }

  // views: more pictures of the same object from other angles (File objects), up to 3.
  async submitUpload(file, opts, views = []) {
    const fd = new FormData()
    fd.append('file', file, file.name || 'picture.png')
    for (const v of views) fd.append('views', v, v.name || 'picture.png')
    fd.append('name', opts.name || '')
    fd.append('quality', opts.quality)
    fd.append('seed', String(opts.seed))
    fd.append('texture_size', String(opts.textureSize))
    return json(await fetch(this.base + '/api/models', { method: 'POST', body: fd }))
  }

  async listPictures() {
    const items = await json(await fetch(this.base + '/api/inbox', { cache: 'no-store' }))
    return items.map((p) => ({ name: p.name, path: p.name, folder: 'inbox', url: this.base + p.url }))
  }

  async pictureUrl(pic) {
    return pic.url
  }

  async submitPicture(pic, opts, views = []) {
    return json(await fetch(this.base + '/api/inbox/generate', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name: pic.name, views: views.map((v) => v.name), quality: opts.quality, seed: opts.seed, texture_size: opts.textureSize }),
    }))
  }

  // A chosen picture as a File: a file from this computer as it is, an inbox picture fetched from the server.
  async asFile(item) {
    if (item.kind === 'file') return item.file
    const res = await fetch(item.pic.url, { cache: 'no-store' })
    if (!res.ok) throw new Error(`Could not read ${item.pic.name}`)
    const blob = await res.blob()
    return new File([blob], item.pic.name, { type: blob.type || 'image/png' })
  }

  async post(path, body) {
    return json(await fetch(this.base + path, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body || {}) }))
  }

  async animLibrary() { return json(await fetch(this.base + '/api/animlib', { cache: 'no-store' })) }
  anims(model, add = [], remove = []) { return this.post(`/api/models/${model.id}/anims`, { add, remove }) }
  rig(model, preset) { return this.post(`/api/models/${model.id}/rig`, { preset }) }
  exportFormat(model, format) { return this.post(`/api/models/${model.id}/export`, { format }) }
  cancel(model) { return this.post(`/api/models/${model.id}/cancel`) }
  // Convert to code: fit this tier's program, or (when it is there and refit is off) just open it on another seed.
  code(model, tier, seed, refit = false) { return this.post(`/api/models/${model.id}/code`, { tier, seed, refit }) }
  async remove(model) { return json(await fetch(this.base + `/api/models/${model.id}`, { method: 'DELETE' })) }

  async loadFile(model, kind) {
    const f = model.files[kind]
    if (!f) throw new Error('No such file')
    const res = await fetch(this.base + f.url, { cache: 'no-store' })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    return res.arrayBuffer()
  }

  async loadText(model, kind) {
    return new TextDecoder().decode(await this.loadFile(model, kind))
  }

  async saveText(name, text, mime = 'text/html') {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([text], { type: mime }))
    a.download = name
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(a.href), 30000)
  }

  async thumbUrl(model) {
    const f = model.files.prepared || model.files.input
    return f ? this.base + f.url : ''
  }

  async download(model, kind, niceName) {
    const f = model.files[kind]
    const a = document.createElement('a')
    a.href = this.base + f.url + '?download=1'
    a.download = niceName
    document.body.appendChild(a)
    a.click()
    a.remove()
  }
}
