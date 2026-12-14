// Run against an isolated Evani Mesh server. No user browser profile or external website is used.
import { strict as assert } from 'node:assert'
import path from 'node:path'
import fs from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'

const target = new URL(process.argv[2] || 'http://127.0.0.1:8933/app/')
assert.equal(target.hostname, '127.0.0.1')
const browser = await chromium.launch({
  channel: process.env.MESH_BROWSER || 'chrome',
  headless: true,
  args: ['--enable-unsafe-swiftshader']
})
const out = process.env.MESH_SCREENSHOTS
const artifact = async (page, name, fullPage=false) => {
  if (!out) return
  await fs.mkdir(out, { recursive:true })
  await page.screenshot({path:path.join(out,name+'.png'),fullPage})
}
const folder = path.dirname(fileURLToPath(import.meta.url))
const errors = []
try {
  const page = await browser.newPage({viewport:{width:1487,height:1058},deviceScaleFactor:1})
  page.setDefaultTimeout(45000)
  page.on('pageerror', e => { errors.push(String(e)); console.error(e) })
  page.on('console', e => {
    if (['warning','error'].includes(e.type())) console.log(e.type(),e.text().slice(0,480))
    if (e.type()==='error') errors.push(e.text())
  })
  page.on('request', req => {
    if (/^https?:/.test(req.url()) && new URL(req.url()).origin!==target.origin) errors.push('Remote request: '+req.url())
  })
  page.on('response', r => { if (!r.ok() && r.status() >= 400) errors.push(r.url()+' '+r.status()) })
  const button = name => page.getByRole('button',{name,exact:true})
  const frames = async () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  const checkFit = async () => {
    const issues = await page.evaluate(() => Array.from(document.querySelectorAll('button, h1, .field, #actions, .seg, #viewer-tools, #playback')).filter(e => e.clientWidth && e.scrollWidth > e.clientWidth + 3).map(e => e.id || e.textContent.trim()))
    assert.deepEqual(issues, [])
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true)
  }
  await page.goto(target.toString(), {waitUntil:'domcontentloaded'})
  assert.equal(await page.title(),'Evani Mesh')
  await page.locator('#stats span, #fallback:not([hidden]), #error:not([hidden])').first().waitFor()
  await frames()
  console.log((await page.locator('body').innerText()).slice(0,560))
  await artifact(page, 'Desktop')
  assert.equal(await page.locator('#fallback').isVisible(),false)
  assert.equal(await page.locator('#error').isVisible(),false)
  assert.ok((await page.locator('#stats').innerText()).includes('Tris'))
  await checkFit()
  const original = await page.locator('#viewport canvas').screenshot()
  await button('Clay').click()
  await frames()
  const clay = await page.locator('#viewport canvas').screenshot()
  assert.ok(!clay.equals(original),'Clay shading must change the rendered pixels.')
  await button('Wireframe').click()
  await frames()
  assert.equal(await button('Wireframe').getAttribute('aria-pressed'),'true')
  await button('Textured').click()
  await button('Turntable').click()
  await frames()
  await button('Turntable').click()
  await button('Floor grid').click()
  await button('Floor grid').click()
  await button('Fit model').click()
  await button('Expand viewer').click()
  assert.equal(await page.getByRole('heading',{name:'Evani Mesh'}).isVisible(),false)
  await page.keyboard.press('Escape')
  await button('History').click()
  assert.ok(await page.locator('#jobs button').count() >= 1)
  await button('Create').click()
  await button('Settings').click()
  await page.getByRole('dialog').getByText('Blender',{exact:true}).waitFor()
  await button('Done').click()
  await button('Export').click()
  const link = page.getByRole('link',{name:/^GLB/})
  const downloadP = page.waitForEvent('download')
  await link.click()
  const download = await downloadP
  assert.ok(download.suggestedFilename().endsWith('.glb'))
  assert.equal(await download.failure(),null)
  await page.keyboard.press('Escape')
  for (const [width,height] of [[1280,720],[960,670],[791,830],[732,690],[576,820],[390,844],[320,720]]) {
    await page.setViewportSize({width,height})
    await frames()
    await artifact(page,width===390?'Mobile':'Width-'+width,true)
    await checkFit()
  }
  await page.setViewportSize({width:1280,height:840})
  if (process.env.MESH_TEST_RIG_ID) {
    const id = process.env.MESH_TEST_RIG_ID
    assert.match(id,/^[a-z0-9-]+$/)
    await page.goto(new URL('#model='+id, target).toString())
    await page.locator('#playback').waitFor()
    const clips = await page.locator('#clips option').allTextContents()
    assert.ok(['Idle','Jump','Walk','Wave'].every(label=>clips.includes(label)))
    await button('Pause').click()
    const rest = await page.locator('#viewport canvas').screenshot()
    await page.locator('#clips').selectOption({label:'Wave'})
    await page.locator('#time').press('Home')
    for (let i=0;i<5;i++) await page.locator('#time').press('PageUp')
    await frames()
    const wave = await page.locator('#viewport canvas').screenshot()
    assert.ok(!wave.equals(rest),'The pose should change when scrubbing a clip.')
    await artifact(page,'Wave')
    await button('Bones').click()
    await frames()
    assert.ok(!wave.equals(await page.locator('#viewport canvas').screenshot()))
    await button('Bones').click()
    await button('Play').click()
    const value = await page.locator('#time').inputValue()
    await page.waitForFunction(t=>document.querySelector('#time').value!==t, value)
    await button('Pause').click()
    await button('Still').click()
    await page.locator('#playback').waitFor({state:'hidden'})
    await button('Show animation').click()
    await page.locator('#playback').waitFor()
    await button('Export').click()
    assert.ok(await page.getByRole('link',{name:/Animated GLB/}).isVisible())
    assert.ok(await page.getByRole('link',{name:/Animated FBX/}).isVisible())
    await page.keyboard.press('Escape')
  }
  if (process.env.MESH_TEST_IMPORT === '1') {
    await page.locator('#glb').setInputFiles(path.join(folder,'data/mannequin.glb'))
    await page.getByRole('heading',{name:'mannequin'}).waitFor()
    await page.locator('#stats span').first().waitFor()
    assert.equal(await page.locator('#error').isVisible(),false)
    await button('Convert to code').click()
    await page.locator('#tier').selectOption('low')
    await button('Convert').click()
    await page.locator('#preview').waitFor({timeout:180000})
    await page.frameLocator('#preview').locator('canvas').waitFor()
    await artifact(page,'Code')
    await button('Close converter').click()
  }
  assert.deepEqual(errors,[])
  console.log('Evani Mesh browser checks passed.')
} catch (error) {
  const page=browser.contexts()[0]?.pages()[0]
  if (page) { await artifact(page,'Diagnostic',true); console.log((await page.locator('body').innerText()).slice(0,820)) }
  throw error
} finally {
  for (const context of browser.contexts()) await context.close()
  await browser.close()
}
