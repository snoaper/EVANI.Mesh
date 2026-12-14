import { Viewer } from './viewer.js'
import { Studio } from './studio.js'
import { TemplateLibrary } from './templates.js'
import { MixStudio, installTheme } from './mix.js'
import { icon, installIcons } from './icons.js'

installIcons()
installTheme()
const $ = id => document.getElementById(id)
const show = (id, yes) => { $(id).hidden = !yes }
const label = (id, value) => { $(id).textContent = value }
const pressed = (button, value) => button.setAttribute('aria-pressed', String(value))
const active = model => !!model && ['queued','running'].includes(model.state)
const pretty = n => new Intl.NumberFormat('en-US').format(n)
const size = n => n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.ceil(n / 1024) + ' kB'
function node(tag, value) {
  const el = document.createElement(tag)
  el.textContent = value
  return el
}
let viewer, rendererError, studio, mix, loadedKey='', current = null, health = null, jobs = [], sources = [], sourceUrls = []
let quality = 'fast', chosenEngine = '', requestIndex = 0, loaded = '', rigView = true
let noticeTimer, lastError, polling = false, historyKey = '', menuKey = '', frameKey = ''
let pendingExport = null, pendingCode = null, desired = readHash()
let launch=new URLSearchParams(location.search)
let settingUp=null

function notice(text) {
  label('notice', text); show('notice', true)
  clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => show('notice', false), 4300)
}
function warn(error) {
  label('error-text', error?.message || String(error)); show('error', true)
}
function handler(id, run) {
  $(id).addEventListener('click', event => {
    Promise.resolve().then(() => run(event)).catch(warn)
  })
}
function iconButton(id, text, glyph) {
  const button = $(id)
  button.title = text
  button.setAttribute('aria-label', text)
  button.querySelector('i').innerHTML = icon(glyph)
}
async function api(path, body) {
  const form = body instanceof FormData
  const headers = { 'X-Evani-Mesh': '1' }
  if (body && !form) headers['Content-Type'] = 'application/json'
  const response = await fetch('/api/' + path, { method: body ? 'POST' : 'GET', headers,
    body: form ? body : JSON.stringify(body), cache: 'no-store' })
  const data = await response.json()
  if (!response.ok) throw new Error(data.error || data.detail?.[0]?.msg || 'The request could not be completed.')
  return data
}
function readHash() { return new URLSearchParams(location.hash.slice(1)).get('model') }
const route = (id, action) => 'models/' + encodeURIComponent(id) + '/' + action
function select(model) {
  if (!model) return
  studio?.exitInspection()
  show('error', false)
  lastError = ''
  desired = model.id
  history.replaceState(null, '', '#model=' + encodeURIComponent(desired))
  rigView = true
  toggleMenu(false)
  if (matchMedia('(max-width:730px)').matches) window.scrollTo({top:0})
  display(model)
  renderHistory()
}
window.addEventListener('hashchange', () => {
  desired = readHash()
  select(jobs.find(m => m.id === desired))
})

function tab(mode) {
  for (const id of ['create', 'history']) {
    show(id, mode === id)
    pressed($(id + '-tab'), mode === id)
  }
}
handler('create-tab', () => tab('create'))
handler('standard-mode',()=>tab('create'))
handler('history-tab', () => tab('history'))
handler('dismiss', () => show('error', false))
function renderHistory() {
  const busy = jobs.filter(active).length
  show('active', busy > 0)
  label('active', busy)
  const key = JSON.stringify([current?.id, jobs.map(m => [m.id, m.state, m.task, Math.floor(100 * m.progress)])])
  if (key === historyKey) return
  historyKey = key
  const items = jobs.map(m => {
    const li = document.createElement('li')
    const button = document.createElement('button')
    button.setAttribute('aria-current', String(current?.id === m.id))
    button.title = m.name
    const src = m.urls.prepared || m.urls.input
    if (src) {
      const img = document.createElement('img')
      img.loading = 'lazy'; img.alt = ''; img.src = src
      button.append(img)
    } else {
      const i = document.createElement('i'); i.innerHTML = icon('box'); button.append(i)
    }
    const meta = document.createElement('span')
    const desc = active(m) ? m.stage + ' · ' + Math.floor(m.progress * 100) + '%'
      : m.state !== 'done' ? m.stage : m.source === 'sample' ? 'Sample' : (m.files.kit?'Mix & Match · ':m.files.rigged ? 'Animated · ' : 'GLB · ') + size(m.sizes.glb)
    meta.append(node('strong',m.name), node('small',desc))
    button.append(meta); button.onclick = () => select(jobs.find(job => job.id === m.id))
    li.append(button)
    return li
  })
  $('jobs').replaceChildren(...items)
}

