// Stand-in for Evani.App's window.evani bridge (only the calls the E.Mesh tab uses), backed by serve.py.
;(function () {
  async function j(res) {
    const body = await res.json()
    if (!res.ok || body.missing) {
      const e = new Error(body.error || 'failed')
      e.code = -32602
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
  }
  const hw = new URLSearchParams(location.search).get('hw') || 'ok'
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
      read: async (p, as) => j(await fetch(`/proj/${encodeURI(p)}?as=${as || 'text'}`, { cache: 'no-store' })),
      list: async (p) => j(await fetch(`/list?path=${encodeURIComponent(p || '')}`, { cache: 'no-store' })),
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
  // Evani.App's launcher hook for E.Mesh, picked with ?service=<mode> on the page address:
  //   real       each call runs `emesh.cmd ctl <verb>` through serve.py, as Evani.App does
  //   installing / not-installed / install-failed   fixed answers, for the install screens
  //   (left out) no hook: an Evani.App that can't start E.Mesh from the tab yet
  const mode = new URLSearchParams(location.search).get('service')
  const calls = (window.__fakeEvani.service = [])
  const DL = 'about 30 GB to download (18 GB model weights, 12 GB Python packages and tools); needs 35 GB free'
  const FAKE = {
    installing: { ok: true, state: 'installing', port: 8931, download: DL, install: { step: 5, steps: 7, pct: 42, text: 'Downloading the model weights' } },
    'not-installed': { ok: true, state: 'not-installed', port: 8931, download: DL, message: 'E.Mesh is not installed on this PC yet.' },
    'install-failed': { ok: true, state: 'install-failed', port: 8931, download: DL, message: 'The install did not finish: no internet connection.' },
  }
  if (mode === 'real') {
    const t0 = Date.now()
    const call = (verb) => async () => {
      const entry = { verb, at: Date.now() - t0 }
      calls.push(entry)
      const answer = await (await fetch(`/service/${verb}`, { method: 'POST', body: '{}' })).json()
      Object.assign(entry, { ms: Date.now() - t0 - entry.at, state: answer.state })
      return answer
    }
    window.evani.service = { status: call('status'), start: call('start'), stop: call('stop'), install: call('install') }
  } else if (FAKE[mode]) {
    let answer = FAKE[mode]
    const call = (verb) => async () => {
      calls.push(verb)
      if (verb === 'install') answer = FAKE.installing
      return answer
    }
    window.evani.service = { status: call('status'), start: call('start'), stop: call('stop'), install: call('install') }
  }
})()
