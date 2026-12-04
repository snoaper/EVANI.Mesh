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
        return { saved: true, name }
      },
    },
    images: {
      generate: async ({ prompt }) => {
        window.__fakeEvani.generated.push(prompt)
        return j(await fetch('/gen', { method: 'POST', body: JSON.stringify({ prompt }) }))
      },
    },
  }
})()