function engineName() { return chosenEngine || health?.engine || '' }
function renderSystem(next) {
  health = next
  const engines = next.engines
  if (!(chosenEngine in engines)) chosenEngine = ''
  const engine = engineName()
  $('health').className = 'online'
  label('local', 'Local')
  label('backend', engines[engine] || 'Viewer')
  label('engine-status', engine ? 'Local engine' : 'Setup')
  show('setup-hint', !engine)
  if (!$('settings').open) {
    const opts = Object.keys(engines).map(k => new Option(
      k === 'gguf' ? 'TRELLIS.2 · ' + engines[k] + ' · ' + next.precision.toUpperCase() : 'EVANI.Mesh · ' + engines[k] + ' · Multi-view', k))
    if (!engine) opts.push(new Option('No engine installed', ''))
    $('select-engine').replaceChildren(...opts)
    $('select-engine').value = engine
    $('select-engine').disabled = opts.length < 2
    $('details').replaceChildren(...[
      ['Blender', next.blender ? 'Available' : 'Not found'],
      ['Joint detection', next.pose ? 'RTMPose + outline' : 'Outline'],
      ['Local library', next.library + (next.library === 1 ? ' clip' : ' clips')],
      ['Evani Mesh', next.version]
    ].map(([key, val]) => {
      const d = document.createElement('div')
      d.append(node('span',key),node('strong',val)); return d
    }))
  }
  show('install', !engine)
  show('views', sources.length && engine === 'existing')
}
for (const id of ['engine', 'health', 'preferences', 'setup']) handler(id, () => $('settings').showModal())
for (const d of document.querySelectorAll('dialog')) {
  for (const close of d.querySelectorAll('.close')) close.onclick = () => d.close()
  d.addEventListener('click', event => {
    if (event.target !== d) return
    const rect = d.getBoundingClientRect()
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) d.close()
  })
}
$('select-engine').onchange = e => {
  chosenEngine = e.target.value
  if (chosenEngine !== 'existing' && sources.length > 1) setSources(sources.slice(0, 1))
  renderSystem(health)
}

function setSources(files) {
  if (files.some(f => !['image/png','image/jpeg','image/webp'].includes(f.type) || f.size > 25*1024*1024)) {
    return warn('Choose PNG, JPG or WebP images up to 25 MiB each.')
  }
  if (files.length > 4) return warn('Choose up to four angles of a single subject.')
  if (files.length > 1 && engineName() !== 'existing') {
    if (!health?.engines.existing) return warn('Use one image at a time with the GGUF engine.')
    chosenEngine = 'existing'
    notice('Using the EVANI.Mesh multi-view engine.')
  }
  sourceUrls.forEach(u => URL.revokeObjectURL(u))
  sources = files
  sourceUrls = files.map(f => URL.createObjectURL(f))
  show('drop-prompt', !files.length)
  for (const id of ['image','file-name','clear']) show(id, !!files.length)
  $('image').removeAttribute('src')
  if (files.length) $('image').src = sourceUrls[0]
  $('drop').setAttribute('aria-label',files.length ? 'Replace source image' : 'Drop, paste or choose image')
  label('file-name',files[0]?.name || '')
  $('angles').replaceChildren(...sourceUrls.slice(1).map((src,i) => {
    const button = document.createElement('button')
    button.title = 'Remove angle ' + (i+2)
    const img = new Image(); img.src = src; img.alt = button.title
    button.append(img); button.onclick = () => setSources(sources.filter((_, n) => n !== i+1))
    return button
  }))
  show('views', files.length && engineName() === 'existing')
  show('add-view', files.length < 4)
  tab('create')
  studio?.input(false)
}
handler('clear', () => setSources([]))
handler('drop', () => $('source').click())
handler('add-view', () => $('extra').click())
handler('import', () => $('glb').click())
for (const id of ['source','extra','glb']) {
  $(id).onchange = e => {
    const files = Array.from(e.target.files)
    e.target.value = ''
    if (!files.length) return
    if (id === 'glb') ingest(files[0]).catch(warn)
    else setSources(id === 'extra' ? [...sources,...files] : files)
  }
}
window.addEventListener('dragover', e => { e.preventDefault(); document.body.classList.add('drag') })
window.addEventListener('dragleave', e => { if (!e.relatedTarget) document.body.classList.remove('drag') })
window.addEventListener('drop', e => {
  e.preventDefault(); document.body.classList.remove('drag')
  const files = Array.from(e.dataTransfer.files)
  if (!files.length) return
  if (files[0].name.toLowerCase().endsWith('.glb')) ingest(files[0]).catch(warn)
  else setSources(files)
})
window.addEventListener('paste', e => {
  if(document.querySelector('dialog[open]') || studio?.editor?.active)return
  const images = Array.from(e.clipboardData.files).filter(f => f.type.startsWith('image/'))
  if (images.length) { e.preventDefault(); setSources(images) }
})

