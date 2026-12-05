// Render the original GLB and one or more emitted files in a muted headless browser.
import { chromium } from 'playwright-core';
import { mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises';
import { basename, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));
const root = resolve(here,'../..');
const [model, renderDir, ...outputs] = process.argv.slice(2);
if (!model || !renderDir || !outputs.length) {
  throw Error('Usage: node measure.mjs model.glb render-directory output.html [other-output.html ...]');
}
const files = outputs.length === 1 && (await stat(outputs[0])).isDirectory()
  ? (await readdir(outputs[0])).filter(name=>name.endsWith('.html')).map(name=>join(outputs[0],name))
  : outputs;
const views = [
  ['front',0,.12], ['front-quarter',Math.PI/4,.16], ['side',Math.PI/2,.10],
  ['rear-quarter',3*Math.PI/4,.17], ['back',Math.PI,.12], ['other-side',-Math.PI/2,.10],
  ['high-quarter',-Math.PI/4,.49], ['low-quarter',Math.PI/4,-.23],
];
const extraViews = process.env.PURE_CODE_EXTENDED === '1'
  ? [['other-front-quarter',-Math.PI/4,.16], ['top',0,Math.PI/2-.01]]
  : [];
const dimension = 416;
const closeup = process.env.PURE_CODE_CLOSEUP === '1';
const scratch = resolve(renderDir);
const profile = join(scratch,'profile');
const template = await readFile(join(here,'viewer.html'),'utf8');
const runtime = template.match(/<script>([\s\S]+?)<\/script>/)[1];
const modelFile = await readFile(model);
const origin = 'http://pure-code.invalid';
const threeRoot = resolve(root,'node_modules/three');
const browser = await chromium.launchPersistentContext(profile,{
  executablePath:process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless:true,
  args:['--mute-audio','--ignore-gpu-blocklist','--enable-unsafe-swiftshader'],
  viewport:{width:dimension,height:dimension},
  deviceScaleFactor:1,
  offline:true,
});

const reference = `<!doctype html><meta charset="utf-8"><canvas></canvas>
<script type="importmap">{"imports":{"three":"/three/build/three.module.js","three/addons/":"/three/examples/jsm/"}}</script>
<script>${runtime}</script>
<script type="module">
  import { Box3, Vector3, Matrix3 } from 'three';
  import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
  window.compareReady=(async()=>{
    const gltf=await new GLTFLoader().loadAsync('/model.glb');
    const scene=gltf.scene;
    scene.updateMatrixWorld(true);
    const bounds=new Box3().setFromObject(scene,true);
    const center=bounds.getCenter(new Vector3());
    const size=bounds.getSize(new Vector3());
    const scale=Math.max(size.x,size.y,size.z);
    const parts=[];
    const vector=new Vector3();
    const wrap={1000:10497,1001:33071,1002:33648};
    const texture=map=>map&&({
      image:map.image, wrapS:wrap[map.wrapS], wrapT:wrap[map.wrapT],
      magFilter:map.magFilter===1003?9728:9729,
    });
    scene.traverse(mesh=>{
      if (!mesh.isMesh) return;
      const {geometry, material}=mesh;
      if (!geometry.getAttribute('normal')) geometry.computeVertexNormals();
      const {position, normal, uv, color}=geometry.attributes;
      const normals=new Float32Array(3*position.count), positions=new Float32Array(normals.length);
      const uvs=uv?new Float32Array(2*position.count):undefined;
      const colours=color?new Float32Array(normals.length):undefined;
      const normalMatrix=new Matrix3().getNormalMatrix(mesh.matrixWorld);
      for (let i=0;i<position.count;i++) {
        vector.fromBufferAttribute(position,i).applyMatrix4(mesh.matrixWorld).sub(center).divideScalar(scale);
        vector.toArray(positions,3*i);
        vector.fromBufferAttribute(normal,i).applyNormalMatrix(normalMatrix).toArray(normals,3*i);
        if (uv) { uvs[2*i]=uv.getX(i); uvs[2*i+1]=uv.getY(i); }
        if (color) vector.fromBufferAttribute(color,i).toArray(colours,3*i);
      }
      const indices=Uint32Array.from(geometry.index?.array||positions.subarray(0,position.count),(_,i)=>geometry.index?_:i);
      if (mesh.matrixWorld.determinant()<0) {
        for (let i=0;i<indices.length;i+=3) [indices[i+1],indices[i+2]]=[indices[i+2],indices[i+1]];
      }
      parts.push({
        reference:true,positions,normals,indices,uv:uvs,colours,doubleSided:material.side===2,
        baseMap:texture(material.map), emissionMap:texture(material.emissiveMap),
        mrMap:texture(material.metalnessMap||material.roughnessMap),
        baseFactor:[...material.color.toArray(),material.opacity],
        emissionFactor:material.emissive?.clone().multiplyScalar(material.emissiveIntensity).toArray(),
        mrFactor:[material.roughness??1,material.metalness??0],
      });
    });
    const canvas=document.querySelector('canvas');
    canvas.width=canvas.height=${dimension};
    return createView(canvas,parts,false);
  })();
</script>`;

