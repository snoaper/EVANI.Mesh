// Edits create fresh model IDs. Use a disposable workspace.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'
import fs from 'node:fs/promises'
import path from 'node:path'
const target=new URL(process.argv[2])
assert.equal(target.hostname,'127.0.0.1')
target.search='?view=rig'
const browser=await chromium.launch({channel:process.env.MESH_BROWSER||'chrome',headless:true,args:['--enable-unsafe-swiftshader']})
const page=await browser.newPage({viewport:{width:1430,height:940},deviceScaleFactor:1})
page.setDefaultTimeout(45000)
const out=process.env.MESH_SCREENSHOTS
if(out)await fs.mkdir(out,{recursive:true})
const errors=[]
page.on('pageerror',e=>{errors.push(e.message);console.error(String(e))})
page.on('console',e=>{if(e.type()==='error')errors.push(e.text().slice(-300))})
const id=name=>page.locator('#'+name)
const btn=name=>page.getByRole('button',{name,exact:true})
const tick=async()=>await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))
const snap=async name=>{await tick();if(out)await page.screenshot({path:path.join(out,'Rig-'+name+'.png')})}
const pos=async n=>{const r=await btn('Adjust '+n).boundingBox();return [r.x+r.width/2,r.y+r.height/2]}
const distance=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1])
const coords=async()=>[Number(await id('pivot-x').inputValue()),Number(await id('pivot-y').inputValue()),Number(await id('pivot-z').inputValue())]
const select=async name=>{await id('joint').selectOption({label:name});await tick()}
try{
 await page.goto(target.toString(),{waitUntil:'domcontentloaded'})
 await id('pivot-panel').waitFor()
 await select('Right elbow')
 await snap('Rest')
 const old=await coords(),wr=await pos('Right wrist'),other=await pos('Left elbow')
 const [x,y]=await pos('Right elbow')
 await id('rig-mirror').check()
 await page.mouse.move(x,y);await page.mouse.down()
 await page.mouse.move(x-10,y+12,{steps:6});await page.mouse.up();await tick()
 const now=await coords()
 assert.ok(distance(now,old)>.001)
 assert.ok(distance(wr,await pos('Right wrist'))<.15,'Fixed child must stay put')
 assert.ok(distance(other,await pos('Left elbow'))>2,'Opposite joint should mirror')
 assert.ok((await id('pivot-summary').innerText()).includes('2 pivots'))
 await btn('Undo').click()
 assert.deepEqual(await coords(),old)
 await btn('Redo').click()
 assert.deepEqual(await coords(),now)
 await btn('Original').click();await tick()
 assert.ok(distance([x,y],await pos('Right elbow'))<.1)
 await btn('Original').click()
 await id('rig-chain').check()
 const xInput=id('pivot-x')
 await xInput.fill(String(now[0]-.009));await xInput.press('Tab');await tick()
 assert.ok(distance(wr,await pos('Right wrist'))>1)
 await btn('Undo').click()
 await id('rig-chain').uncheck()
 await btn('Move along Z axis').press('ArrowUp')
 const final=await coords()
 assert.notEqual(final[2],now[2])
 await id('review').selectOption('weights')
 await id('rig-scrub').evaluate(el=>{el.value=30;el.dispatchEvent(new Event('input',{bubbles:true}))})
 await snap('Weights')
 await id('review').selectOption('normal')
 const numClips=await id('rig-trial-mode').locator('option').count()-1
 if(numClips){
  await id('rig-trial-mode').selectOption({label:'Wave'})
  await page.waitForFunction(()=>Number(document.querySelector('#rig-scrub').value)>.22)
  await btn('Pause rig test').click()
  await snap('Animation')
 }else{
  assert.ok(await id('rig-presets').isVisible())
  await id('rig-presets').check()
 }
 await btn('Rest pose').click()
 await snap('Position')
 for(const w of [1280,950,740,592,390,320]){
   await page.setViewportSize({width:w,height:820});await tick()
   const bad=await page.evaluate(()=>['#editor-header','#rig-trial','#motion-inspector','#pivot-coords'].filter(s=>{const e=document.querySelector(s);return e.scrollWidth>e.clientWidth+3}))
   if(w===390||w===592)await snap('Panel'+w)
   assert.deepEqual(bad,[])
 }
 await page.setViewportSize({width:1430,height:940})
 const rx=page.waitForResponse(r=>r.url().endsWith('/rig_edit'))
 await btn('Save rig copy').click()
 const r=await rx,m=await r.json()
 assert.ok(r.ok(),JSON.stringify(m).slice(0,200))
 assert.notEqual(m.id,new URLSearchParams(target.hash.slice(1)).get('model'))
 await id('playback').waitFor()
 assert.equal(await id('clips').locator('option').count(),numClips||4)
 await btn('Edit rig').click()
 await id('pivot-panel').waitFor()
 await select('Right elbow')
 assert.deepEqual(await coords(),final)
 assert.ok(m.result.rig_edit.bind_error<.00001)
 console.log(m.id,'joint pivot and mirrored copy reloaded',final,'with',m.result.rig_edit.clips.length,'clips.')
 assert.deepEqual(errors,[])
}catch(e){console.error(e,errors);await snap('Failure');console.log((await page.locator('body').innerText()).slice(-660));process.exitCode=1}
finally{await page.close();await browser.close()}