function setQuality(q) {
  quality = q
  for (const b of $('quality').children) pressed(b, b.dataset.q === q)
}
for (const b of $('quality').children) b.onclick = () => setQuality(b.dataset.q)
handler('dice', () => { $('seed').value = crypto.getRandomValues(new Uint32Array(1))[0] % 2147483648 })
async function ingest(file) {
  if (file.size > 128*1024*1024) throw new Error('Choose a self-contained GLB under 128 MiB.')
  const body = new FormData()
  body.set('file',file)
  body.set('name',file.name.replace(/\.glb$/i,'').slice(0,80))
  $('import').disabled = true
  try { const model = await api('import',body); select(model); refresh() }
  finally { $('import').disabled = false }
}
handler('generate', async () => {
  if (!engineName()) return $('settings').showModal()
  if (!sources.length) return $('source').click()
  if (!$('seed').reportValidity() || !$('seed').value) return warn('Choose a seed from 0 to 2147483647.')
  const body = new FormData()
  body.append('file', sources[0])
  sources.slice(1).forEach(f => body.append('views', f))
  for (const [k,v] of Object.entries({quality, seed:$('seed').value, texture_size:$('texture').value,
    project:$('project').checked, engine:engineName()})) body.append(k,v)
  $('generate').disabled = true
  try { const model = await api('models',body); select(model); refresh() }
  finally { $('generate').disabled = false }
})
handler('cancel', async () => {
  if (!active(current)) return
  await api(route(current.id, 'cancel'), {})
  refresh()
})

function mode(name) {
  for (const b of $('shading').children) pressed(b,b.dataset.mode === name)
  viewer?.setMode(name)
}
for (const b of $('shading').children) b.onclick = () => mode(b.dataset.mode)
handler('fit',() => viewer?.frame())
handler('spin',() => { viewer.setAutoRotate(!viewer.autoRotate); pressed($('spin'),viewer.autoRotate) })
handler('grid',() => { viewer.grid.visible = !viewer.grid.visible; viewer.dirty = true; pressed($('grid'),viewer.grid.visible) })
function expand() {
  const on = document.body.classList.toggle('expanded')
  pressed($('expand'),on)
  iconButton('expand',on ? 'Exit expanded view' : 'Expand viewer',on ? 'fit' : 'expand')
  if (on) window.scrollTo({top:0})
}
handler('expand',expand)
window.addEventListener('keydown',e => {
  if (document.querySelector('dialog[open]') || studio?.editor?.active) return
  if (e.key === 'Escape') {
    if (!$('formats').hidden) toggleMenu(false)
    else if (document.body.classList.contains('expanded')) expand()
  } else if (e.key.toLowerCase() === 'f' && !e.ctrlKey && !e.metaKey && !/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) {
    viewer?.frame()
  }
})
function pause(on) {
  viewer?.pause(on)
  iconButton('toggle-play',on ? 'Play' : 'Pause',on ? 'play' : 'pause')
}
handler('toggle-play', () => pause(!!viewer.mixer?.timeScale))
handler('bones', () => {
  const next = $('bones').getAttribute('aria-pressed') !== 'true'
  pressed($('bones'),next); viewer.showSkeleton(next)
})
$('clips').onchange = e => viewer.play(e.target.value)
$('time').oninput = e => {
  pause(true)
  viewer.setTime(Number(e.target.value) * viewer.action.getClip().duration)
}
setInterval(() => {
  if (viewer?.action && viewer.mixer?.timeScale && !$('playback').hidden) {
    $('time').value = viewer.action.time / viewer.action.getClip().duration
  }
}, 80)
function changeRig() { rigView = !rigView; display(current) }
handler('still',changeRig)
handler('adjust-rig',()=>{
  if(loadedKey&&studio.editor)studio.editor.openRig(current)
  else notice('Wait for the model to load.')
})
handler('rig', async () => {
  if (current.files.rigged || current.files.edited) return changeRig()
  if (!health.blender) return $('settings').showModal()
  rigView = true
  const result=await api(route(current.id, 'rig'), {setup_only:true})
  settingUp=result.id
  select(result)
  refresh()
})
handler('manage-library',async () => {
  const library = await api('library')
  $('clip-list').replaceChildren(...library.clips.filter(c => c.rig === 'biped').map(c => {
    const l = document.createElement('label')
    const i = document.createElement('input')
    i.type = 'checkbox'; i.value = c.id; i.checked = !!current.files['clip'+c.id]
    l.append(i,node('span',c.name)); return l
  }))
  $('motion').showModal()
})
handler('apply-motion',async () => {
  const add = [], remove = []
  for (const box of $('clip-list').querySelectorAll('input')) {
    if (box.checked !== !!current.files['clip'+box.value]) (box.checked ? add : remove).push(Number(box.value))
  }
  $('motion').close()
  if (add.length || remove.length) select(await api(route(current.id, 'anims'),{add,remove}))
  refresh()
})

