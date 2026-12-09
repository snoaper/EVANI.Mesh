// Stand-in for Evani.App's window.evani bridge (only the calls the E.Mesh tab uses), backed by serve.py.
;(function () {
  async function j(res) {
    const body = await res.json()
    if (!res.ok || body.missing) {
      const e = new Error(body.error || 'failed')
      e.code = -32602
      if (body.changed) e.data = { reason: 'changed' }
      throw e
    }
    return body
  }
  const handlers = {}
  window.__fakeEvani = { saved: [], generated: [], tools: [] }
  // AI helpers (Convert to code hands work to them): nothing is started, every call is only recorded.
  // A test ends a helper's turn with window.__fakeEvani.finish(agentId, text).
  const store = {}
  const agents = []
  Object.assign(window.__fakeEvani, { runs: [], agents, sent: [], opened: [], savedText: [],
    finish(agentId, text) {
      const a = agents.find((x) => x.agentId === agentId)
      if (a) { a.state = 'done'; a.result = { text } }
      for (const fn of handlers.agent || []) fn({ agentId, type: 'result', result: { turn: 1, how: 'end', text, untrusted: true } })
    } })
  // Fake PCs for the hardware gate, picked with ?hw=<name> on the page address (default: this PC's own reading).
  const GPU = (name, used, total) => `GPU: 1% busy (${name}); video memory ${used} GB of ${total} GB used. Headroom to the budget: 79 points.`
  const RAM = (total) => `RAM: 12.0 GB used of ${total} GB (40%). Free: 20.0 GB. Headroom to the budget: 10.0 GB.`
  const PCS = {
    ok: [RAM('63.8'), 'CPU: 20% busy over about 1 second, 16 cores.', GPU('NVIDIA GeForce RTX 4060 Ti', '2.4', '8.0')],
    'low-vram': [RAM('31.9'), 'CPU: 20% busy over about 1 second, 8 cores.', GPU('NVIDIA GeForce RTX 3050', '0.6', '6.0')],
    'no-nvidia': [RAM('31.9'), 'CPU: 20% busy over about 1 second, 8 cores.', GPU('AMD Radeon RX 7600', '0.8', '8.0')],
    'low-ram': [RAM('15.9'), 'CPU: 20% busy over about 1 second, 8 cores.', GPU('NVIDIA GeForce RTX 4060', '0.5', '8.0')],
    laptop: [RAM('15.7'), 'CPU: 20% busy over about 1 second, 8 cores.', GPU('Intel(R) UHD Graphics', '0.3', '2.0')],
    // A busy PC: nvidia-smi didn't answer Evani in time, so the GPU line has no card name or memory (tab 0.5.6).
    busy: [RAM('63.8'), 'CPU: 67% busy over about 1 second, 16 cores.', 'GPU: 12% busy. Headroom to the budget: 68 points.'],
    'amd-16': [RAM('63.8'), 'CPU: 20% busy over about 1 second, 16 cores.', GPU('AMD Radeon RX 7800 XT', '1.1', '16.0')],
  }
  const hw = new URLSearchParams(location.search).get('hw') || 'ok'
  const nofiles = new URLSearchParams(location.search).get('nofiles') === '1'
  // Chunked reads (evani.files.read(path, {offset, length?, version?})), picked with the page address:
  //   (left out)   the new Evani.App: parts of at most 8 MB, the version checked on every later part
  //   ?legacy=1    an older Evani.App: the object is ignored and the whole file comes back with no `length`
  //                (a file over 8 MB is refused: "a tab can read up to 8 MB at once")
  //   ?changed=N   the first N later parts (offset > 0) are refused with reason "changed", as if the file was rewritten
  // Every read is recorded in window.__fakeEvani.reads.
  const legacy = new URLSearchParams(location.search).get('legacy') === '1'
  let changedLeft = Number(new URLSearchParams(location.search).get('changed')) || 0
  window.__fakeEvani.reads = []
  window.__fakeEvani.changedLeft = (n) => { if (n !== undefined) changedLeft = n; return changedLeft }
  const readFile = async (p, as) => {
    const opts = as && typeof as === 'object' ? as : null
    window.__fakeEvani.reads.push({ path: p, as: opts ? { offset: opts.offset, length: opts.length, version: opts.version } : as })
    if (opts && !legacy) {
      if (opts.offset > 0 && changedLeft > 0) {
        changedLeft--
        const e = new Error('The file changed while it was being read.')
        e.code = -32602
        e.data = { reason: 'changed' }
        throw e
      }
      const q = new URLSearchParams({ offset: String(opts.offset || 0) })
      if (opts.length !== undefined) q.set('length', String(opts.length))
      if (opts.version !== undefined) q.set('version', opts.version)
      return j(await fetch(`/proj/${encodeURI(p)}?${q}`, { cache: 'no-store' }))
    }
    return j(await fetch(`/proj/${encodeURI(p)}?as=${opts ? 'base64' : as || 'text'}`, { cache: 'no-store' }))
  }
  window.evani = {
    api: { version: 1 },
    callTool: async (name, args) => {
      window.__fakeEvani.tools.push(name)
      if (name !== 'resource_check') {
        const e = new Error('not in the manifest')
        e.code = -32001
        throw e
      }
      if (hw === 'not-allowed') {
        const e = new Error('The user has not allowed this tool yet')
        e.code = -32002
        throw e
      }
      return { content: [{ type: 'text', text: (PCS[hw] || PCS.ok).join('\n') }] }
    },
    ready: Promise.resolve({ apiVersion: 1 }),
    env: async () => ({ project: { name: 'Harness', folderName: 'Harness' }, theme: 'dark', shown: true, visible: true, apiVersion: 1, mode: 'tab' }),
    on: (ev, fn) => { (handlers[ev] = handlers[ev] || []).push(fn) },
    files: {
      read: readFile,
      // ?nofiles=1: the project's top folder has no small file, so the tab's mailbox has nothing to copy a request with.
      list: async (p) => {
        const r = await j(await fetch(`/list?path=${encodeURIComponent(p || '')}`, { cache: 'no-store' }))
        return nofiles && !p ? { ...r, entries: (r.entries || []).filter((e) => e.type !== 'file') } : r
      },
      copy: async (from, to) => j(await fetch('/copy', { method: 'POST', body: JSON.stringify({ from, to }) })),
      save: async ({ name, data }) => {
        const size = data && data.size ? data.size : String(data).length
        window.__fakeEvani.saved.push({ name, size })
        if (data && data.text && /\.html$/.test(name)) window.__fakeEvani.savedText.push({ name, text: await data.text() })
        return { saved: true, name }
      },
    },
    storage: {
      get: async (key) => (key in store ? JSON.parse(store[key]) : null),
      set: async (key, value) => { if (value === null) delete store[key]; else store[key] = JSON.stringify(value) },
      keys: async () => Object.keys(store),
    },
    run: { start: async (opts) => { window.__fakeEvani.runs.push(opts || {}); return { run: 'run-' + window.__fakeEvani.runs.length, accounts: [] } }, end: async () => ({ ended: true }) },
    agents: {
      start: async (spec) => {
        const agent = { agentId: 'agent-' + (agents.length + 1), state: 'working', ...spec }
        agents.push(agent)
        return { agentId: agent.agentId, state: 'working' }
      },
      list: async () => ({ agents: agents.map((a) => ({ agentId: a.agentId, title: a.title, state: a.state, result: a.result })) }),
      status: async (id) => agents.find((a) => a.agentId === id),
      send: async (id, text) => { window.__fakeEvani.sent.push({ id, text }); const a = agents.find((x) => x.agentId === id); if (a) a.state = 'working'; return {} },
      stop: async () => ({}),
    },
    threads: { open: async (id) => { window.__fakeEvani.opened.push(id) } },
    images: {
      generate: async ({ prompt }) => {
        window.__fakeEvani.generated.push(prompt)
        return j(await fetch('/gen', { method: 'POST', body: JSON.stringify({ prompt }) }))
      },
    },
  }
  // Evani.App's service bridge for the E.Mesh tab (src/shared/emeshService.ts there), picked with ?service=<mode>:
  //   real          each call runs `emesh.cmd ctl <verb>` through serve.py, as Evani.App does
  //   installing / not-installed / install-failed   fixed answers, for the install screens (stop ends an install)
  //   getting-ready Install answers "still getting its installer ready" while status still says not-installed, then
  //                 E.Mesh's own install shows
  //   getting-ready-stop-fails   as getting-ready but never shows E.Mesh's own install; the first Stop is refused (busy)
  //   no-source / cant-run   Install is refused (-32015 / -32014) in Evani.App's words
  //   fetch-offline Install's first try can't fetch E.Mesh's files (-32015, reason offline); Retry fetches them
  //   no-folder     every call is refused (-32015): E.Mesh's folder isn't set
  //   adopt         status carries the adopt words (E.Mesh is already in the project folder); the first Install is refused
  //                 (-32007) with them, a second click 1.5 s or more later is answered (installing)
  //   gets-files    status says what Install gets first (via GitHub, about N MB); Install carries on to installing
  //   fetch-late    Install shows installing at once, then fails 1.5 s later (-32015, offline); status still says installing
  //                 for two more looks, then not-installed; Retry (the second Install) is answered
  //   scripted      status says &state=<state> (default stopped); an answered start goes to starting, stop to stopped (or
  //                 install-failed from installing), install to installing; window.__fakeEvani.setState(s) moves the
  //                 launcher on by itself
  //   &refuse=<verb>[.<verb>...]  (real and scripted) the next call of a named verb is refused as busy (-32009), once per mention
  //   (left out)    no bridge: an Evani.App that can't start E.Mesh from the tab yet
  // Like the real one: the object is frozen; Start, Stop and Install reject with -32007 unless the visible tab has a real
  // click (user activation) just now; every answer is cleaned (only the known fields, each type-checked; an unknown state
  // is "error"); a refusal is an Error with `code` (and `data`).
  const mode = new URLSearchParams(location.search).get('service')
  const calls = (window.__fakeEvani.service = [])
  const DL = 'about 30 GB to download (18 GB model weights, 12 GB Python packages and tools); needs 35 GB free'
  const STATES = ['not-installed', 'installing', 'install-failed', 'cant-run', 'stopped', 'starting', 'running', 'error']
  const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
  const text = (v, max, lines) => typeof v !== 'string' ? '' : (lines ? v.replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/g, '') : v.replace(/[\u0000-\u001f\u007f-\u009f]+/g, ' ')).trim().slice(0, max)
  const whole = (v, lo, hi) => typeof v === 'number' && Number.isInteger(v) && v >= lo && v <= hi ? v : null
  // emeshService.ts cleanServiceAnswer: what the page gets from a launcher answer.
  const clean = (raw) => {
    const inst = isObj(raw.install) ? raw.install : null
    const steps = inst ? (whole(inst.steps, 0, 1000) ?? 0) : 0
    return {
      ok: raw.ok === true,
      state: STATES.includes(raw.state) ? raw.state : 'error',
      port: whole(raw.port, 1, 65535),
      pid: whole(raw.pid, 1, 0xffffffff),
      message: text(raw.message, 500),
      last: typeof raw.last === 'string' ? text(raw.last, 300) || null : null,
      install: inst ? {
        step: Math.min(whole(inst.step, 0, 1000) ?? 0, steps || 1000), steps,
        pct: typeof inst.pct === 'number' && Number.isFinite(inst.pct) ? Math.min(100, Math.max(0, Math.round(inst.pct * 10) / 10)) : 0,
        text: text(inst.text, 300), log_tail: text(inst.log_tail, 4000, true),
      } : null,
      already: raw.already === true,
      killed: Array.isArray(raw.killed) ? raw.killed.map((p) => whole(p, 1, 0xffffffff)).filter((p) => p !== null).slice(0, 64) : [],
      busy: raw.busy === true,
      download: text(raw.download, 300),
      log_tail: text(raw.log_tail, 4000, true),
      port_free: typeof raw.port_free === 'boolean' ? raw.port_free : null,
      seconds: typeof raw.seconds === 'number' && Number.isFinite(raw.seconds) && raw.seconds >= 0 ? Math.min(Math.round(raw.seconds * 10) / 10, 86400) : null,
    }
  }
  const refuse = (code, message, data) => Object.assign(new Error(message), { code }, data ? { data } : {})
  const WORD = { start: 'Start', stop: 'Stop', install: 'Install' }
  const needsClick = (verb) => {
    if (verb !== 'status' && !(navigator.userActivation && navigator.userActivation.isActive)) {
      throw refuse(-32007, `E.Mesh’s ${WORD[verb]} needs your click in the E.Mesh tab.`)
    }
  }
  const FIXED = {
    installing: { ok: true, state: 'installing', port: 8931, pid: 4242, download: DL, install: { step: 5, steps: 7, pct: 42, text: 'Downloading the model weights', log_tail: '' } },
    'not-installed': { ok: true, state: 'not-installed', port: 8931, download: DL, message: 'E.Mesh is not installed on this PC yet.' },
    'install-failed': { ok: true, state: 'install-failed', port: 8931, download: DL, message: 'The install did not finish: no internet connection.' },
    stopped: { ok: true, state: 'stopped', port: 8931, download: DL, last: null, message: 'E.Mesh is not running.' },
  }
  const BUSY = 'E.Mesh is busy with another request. Try again in a moment.'
  const refusals = {} // verb -> how many of its next calls are refused
  for (const verb of (new URLSearchParams(location.search).get('refuse') || '').split('.').filter(Boolean)) refusals[verb] = (refusals[verb] || 0) + 1
  const busyOnce = (verb) => {
    if (refusals[verb] > 0) {
      refusals[verb]--
      throw refuse(-32009, BUSY, { reason: 'busy' })
    }
  }
  const READY = 'E.Mesh is still getting its installer ready. This can take a few minutes; its progress shows here.'
  const bridge = (handle) => {
    const t0 = Date.now()
    const call = (verb) => async () => {
      const entry = { verb, at: Date.now() - t0 }
      calls.push(entry)
      try {
        needsClick(verb)
        const answer = clean(await handle(verb))
        Object.assign(entry, { ms: Date.now() - t0 - entry.at, state: answer.state })
        return answer
      } catch (e) {
        entry.error = e.code
        throw e
      }
    }
    window.evani.service = Object.freeze({ status: call('status'), start: call('start'), stop: call('stop'), install: call('install') })
  }
  if (mode === 'real') {
    bridge(async (verb) => {
      busyOnce(verb)
      const body = await (await fetch(`/service/${verb}`, { method: 'POST', body: '{}' })).json()
      if (body.error) throw refuse(body.error.code, body.error.message)
      return body
    })
  } else if (mode === 'scripted') {
    let now = new URLSearchParams(location.search).get('state') || 'stopped'
    const MESSAGE = { error: 'E.Mesh stopped with an error: its worker could not load the model.', 'install-failed': 'The install did not finish: no internet connection.' }
    const answer = () => now === 'installing' ? FIXED.installing
      : { ok: true, state: now, port: 8931, download: DL, message: MESSAGE[now] || '', ...(now === 'starting' || now === 'error' ? { pid: 4243 } : {}) }
    window.__fakeEvani.setState = (state) => { now = state }
    bridge(async (verb) => {
      if (verb !== 'status') busyOnce(verb)
      if (verb === 'start') now = 'starting'
      else if (verb === 'stop') now = now === 'installing' ? 'install-failed' : 'stopped'
      else if (verb === 'install') now = 'installing'
      return answer()
    })
  } else if (FIXED[mode]) {
    let answer = FIXED[mode]
    bridge(async (verb) => {
      if (verb === 'install') answer = FIXED.installing
      else if (verb === 'stop' && answer.state === 'installing') answer = { ...FIXED['install-failed'], message: 'The install was stopped. Install again to carry on where it stopped.' }
      return answer
    })
  } else if (mode === 'getting-ready') {
    let asked = 0
    let after = 0
    bridge(async (verb) => {
      if (verb === 'install') { asked = Date.now(); return { ok: true, state: 'installing', message: READY } }
      if (verb === 'stop') { asked = 0; after = 0; return { ...FIXED['install-failed'], message: 'The install was stopped.' } }
      if (!asked) return FIXED['not-installed']
      after++
      return after > 4 ? FIXED.installing : FIXED['not-installed'] // E.Mesh's own install shows a few looks later
    })
  } else if (mode === 'getting-ready-stop-fails') {
    // The installer stays "getting ready" (status keeps saying not-installed, so only the tab's hold shows the install).
    // The first Stop is refused as busy; the second one ends the install.
    let asked = 0
    let stops = 0
    bridge(async (verb) => {
      if (verb === 'install') { asked = Date.now(); return { ok: true, state: 'installing', message: READY } }
      if (verb === 'stop') {
        if (++stops === 1) throw refuse(-32016, 'E.Mesh is busy with another request. Try again in a moment.', { reason: 'busy' })
        asked = 0
        return { ...FIXED['install-failed'], message: 'The install was stopped.' }
      }
      return FIXED['not-installed']
    })
  } else if (mode === 'no-source' || mode === 'cant-run') {
    bridge(async (verb) => {
      if (verb !== 'install') return FIXED['not-installed']
      if (mode === 'cant-run') throw refuse(-32014, 'This PC can’t run E.Mesh: its graphics card has under 8 GB. Nothing was installed or downloaded.', { problems: ['graphics card'] })
      throw refuse(-32015, 'E.Mesh’s own files aren’t on this PC yet, and this Evani.App doesn’t carry them, so Install can’t start here. Choose the folder that holds E.Mesh in Settings › Tabs › E.Mesh.', { reason: 'no-source' })
    })
  } else if (mode === 'fetch-offline') {
    // Install on a PC with no E.Mesh files: the first fetch fails (offline), Retry gets them and E.Mesh's install starts.
    let tries = 0
    let fetching = 0
    const GETTING = { ok: true, state: 'installing', install: { step: 0, steps: 7, pct: 1, text: 'Getting E.Mesh’s files', log_tail: '' } }
    bridge(async (verb) => {
      if (verb === 'install') {
        if (++tries === 1) throw refuse(-32015, 'E.Mesh’s files couldn’t be downloaded: this PC can’t reach GitHub right now. Check the internet connection, then click Retry.', { reason: 'offline' })
        fetching = Date.now()
        return GETTING
      }
      return fetching ? GETTING : FIXED['not-installed']
    })
  } else if (mode === 'adopt') {
    const ADOPT = 'E.Mesh is already on this PC, in your project folder EVANI.Mesh. Click Install again to use that folder.'
    let first = 0
    let taken = false
    bridge(async (verb) => {
      if (verb !== 'install') return taken ? FIXED.installing : { ...FIXED['not-installed'], message: ADOPT }
      if (!first) { first = Date.now(); throw refuse(-32007, ADOPT) }
      if (Date.now() - first < 1500) throw refuse(-32007, ADOPT)
      taken = true
      return FIXED.installing
    })
  } else if (mode === 'gets-files') {
    const GETS = 'Install first gets E.Mesh’s files from its GitHub page (about 40 MB), then installs it.'
    let taken = false
    bridge(async (verb) => {
      if (verb === 'install') { taken = true; return FIXED.installing }
      return taken ? FIXED.installing : { ...FIXED['not-installed'], message: GETS }
    })
  } else if (mode === 'fetch-late') {
    const GETTING = { ok: true, state: 'installing', install: { step: 0, steps: 7, pct: 1, text: 'Getting E.Mesh’s files', log_tail: '' } }
    let tries = 0
    let fetching = 0
    let stale = 0
    let said = ''
    window.__fakeEvani.setMessage = (m) => { said = m } // a new status message (Evani.App found E.Mesh in a project folder, ...)
    bridge(async (verb) => {
      if (verb === 'install') {
        if (++tries === 1) {
          fetching = Date.now()
          await new Promise((r) => setTimeout(r, 1500))
          stale = 2
          fetching = 0
          throw refuse(-32015, 'E.Mesh’s files couldn’t be downloaded: this PC can’t reach GitHub right now. Check the internet connection, then click Retry.', { reason: 'offline' })
        }
        fetching = Date.now()
        return FIXED.installing
      }
      if (fetching) return fetching && tries > 1 ? FIXED.installing : GETTING
      if (stale > 0) { stale--; return GETTING }
      return said ? { ...FIXED['not-installed'], message: said } : FIXED['not-installed']
    })
  } else if (mode === 'no-folder') {
    bridge(async () => { throw refuse(-32015, 'Evani.App can’t tell where E.Mesh’s folder is (Settings › Tabs › E.Mesh).') })
  }
})()
