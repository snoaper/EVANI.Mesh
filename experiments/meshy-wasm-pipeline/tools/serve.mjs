// Tiny static server for the tests:
//   /exp/*    -> experiments/meshy-wasm-pipeline
//   /models/* -> .evani/tmp/meshy-wasm/models (copies of the test models)
//   /three/*  -> node_modules/three
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';

const port = Number(process.argv[2]) || 8960;
const here = path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'));
const projectRoot = path.resolve(here, '..', '..', '..');
const roots = {
  exp: path.resolve(here, '..'),
  models: path.join(projectRoot, '.evani', 'tmp', 'meshy-wasm', 'models'),
  three: path.join(projectRoot, 'node_modules', 'three'),
};
const mime = {
  '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.wasm': 'application/wasm',
  '.glb': 'model/gltf-binary', '.json': 'application/json', '.png': 'image/png',
};
http.createServer((req, res) => {
  const parts = decodeURIComponent(new URL(req.url, 'http://x').pathname).split('/').filter(Boolean);
  const root = roots[parts.shift()];
  const file = root && path.resolve(root, ...parts);
  if (!file || !file.startsWith(root) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
    res.writeHead(404);
    res.end('not found');
    return;
  }
  res.writeHead(200, { 'content-type': mime[path.extname(file)] || 'application/octet-stream', 'cache-control': 'no-store' });
  fs.createReadStream(file).pipe(res);
}).listen(port, '127.0.0.1', () => console.log('listening', port, JSON.stringify(roots)));