function toggleMenu(on) {
  show('formats',on)
  $('export').setAttribute('aria-expanded',String(on))
}
handler('export', () => toggleMenu($('formats').hidden))
document.addEventListener('click',e => { if (!e.target.closest('.exporter')) toggleMenu(false) })
function downloadLink(m,key,text) {
  const a = node('a',text)
  a.href = m.urls[key] + '?download=1'
  a.setAttribute('download','')
  a.onclick = () => toggleMenu(false)
  return a
}
function formats(m) {
  const key = JSON.stringify([m.id,m.revision,m.sizes,health.blender])
  if (menuKey === key) return
  menuKey = key
  const items = []
  const add = (file, title, action=file) => {
    const ready = !!m.urls[file]
    const btn = ready ? downloadLink(m,file,title) : node('button',title)
    const needsBlender = action !== 'obj' && !health.blender
    btn.append(node('small', ready ? size(m.sizes[file]) : needsBlender ? 'Blender needed' : 'Create'))
    if (!ready) {
      btn.onclick = async () => {
        try {
          toggleMenu(false)
          if (needsBlender) return $('settings').showModal()
          pendingExport = {id:m.id,key:file}
          display(await api(route(m.id,'export'),{format:action}))
          refresh()
        } catch (e) { pendingExport = null; warn(e) }
      }
    }
    items.push(btn)
  }
  add('glb','GLB')
  add('obj','OBJ + textures (.zip)')
  add('fbx','FBX')
  if (m.files.rigged || m.files.edited || m.result.import?.animations?.length) {
    if (m.active_glb!=='glb') add(m.active_glb,'Animated GLB')
    if(m.files.edited && m.files.rigged) add('rigged','Original rig')
    add(m.files.riglib ? 'riglibfbx' : m.files.edited ? 'editfbx' : 'rigfbx','Animated FBX','rigfbx')
  }
  if (m.files.rigjoints) add('rigjoints','Joint preview')
  for(const [name,file] of Object.entries(m.result.scenes||{})) if(m.urls[file])add(file,name+' · scene')
  if (m.files.ply) add('ply','PLY')
  if (m.files.base) add('base','Original texture')
  for (const t of ['low','standard','high']) if (m.files['code_'+t]) add('code_'+t,'HTML · '+t)
  $('formats').replaceChildren(...items)
}
function codePreview() {
  const tier = $('tier').value
  const url = current.urls['code_'+tier]
  show('save-code',!!url)
  label('convert-go',url ? 'Apply seed' : 'Convert')
  if (!url) { $('preview-host').replaceChildren(); frameKey = ''; return }
  const seed = current.result.code?.[tier]?.seed ?? 0
  $('variant').value = seed
  const key = url + '?variant=' + seed
  if (frameKey !== key) {
    const preview = document.createElement('iframe')
    preview.title = 'Offline model preview'
    preview.id = 'preview'
    preview.setAttribute('sandbox','allow-scripts')
    preview.src = key
    $('preview-host').replaceChildren(preview)
    frameKey = key
  }
  $('save-code').href = url + '?download=1'
  $('save-code').setAttribute('download','')
}
handler('code',() => {
  $('tier').value = current.result.code?.last || 'standard'
  $('variant').value = 0
  $('convert').showModal()
  codePreview()
})
$('tier').onchange = codePreview
$('convert').onclose = () => { $('preview-host').replaceChildren(); frameKey = '' }
handler('convert-go',async () => {
  if (!$('variant').reportValidity()) return
  $('convert-go').disabled = true
  try {
    const tier = $('tier').value
    const result = await api(route(current.id,'code'),{tier,seed:Number($('variant').value)})
    if (active(result)) { pendingCode = current.id; $('convert').close() }
    display(result)
    if (!active(result)) codePreview()
    refresh()
  } catch (e) { $('convert').close(); warn(e) }
  finally { $('convert-go').disabled = false }
})

