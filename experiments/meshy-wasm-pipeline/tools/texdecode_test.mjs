// Does createImageBitmap's default handling change texture pixels on their way into WebGL?
// Decodes a PNG with the viewer's call (defaults) and with { premultiplyAlpha:'none', colorSpaceConversion:'none' },
// uploads each to an RGBA8 texture, reads sampled texels back, and prints them for check against the PNG itself.
// usage: node texdecode_test.mjs <png url path under the test server> <out.json>
import { chromium } from 'playwright-core';
import fs from 'node:fs';

const [pngUrl, outPath] = process.argv.slice(2);
const ctx = await chromium.launchPersistentContext('C:/VibeArea/EVANI.Mesh/.evani/tmp/meshy-wasm/profile2', {
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true, args: ['--headless=new', '--mute-audio'],
});
const page = await ctx.newPage();
await page.goto('http://127.0.0.1:8960/exp/tools/three-ref.html?model=none');
const res = await page.evaluate(async (url) => {
  const blob = await (await fetch(url)).blob();
  const gl = new OffscreenCanvas(4, 4).getContext('webgl2');
  async function readBack(opts) {
    const bmp = opts ? await createImageBitmap(blob, opts) : await createImageBitmap(blob);
    const w = bmp.width, h = bmp.height;
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bmp);
    const fb = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
    const px = new Uint8Array(w * h * 4);
    gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
    // deterministic sample of 20000 texels
    let seed = 12345; const rnd = () => ((seed = (seed * 1103515245 + 12345) >>> 0) / 4294967296);
    const samples = [];
    for (let i = 0; i < 20000; i++) {
      const x = Math.floor(rnd() * w), y = Math.floor(rnd() * h), o = (y * w + x) * 4;
      samples.push([x, y, px[o], px[o + 1], px[o + 2], px[o + 3]]);
    }
    gl.deleteTexture(t); gl.deleteFramebuffer(fb); bmp.close();
    return { w, h, samples };
  }
  return { asPasted: await readBack(null), fixed: await readBack({ premultiplyAlpha: 'none', colorSpaceConversion: 'none' }) };
}, pngUrl);
await ctx.close();
fs.writeFileSync(outPath, JSON.stringify(res));
console.log('ok', res.asPasted.w, res.asPasted.h);
