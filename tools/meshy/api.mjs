// Tiny Meshy REST client. The key comes from MESHY_API_KEY, or (if unset) the
// "meshy" MCP server entry in the Claude user config. It is never printed or saved.
// MESHY_CLAUDE_CONFIG names that config file; left out, it is .claude.json in the home folder.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const CONFIG = process.env.MESHY_CLAUDE_CONFIG || path.join(os.homedir(), '.claude.json');

function findMeshy(o) {
  if (!o || typeof o !== 'object') return null;
  if (o.mcpServers && o.mcpServers.meshy) return o.mcpServers.meshy;
  for (const k of Object.keys(o)) { const r = findMeshy(o[k]); if (r) return r; }
  return null;
}

export function apiKey() {
  if (process.env.MESHY_API_KEY) return process.env.MESHY_API_KEY;
  const m = findMeshy(JSON.parse(fs.readFileSync(CONFIG, 'utf8')));
  const k = m && m.env && m.env.MESHY_API_KEY;
  if (!k) throw new Error('No Meshy key found');
  process.env.MESHY_API_KEY = k;
  return k;
}

export const BASE = 'https://api.meshy.ai';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function call(method, path, body, { tries = 6 } = {}) {
  for (let i = 0; ; i++) {
    let res;
    try {
      res = await fetch(BASE + path, {
        method,
        headers: { Authorization: 'Bearer ' + apiKey(), ...(body ? { 'Content-Type': 'application/json' } : {}) },
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch (e) {
      if (i < tries) { await sleep(2000 * (i + 1)); continue; }
      throw new Error(`${method} ${path} -> network: ${(e.cause && e.cause.code) || e.message}`);
    }
    const text = await res.text();
    if (res.status === 429 || res.status >= 500) {
      if (i < tries) { const wait = Math.min(60000, 2000 * 2 ** i); await sleep(wait); continue; }
    }
    let data; try { data = JSON.parse(text); } catch { data = text; }
    if (!res.ok) { const e = new Error(`${method} ${path} -> ${res.status}: ${typeof data === 'string' ? data.slice(0, 300) : JSON.stringify(data).slice(0, 300)}`); e.status = res.status; e.data = data; throw e; }
    return data;
  }
}

export async function download(url, file) {
  for (let i = 0; ; i++) {
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error('download ' + res.status);
      const buf = Buffer.from(await res.arrayBuffer());
      fs.writeFileSync(file + '.part', buf);
      fs.renameSync(file + '.part', file);
      return buf.length;
    } catch (e) {
      if (i >= 3) throw e;
      await sleep(2000 * (i + 1));
    }
  }
}

export async function waitTask(kind, id, { every = 5000, onTick } = {}) {
  for (;;) {
    const t = await call('GET', `/openapi/${kind}/${id}`);
    if (onTick) onTick(t);
    if (['SUCCEEDED', 'FAILED', 'CANCELED'].includes(t.status)) return t;
    await sleep(every);
  }
}

// CLI: node api.mjs GET /openapi/v1/balance
if (process.argv[1] && process.argv[1].endsWith('api.mjs') && process.argv[2]) {
  const [method, path, body] = process.argv.slice(2);
  call(method, path, body ? JSON.parse(body) : undefined)
    .then((d) => console.log(JSON.stringify(d, null, 1).slice(0, 4000)))
    .catch((e) => { console.error(e.message); process.exit(1); });
}