function setStats(stats) {
  $('stats').replaceChildren()
  if (!stats) return
  const counts = ['Verts: '+pretty(stats.vertices),'Tris: '+pretty(stats.triangles)]
  if (stats.clips?.length) counts.push('Clips: '+stats.clips.length)
  else if (stats.textured) counts.push('PBR')
  $('stats').append(...counts.map(t => node('span',t)))
}
async function loadModel(m,key) {
  const index = ++requestIndex
  loadedKey=''
  show('playback',false)
  setStats()
  if (!viewer) {
    loadedKey=key
    const details = m?.result?.import || m?.result?.generate?.glb
    if (details) setStats(details)
    show('fallback',!!rendererError && !active(m))
    return
  }
  if (!key) { viewer.clear(); show('loading',false); return }
  show('loading',true)
  try {
    const res = await fetch(m.urls[key]+'?revision='+m.revision,{cache:'no-store'})
    if (!res.ok) throw new Error('Unable to load the GLB.')
    const buffer = await res.arrayBuffer()
    if (index !== requestIndex) return
    const stats = await viewer.loadArrayBuffer(buffer,() => index === requestIndex)
    if (!stats || index !== requestIndex) return
    loadedKey=key
    setStats(stats)
    show('playback',!!stats.clips.length)
    if (stats.clips.length) {
      $('clips').replaceChildren(...stats.clips.map(c => new Option(c,c)))
      const desiredClip=launch?.get('clip')||m.result.latest_edit?.details?.name
      const chosen=stats.clips.includes(desiredClip)?desiredClip:stats.clips[0]
      $('clips').value=chosen
      viewer.play(chosen)
      pause(matchMedia('(prefers-reduced-motion: reduce)').matches)
      pressed($('bones'),false)
      show('manage-library',!!m.files.riglib && health.library>0)
      show('still',key!=='glb')
    }
    if(settingUp===m.id&&stats.clips&&viewer.skins===1){
      settingUp=null
      $('adjust-rig').click()
    }
    if(launch){
      const view=launch.get('view'),clip=launch.get('clip'),kit=launch.get('kit')
      launch=null
      if(view||clip)history.replaceState(null,'',location.pathname+location.hash)
      if(clip&&!stats.clips.includes(clip))return warn('That clip is unavailable on this model.')
      if(view==='mix')mix?.open(['everyday','streetwear'].includes(kit)?kit:(m.files.kit||m.id!=='scout'?m.id:'everyday'))
      if(view==='rig')$('adjust-rig').click()
      if(view==='templates'||view==='motion'){
        if(viewer.skins!==1)return warn('Choose a rigged character to open '+(view==='templates'?'Templates.':'the motion editor.'))
        if(view==='templates')$('library').click()
        else $('edit').click()
      }
    }
  } catch (e) {
    if (index === requestIndex) { viewer.clear(); warn(e) }
  } finally { if (index === requestIndex) show('loading',false) }
}
function display(m) {
  if(studio?.editor?.active)return
  if (current?.id===m?.id && m && current?.revision>m.revision)return
  current = m
  const ready = !!m?.urls.glb
  const busy = active(m)
  const key = ready ? rigView ? (m.active_glb||'glb') : 'glb' : ''
  label('title',m?.name || 'Evani Mesh')
  const kind = m?.files?.kit?'Mix & Match':m?.source === 'sample' ? 'Sample' : m?.source === 'import' ? 'Imported' : m?.settings.quality || ''
  show('kind',!!kind)
  label('kind',kind)
  show('progress',busy)
  show('empty',!busy && !ready && !rendererError)
  show('fallback',!!rendererError && !busy)
  show('shading',ready && !!viewer)
  show('viewer-tools',ready && !!viewer)
  for (const id of ['rig','code','export','edit','library','analyze','adjust-rig']) $(id).disabled = busy || !ready
  if(!ready)$('rig').querySelector('span').textContent='Set up rig'
  const editable=ready && (key!=='glb' || m.result.import?.skins>0)
  show('versions',ready)
  if(ready) {
    label('model-size',size(m.sizes[key]))
    $('versions').disabled=busy
    $('versions').title=pretty(m.sizes[key])+' bytes · Download versions'
  }
  show('edit',!!editable && !!viewer)
  show('adjust-rig',!!editable&&!!viewer)
  show('library',!!editable && !!viewer && m.result.rig?.kind!=='quadruped')
  show('rig',!editable)
  if (busy) {
    label('stage-name', m.state === 'queued' && m.queue_position > 1 ? 'Queued · ' + m.queue_position : m.stage)
    label('percent',Math.floor(m.progress * 100)+'%')
    $('bar').value = m.progress
    const url = m.urls.input
    show('progress-image',m.task === 'generate' && !!url)
    if (url && $('progress-image').getAttribute('src') !== url) $('progress-image').src = url
    show('cancel',m.state === 'queued' || ['generate','code'].includes(m.task))
    toggleMenu(false)
  }
  if (ready) {
    formats(m)
    const text = m.files.rigged||m.files.edited ? key === 'glb' ? 'Show rig' : 'Show original' : 'Set up rig'
    $('rig').querySelector('span').textContent = text
    $('rig').title = text
    $('code').title = 'Convert to code'
  }
  const token = key ? m.urls[key] + (key === 'riglib' || key==='edited' ? ':'+m.revision : '') : ''
  if (loaded !== token) { loaded = token; loadModel(m,key) }
  if (m?.error && lastError !== m.id + m.finished) {
    lastError = m.id + m.finished
    warn(m.error)
  }
  if (!busy && m && pendingExport?.id === m.id) {
    if (m.urls[pendingExport.key]) { toggleMenu(true); notice('Export ready. Choose the file to download.') }
    pendingExport = null
  }
  if (!busy && m && pendingCode === m.id) {
    pendingCode = null
    if (m.state === 'done') { $('convert').showModal(); codePreview() }
  }
}

