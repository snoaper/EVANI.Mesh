// Stand-in for Evani.App's window.evani bridge (only the calls the E.Mesh tab uses), backed by serve.py.
;(function () {
  async function j(res) {
    const body = await res.json()
    if (!res.ok) {
      const e = new Error(body.error || 'failed')
      e.code = -32602
      throw e
    }
    return body
  }
  const handlers = {}
  window.__fakeEvani = { saved: [], generated: [] }
  window.evani = {
    api: { version: 1 },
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