await browser.route(`${origin}/**`,async route=>{
  const { pathname } = new URL(route.request().url());
  if (pathname === '/reference') {
    await route.fulfill({ contentType:'text/html',body:reference });
  } else if (pathname === '/model.glb') {
    await route.fulfill({ contentType:'model/gltf-binary',body:modelFile });
  } else if (pathname.startsWith('/three/') && pathname.endsWith('.js')) {
    const file = resolve(threeRoot,pathname.slice('/three/'.length));
    if (!file.startsWith(threeRoot+'\\') && !file.startsWith(threeRoot+'/')) return route.abort();
    await route.fulfill({ contentType:'text/javascript',body:await readFile(file) });
  } else {
    await route.abort();
  }
});

async function openPage(url, comparison=false) {
  const page=await browser.newPage();
  const errors=[];
  const network=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',req=>{ if (/^https?:/.test(req.url())) network.push(req.url()); });
  if (comparison) {
    await page.addInitScript(()=>{
      const getContext=HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext=function(type,options) {
        return getContext.call(this,type,type==='webgl2'?{...options,antialias:false}:options);
      };
    });
  }
  await page.goto(url,{waitUntil:'load',timeout:30000});
  return {page,errors,network};
}

async function render(url, label, referencePage) {
  const {page,errors}=await openPage(url,!referencePage);
  try {
    await page.waitForFunction(isReference=>isReference?!!window.compareReady:!!window.modelReady,referencePage);
    const images=await page.evaluate(async({referencePage,views,extraViews,dimension,closeup})=>{
      const canvas=document.querySelector('canvas');
      if (!canvas) throw Error('Missing canvas');
      const viewer=await (referencePage?window.compareReady:window.modelReady);
      const capture=([name,yaw,pitch],size)=>{
        if (canvas.width!==size || canvas.height!==size) canvas.width=canvas.height=size;
        viewer.draw(yaw,pitch,1.98,[0,0,0],false,0);
        if (viewer.gl.getError()) throw Error('WebGL render failed for '+name);
        return [name,viewer.gl.canvas.toDataURL('image/png').split(',')[1]];
      };
      const frames=[...views,...extraViews].map(view=>capture(view,dimension));
      if (closeup) frames.push(capture(['front-large',...views[0].slice(1)],2*dimension));
      return frames;
    },{referencePage,views,extraViews,dimension,closeup});
    if (errors.length) throw Error(errors.join('\n'));
    const folder=join(scratch,label);
    await mkdir(folder,{recursive:true});
    for (const [view,png] of images) await writeFile(join(folder,view+'.png'),Buffer.from(png,'base64'));
  } finally {
    await page.close();
  }
}

async function smoke(file) {
  const url=pathToFileURL(resolve(file)).href;
  const {page,errors,network}=await openPage(url);
  try {
    await page.evaluate(async()=>{ await window.modelReady; });
    for (const width of [700,1280,2560]) {
      await page.setViewportSize({width,height:760});
      await page.waitForFunction(width=>document.querySelector('canvas').clientWidth===width,width);
      const baseline=await page.locator('canvas').evaluate(canvas=>canvas.toDataURL());
      await page.locator('canvas').press('ArrowRight');
      await page.waitForFunction(previous=>document.querySelector('canvas').toDataURL()!==previous,baseline);
      const ok=await page.locator('#status').evaluate(element=>{
        const box=element.getBoundingClientRect();
        return element.textContent.includes('rotate')&&box.left>=0&&box.right<=innerWidth&&box.bottom<=innerHeight;
      });
      if (!ok) throw Error(`Viewer layout failed at ${width}px`);
    }
    if (errors.length||network.length) throw Error([...errors,...network].join('\n'));
  } finally {
    await page.close();
  }
}

try {
  if (process.env.PURE_CODE_SMOKE) {
    for (const file of files) {
      await smoke(file);
      console.log(`Offline viewer passed at 700, 1280 and 2560px: ${file}`);
    }
  }
  await render(origin+'/reference','reference',true);
  for (const file of files) {
    const label=basename(file,'.html');
    await render(pathToFileURL(resolve(file)).href,label,false);
    console.log(`Rendered ${label}: ${(await stat(file)).size} bytes, ${views.length+extraViews.length} views`);
  }
  const manifest={views:views.map(([name])=>name), extraViews:extraViews.map(([name])=>name), dimension,
                  outputs:await Promise.all(files.map(async file=>[basename(file,'.html'),(await stat(file)).size]))};
  await writeFile(join(scratch,'renders.json'),JSON.stringify(manifest,null,2)+'\n');
} finally {
  await browser.close();
}