async function refresh() {
  if (polling) return
  polling = true
  try {
    const [healthData,models] = await Promise.all([api('health'),api('models')])
    renderSystem(healthData)
    jobs = models
    await studio?.tick()
    const model = jobs.find(m => m.id === desired) || jobs.find(m => m.id === current?.id) || jobs[0] || null
    if (model) desired = model.id
    display(model)
    renderHistory()
  } catch (error) {
    $('health').className = 'offline'
    label('local','Offline'); label('backend','')
    if (!health) warn(error)
  } finally { polling = false }
}
async function loop() {
  await refresh()
  setTimeout(loop, jobs.some(active) ? 850 : document.hidden ? 10000 : 4000)
}
try { viewer = new Viewer($('viewport')) }
catch (error) { rendererError = error; show('fallback',true) }
studio=new Studio({viewer,api,model:()=>current,loaded:()=>loadedKey,health:()=>health,notice,warn,images:setSources,
  pause,mode,engine:engineName,showModel:select,
  settings:()=>({quality,texture_size:Number($('texture').value),seed:Number($('seed').value),
    engine:engineName()||'auto',project:$('project').checked})})
if(viewer)new TemplateLibrary(studio)
if(viewer)mix=new MixStudio({api,studio,viewer,jobs:()=>jobs,model:()=>current,select,refresh,notice,warn})
document.addEventListener('visibilitychange',() => { if (!document.hidden) refresh() })
loop()
