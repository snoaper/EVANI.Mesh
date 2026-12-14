import { Viewer } from './viewer.js'
import { icon } from './icons.js'

const $=id=>document.getElementById(id)
const show=(id,on)=>{$(id).hidden=!on}
const press=(el,on)=>el.setAttribute('aria-pressed',String(on))
const copy=x=>structuredClone(x)
const bytes=n=>n>1048576?(n/1048576).toFixed(1)+' MB':Math.ceil(n/1024)+' kB'
function element(tag,cls,text=null){
  const n=document.createElement(tag)
  n.className=cls
  if(text!==null)n.textContent=text
  return n
}
function button(name,glyph,cls='icon'){
  const b=element('button',cls)
  b.setAttribute('aria-label',name)
  b.title=name
  b.type='button'
  if(glyph)b.innerHTML='<i>'+icon(glyph)+'</i>'
  return b
}
function select(label,values,selected){
  const el=document.createElement('select')
  el.setAttribute('aria-label',label)
  el.replaceChildren(...values.map(v=>new Option(v,v)))
  el.value=selected
  return el
}

export function installTheme(){
  const controls=document.querySelectorAll('.theme-switch')
  const sync=dark=>{
    document.documentElement.dataset.theme=dark?'dark':'light'
    document.querySelector('meta[name=theme-color]').content=dark?'#17112a':'#fff4d6'
    for(const el of controls){
      el.textContent=dark?'Light':'Dark'
      el.setAttribute('aria-label','Switch to '+(dark?'light':'dark')+' theme')
    }
  }
  let dark=false
  try{dark=localStorage.getItem('evani.mesh.theme')==='dark'}catch{}
  sync(dark)
  for(const el of controls)el.onclick=()=>{
    const dark=document.documentElement.dataset.theme!=='dark'
    sync(dark)
    try{localStorage.setItem('evani.mesh.theme',dark?'dark':'light')}catch{}
  }
}

export class MixStudio{
  constructor(options){
    Object.assign(this,options)
    this.dialog=$('mix-studio')
    this.epoch=0
    this.renderId=0
    this.lineupId=0
    this.extraJobs=new Map()
    this.drafts=new Map()
    this.undoStack=[];this.redoStack=[]
    this.queue=Promise.resolve()
    const bind=(id,fn)=>{$(id).onclick=()=>Promise.resolve().then(fn).catch(e=>this.status(e.message))}
    bind('mix-mode',()=>this.open())
    bind('return-standard',()=>this.dialog.close())
    bind('mix-active',()=>this.tab('parts'))
    bind('mix-undo',()=>this.history(false))
    bind('mix-redo',()=>this.history(true))
    bind('mix-fit',()=>this.v?.frame())
    bind('mix-turn',()=>{this.v.setAutoRotate(!this.v.autoRotate);press($('mix-turn'),this.v.autoRotate)})
    bind('mix-play',()=>this.play(!this.playing))
    $('mix-clip').onchange=()=>{
      if(!$('mix-clip').value){this.play(false);this.v.mixer?.stopAllAction();this.v.action=null;this.v.dirty=true}
      else{this.v.play($('mix-clip').value);this.play(true)}
    }
    bind('choose-parts',()=>this.tab('parts'))
    bind('choose-colors',()=>this.tab('colors'))
    bind('shuffle-mix',()=>this.shuffle())
    bind('new-lineup',()=>this.lineUp(true))
    bind('mix-import',()=>$('mix-import-file').click())
    bind('part-import',()=>$('part-file').click())
    $('mix-import-file').onchange=()=>this.import('mix-import-file')
    bind('load-recipe',()=>$('recipe-file').click())
    $('recipe-file').onchange=()=>this.loadRecipes().catch(e=>this.status(e.message))
    $('part-file').onchange=()=>this.import('part-file')
    $('mix-source').onchange=()=>this.load($('mix-source').value).catch(e=>this.status(e.message))
    $('mix-vary').onchange=()=>this.lineUp()
    $('mix-seed').onchange=()=>{this.seedEntered=true;this.lineUp()}
    bind('save-mix',()=>this.saveDialog('save'))
    bind('mix-export',()=>this.saveDialog('glb'))
    bind('batch-mix',()=>this.saveDialog('variations'))
    bind('mix-confirm',()=>this.save())
    $('mix-file').onchange=()=>this.saveControls()
    $('mix-amount').oninput=()=>this.description()
    bind('edit-groups',()=>this.groups())
    bind('apply-groups',()=>this.updateGroups())
    bind('add-piece',()=>this.pieceDialog())
    bind('test-piece',()=>this.addPiece(true))
    $('piece-slot').oninput=()=>this.pieceOptions()
    $('piece-fit').onchange=()=>this.pieceOptions()
    $('piece-source').onchange=()=>this.pieceSource()
    $('piece-form').onsubmit=event=>{event.preventDefault();this.addPiece(false)}
    $('mix-piece').onclose=()=>{if(this.dialog.open&&this.previewPiece){this.previewPiece=false;this.render()}}
    this.dialog.onclose=()=>this.close()
    this.dialog.addEventListener('keydown',e=>{
      if(e.target.matches('input,select,textarea'))return
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'){
        e.preventDefault();this.history(e.shiftKey)
      }
    })
  }
  status(text=''){
    show('mix-status',!!text)
    $('mix-status').textContent=text
  }
  sources(selected){
    const files=new Map(this.jobs().filter(m=>m.state==='done'&&m.urls?.glb).map(m=>[m.id,m]))
    for(const [id,m] of this.extraJobs)if(!files.has(id))files.set(id,m)
    const selection=$('mix-source')
    selection.replaceChildren(new Option('Everyday · realistic','everyday'),new Option('Streetwear · stylized','streetwear'))
    for(const m of files.values())selection.add(new Option(m.name+(m.files.kit?' · kit':''),m.id))
    if([...selection.options].some(o=>o.value===selected))selection.value=selected
    return files
  }
  async open(requested){
    if(this.dialog.open)return
    const model=this.model()
    this.wasPlaying=!!this.viewer.mixer?.timeScale
    this.viewer.pause(true)
    this.dialog.showModal()
    try{
      this.v=new Viewer($('mix-viewport'))
      this.v.mixFit=.79
      this.v.mixStage=true
      this.v.grid.visible=false
      this.playing=!matchMedia('(prefers-reduced-motion: reduce)').matches
      this.source=null
      this.tab('parts')
      this.sources(requested||(model?.files.kit?model.id:'everyday'))
      await this.load($('mix-source').value)
    }catch(e){this.status(e.message)}
  }
  remember(){
    if(this.source&&this.recipe)this.drafts.set(this.source,{recipe:copy(this.recipe),groups:copy(this.rules||[]),revision:this.info.revision})
  }
  close(){
    this.remember()
    this.epoch++;this.renderId++;this.lineupId++
    this.v?.dispose();this.v=null
    this.thumbs?.dispose();this.thumbs=null
    $('mix-looks').replaceChildren()
    this.viewer.pause(this.wasPlaying)
    this.viewer.dirty=true
  }
  async load(source,rules=null){
    this.remember()
    const token=++this.epoch
    this.status('Opening kit…')
    this.renderId++;this.lineupId++
    this.busy(true)
    try{
      const data=await this.api('mix/info',{source,groups:rules||[]})
      if(token!==this.epoch)return
      const draft=this.drafts.get(source)
      const resume=!rules&&draft?.revision===data.revision
      const info=resume&&draft.groups.length?await this.api('mix/info',{source,groups:draft.groups}):data
      if(token!==this.epoch)return
      this.info=info
      this.source=source
      show('recipe-choice',false)
      this.rules=rules|| (resume?draft.groups:[])
      this.recipe=resume?copy(draft.recipe):{colors:info.colors,parts:info.parts,locks:info.locks,seed:info.seed}
      this.recipe=copy(this.recipe)
      this.undoStack=[];this.redoStack=[]
      this.seedEntered=false
      this.setControls()
      this.tab('parts')
      $('mix-title').textContent=info.name
      $('mix-seed').value=this.recipe.seed
      $('mix-source').value=source
      await this.render(true)
      if(token===this.epoch)this.lineUp()
    }finally{if(token===this.epoch)this.busy(false)}
  }
  tab(name){
    this.mode=name
    for(const type of ['parts','colors']){
      press($('choose-'+type),name===type)
      show('mix-'+type,type===name)
    }
    $('mix-scroll').scrollTop=0
  }
  busy(on){
    for(const id of ['save-mix','mix-export','batch-mix','shuffle-mix','add-piece','edit-groups'])$(id).disabled=on
    if(!on&&this.info?.nodes.length<2)$('edit-groups').disabled=true
  }
  data(extra={}){
    return {source:this.source,revision:this.info.revision,groups:this.rules,...this.recipe,...extra}
  }
  async import(input){
    const el=$(input),file=el.files?.[0]
    el.value=''
    if(!file)return
    const form=new FormData()
    form.set('file',file)
    try{
      const model=await this.api('import',form)
      this.extraJobs.set(model.id,model)
      if(input==='part-file'){
        const source=$('piece-source')
        source.add(new Option(model.name,model.id))
        source.value=model.id;this.pieceSource()
      }else{
        this.sources(model.id);await this.load(model.id)
      }
    }catch(e){
      if(input==='part-file')this.pieceError(e.message)
      else this.status(e.message)
    }
  }
  snapshot(){
    this.undoStack.push(copy(this.recipe))
    if(this.undoStack.length>60)this.undoStack.shift()
    this.redoStack=[]
  }
  change(fn,refresh=true){
    this.snapshot();fn(this.recipe)
    this.setControls()
    if(refresh)this.render()
    else this.lineUp()
  }
  history(redo){
    const from=redo?this.redoStack:this.undoStack,to=redo?this.undoStack:this.redoStack
    if(!from.length)return
    to.push(copy(this.recipe))
    this.recipe=from.pop()
    $('mix-seed').value=this.recipe.seed
    this.setControls();this.render();this.lineUp()
  }
  isLocked(group){
    return this.recipe.locks.includes(group)
  }
  optionsCount(){
    return this.info.slots.reduce((amount,s)=>amount*(this.isLocked(s.name)?1:s.choices.length),1)
  }
  lockButton(name){
    const locked=this.isLocked(name)
    const el=button((locked?'Unlock ':'Lock ')+name,locked?'lock':'unlock','mini-lock icon')
    press(el,locked)
    el.onclick=()=>this.change(r=>{r.locks=locked?r.locks.filter(k=>k!==name):[...r.locks,name]},false)
    return el
  }
  setControls(){
    const {info,recipe}=this
    const parts=$('mix-parts'),colors=$('mix-colors')
    const scroll=$('mix-scroll').scrollTop
    parts.replaceChildren();colors.replaceChildren()
    if(!info.slots.length){
      const p=element('p','no-parts',info.nodes.length===1?
        'This model is one mesh. Tint it in Colors, or attach a separate part to make a new group.':
        'This model has separate meshes. Choose Group meshes to mark the parts you want to swap.')
      parts.append(p)
    }
    const upload=button('Import a kit or base GLB','folder','outline small-import')
    upload.append('Import GLB')
    upload.onclick=()=>$('mix-import-file').click()
    parts.append(upload)
    for(const slot of info.slots){
      const name=slot.name,row=element('div','part-row')
      const head=element('div','part-label')
      head.append(element('strong','',name))
      for(const field of slot.colors){
        const chip=button('Edit '+field+' color',null,'tiny-swatch')
        chip.style.backgroundColor=recipe.colors[field]==='#ffffff'&&slot.samples?.[recipe.parts[name]]?
          slot.samples[recipe.parts[name]]:recipe.colors[field]
        chip.onclick=()=>{this.tab('colors');this.colorEntries.get(field)?.scrollIntoView({block:'nearest'})}
        head.append(chip)
      }
      head.append(this.lockButton(name))
      const pick=select(name,slot.choices,recipe.parts[name])
      const controls=element('div','part-step')
      const prev=button('Previous '+name,'left'),next=button('Next '+name,'right')
      const set=value=>this.change(r=>{r.parts[name]=value})
      prev.onclick=()=>set(slot.choices[(pick.selectedIndex+slot.choices.length-1)%slot.choices.length])
      next.onclick=()=>set(slot.choices[(pick.selectedIndex+1)%slot.choices.length])
      prev.disabled=next.disabled=slot.choices.length<2
      pick.onchange=()=>set(pick.value)
      controls.append(prev,pick,next)
      row.append(head,controls)
      parts.append(row)
    }
    this.colorEntries=new Map()
    if(info.fabric)colors.append(element('p','no-parts','White restores the original fabric. Pick another shade to keep the weave and change the dye.'))
    for(const [name,swatches] of Object.entries(info.palettes)){
      const row=element('div','color-row'),head=element('div','part-label')
      const current=recipe.colors[name]
      const input=element('input','custom-color')
      input.type='color';input.value=current;input.setAttribute('aria-label',name+' custom color')
      input.onchange=()=>this.change(r=>{r.colors[name]=input.value})
      head.append(element('strong','',name),element('code','',current),input,this.lockButton(name))
      const set=element('div','swatches')
      for(const c of swatches){
        const b=button(name+' '+c,null,'color-choice')
        b.style.backgroundColor=c
        press(b,current.toLowerCase()===c.toLowerCase())
        b.onclick=()=>this.change(r=>{r.colors[name]=c})
        set.append(b)
      }
      row.append(head,set);colors.append(row)
      this.colorEntries.set(name,row)
    }
    if(!this.colorEntries.size)colors.append(element('p','no-parts','This kit has no editable colors.'))
    $('mix-scroll').scrollTop=scroll
    $('mix-count').textContent=info.slots.length?this.optionsCount().toLocaleString('en-US')+' combinations':'Material colors'
    $('mix-undo').disabled=!this.undoStack.length
    $('mix-redo').disabled=!this.redoStack.length
    $('edit-groups').disabled=info.nodes.length<2
  }
  async glb(body){
    const r=await fetch('/api/mix/preview',{method:'POST',headers:{'X-Evani-Mesh':'1','Content-Type':'application/json'},body:JSON.stringify(body)})
    if(!r.ok){
      const e=await r.json()
      throw new Error(e.error||e.detail?.[0]?.msg||'This part could not be fitted.')
    }
    return r.arrayBuffer()
  }
  async render(reset=false,body=this.data()){
    const n=++this.renderId,v=this.v
    if(!v)return
    const valid=()=>this.dialog.open&&n===this.renderId&&this.v===v
    this.status()
    try{
      const data=await this.glb(body)
      if(!valid())return
      const before=!reset&&v.root?{name:v.action?.getClip()?.name,time:v.action?.time||0,
        eye:v.camera.position.clone(),aim:v.controls.target.clone(),turn:v.root.rotation.y}:null
      const stats=await v.loadArrayBuffer(data,valid)
      if(!stats||!valid())return
      v.grid.visible=false
      v.shade.visible=true
      $('mix-meta').textContent=bytes(data.byteLength)+' · '+stats.triangles.toLocaleString('en-US')+' tris'
      const names=stats.clips
      const name=before?before.name:names[0]
      const clip=$('mix-clip')
      clip.replaceChildren(...names.map(c=>new Option(c,c)),new Option('Rest pose',''))
      clip.value=names.includes(name)?name:''
      if(clip.value){
        v.pause(true);v.play(clip.value)
        if(before)v.setTime(before.time)
      }
      show('mix-clip',names.length)
      show('mix-play',names.length)
      this.play(this.playing&&!!clip.value)
      if(before){
        v.camera.position.copy(before.eye);v.controls.target.copy(before.aim);v.controls.update()
        v.root.rotation.y=before.turn
      }
      press($('mix-turn'),v.autoRotate)
      v.dirty=true
      return stats
    }catch(e){if(valid())this.status(e.message)}
  }
  play(value){
    this.playing=!!value
    this.v?.pause(!value)
    const b=$('mix-play')
    b.setAttribute('aria-label',value?'Pause look':'Play look')
    b.querySelector('i').innerHTML=icon(value?'pause':'play')
    if(value&&!this.v.action&&this.v.clips[0]){
      $('mix-clip').value=this.v.clips[0].name
      this.v.play(this.v.clips[0].name)
    }
  }
  seed(advance=false){
    let value=Math.max(0,Math.min(2147483647,Math.round(Number($('mix-seed').value)||0)))
    if(advance)value=(value+1)%2147483648
    $('mix-seed').value=value
    return value
  }
  async loadRecipes(){
    const file=$('recipe-file').files?.[0]
    $('recipe-file').value=''
    if(!file)return
    if(file.size>2*1024*1024)throw new Error('Choose a recipe list smaller than 2 MB.')
    const doc=JSON.parse(await file.text())
    if(doc.format!=='Evani Mesh looks'||doc.version!==1||!Array.isArray(doc.looks)||!doc.looks.length||doc.looks.length>125)
      throw new Error('Choose an Evani Mesh recipes.json file.')
    const plans=doc.looks.map(item=>{
      const {parts,colors,locks,seed}=item
      if(!parts||!colors||!Array.isArray(locks)||!Number.isInteger(seed)||seed<0||seed>2147483647||
        this.info.slots.some(s=>!s.choices.includes(parts[s.name]))||
        Object.keys(parts).length!==this.info.slots.length||
        Object.keys(colors).length!==Object.keys(this.info.palettes).length||
        Object.keys(this.info.palettes).some(k=>!/^#[0-9a-f]{6}$/i.test(colors[k]))||
        locks.some(k=>!Object.hasOwn(colors,k)&&!Object.hasOwn(parts,k)))
          throw new Error('Open the matching kit before applying these recipes.')
      return {parts,colors,locks,seed}
    })
    const choice=$('recipe-choice')
    choice.replaceChildren(...plans.map((p,i)=>new Option('Look '+(i+1)+' of '+plans.length,i)))
    choice.onchange=()=>this.use(plans[Number(choice.value)])
    show('recipe-choice',plans.length>1)
    this.use(plans[0])
  }
  async shuffle(){
    const n=this.epoch
    const body=this.data({seed:this.seed(!this.seedEntered),shuffle:true,vary_colors:$('mix-vary').checked})
    this.seedEntered=false
    const result=await this.api('mix/plan',body)
    if(n===this.epoch)this.use(result.looks[0])
  }
  use(look){
    this.snapshot()
    this.recipe=copy(look)
    $('mix-seed').value=look.seed
    this.setControls();this.render()
  }
  async lineUp(advance=false){
    const n=++this.lineupId
    const active=()=>n===this.lineupId&&this.dialog.open
    const list=$('mix-looks')
    const colorful=$('mix-vary').checked
    const count=Math.max(1,Math.min(5,this.optionsCount()))
    const seed=this.seed(advance)
    const body=this.data({seed,count,shuffle:true,vary_colors:colorful})
    list.replaceChildren()
    try{
      let plans=(await this.api('mix/plan',body)).looks
      if(count===1&&colorful){
        try{plans=(await this.api('mix/plan',{...body,count:5})).looks}catch{}
      }
      if(!active())return
      if(!this.thumbs){
        this.thumbs=new Viewer($('look-stage'))
        this.thumbs.mixFit=.9
        this.thumbs.renderer.setAnimationLoop(null)
        this.thumbs.renderer.setPixelRatio(1)
      }
      for(const [i,plan] of plans.entries()){
        const card=button('Choose look '+(i+1),null,'mix-card')
        card.title=Object.values(plan.parts).join(' · ')||'Color variation'
        card.append(element('span','spinner'))
        card.onclick=()=>this.use(plan)
        list.append(card)
        const data=this.data(plan)
        this.queue=this.queue.then(async()=>{
          if(!active())return
          const v=this.thumbs
          const glb=await this.glb(data)
          if(!active())return
          const stats=await v.loadArrayBuffer(glb,active)
          if(!active()||!stats)return
          v.grid.visible=false
          if(stats.clips.length){v.pause(true);v.play(stats.clips[0]);v.setTime(.1)}
          v.renderer.render(v.scene,v.camera)
          const canvas=element('canvas','')
          canvas.width=180;canvas.height=210
          canvas.getContext('2d').drawImage(v.renderer.domElement,0,0,180,210)
          card.replaceChildren(canvas)
        }).catch(e=>{if(active()){card.textContent='Look '+(i+1);card.title=e.message}})
      }
    }catch(e){if(active())this.status(e.message)}
  }
  saveDialog(mode){
    this.download=mode!=='save'
    $('mix-name').value=this.info.name+(mode==='variations'?' set':' look')
    $('mix-file').value=this.download?mode:'glb'
    $('mix-amount').value=Math.max(2,Math.min(50,this.optionsCount()))
    $('mix-save-title').textContent=this.download?'Download':'Save look'
    show('mix-file-label',this.download)
    this.saveControls()
    $('mix-save').showModal()
  }
  saveControls(){
    show('mix-result',false);show('mix-save-state',false)
    show('mix-amount-label',$('mix-file').value==='variations')
    $('mix-confirm').textContent=this.download?'Build and download':'Save and open'
    this.description()
  }
  description(){
    const count=Number($('mix-amount').value)
    const file=$('mix-file').value
    $('mix-desc').textContent=!this.download?'Your new look and editable kit will be saved in History. The original model stays available.':{
      glb:'One ready-to-use GLB with the visible parts and animations.',
      kit:'One GLB with all alternatives. Import it in Evani Mesh to keep mixing.',
      recipes:'The current choices, colors, locks and seed as JSON.',
      variations:count+' unique GLBs and a recipe list. Locked pieces and colors stay fixed. Up to 125 looks and 1 GB per batch.'
    }[file]
  }
  async save(){
    const batch=$('mix-file').value==='variations'
    if(!$('mix-name').reportValidity()||(batch&&!$('mix-amount').reportValidity()))return
    const body=this.data({name:$('mix-name').value.trim(),seed:this.seed(),
      count:batch?Number($('mix-amount').value):1,vary_colors:$('mix-vary').checked})
    const dest=$('mix-file').value
    const download=this.download
    const status=$('mix-save-state')
    $('mix-confirm').disabled=true
    show('mix-save-state',true);show('mix-result',false)
    status.textContent=batch?'Packing the selected looks…':'Saving your selection…'
    try{
      const result=await this.api('mix',body)
      this.extraJobs.set(result.id,result)
      if(download){
        const link=$('mix-result')
        link.href=result.urls[dest]+'?download=1'
        link.textContent='Download again · '+bytes(result.sizes[dest])
        status.textContent='Ready. Also saved in History.'
        show('mix-result',true);link.click()
        this.sources(this.source)
        await this.refresh()
      }else{
        $('mix-save').close()
        this.dialog.close()
        this.select(result);this.notice('Saved '+result.name+' and its editable kit.')
        await this.refresh()
      }
    }catch(e){status.textContent=e.message}
    finally{$('mix-confirm').disabled=false}
  }
  groups(){
    $('mix-assign').replaceChildren()
    for(const entry of this.info.nodes){
      const row=element('div','assignment')
      row.dataset.node=entry.node
      row.append(element('strong','',entry.name))
      for(const [field,title] of [['slot','Group'],['choice','Option']]){
        const input=element('input',field)
        input.value=entry[field]||''
        input.placeholder=field==='slot'?'Always visible':title
        input.setAttribute('aria-label',entry.name+' '+title)
        input.maxLength=64
        row.append(input)
      }
      $('mix-assign').append(row)
    }
    show('assign-error',false)
    $('mix-groups').showModal()
  }
  async updateGroups(){
    try{
      const rules=[...$('mix-assign').children].map(el=>{
        const slot=el.querySelector('.slot').value.trim(),choice=el.querySelector('.choice').value.trim()
        if(slot&&!choice)throw new Error('Name each option before applying groups.')
        return {node:Number(el.dataset.node),...slot?{slot,choice}:{}}
      })
      const info=await this.api('mix/info',{source:this.source,groups:rules,revision:this.info.revision})
      const recipe={parts:info.parts,colors:info.colors,locks:info.locks,seed:this.seed()}
      await this.glb({...recipe,source:this.source,groups:rules,revision:this.info.revision})
      $('mix-groups').close()
      await this.load(this.source,rules)
    }catch(e){$('assign-error').textContent=e.message;show('assign-error',true)}
  }
  pieceDialog(){
    const files=this.sources(this.source)
    const picker=$('piece-source')
    picker.replaceChildren(new Option('Choose a model',''),...[...files.values()].filter(m=>m.id!==this.source).map(m=>new Option(m.name,m.id)))
    $('piece-groups').replaceChildren(...this.info.slots.map(s=>new Option(s.name,s.name)))
    $('piece-joint').replaceChildren(...this.info.joints.map(j=>new Option(j.name,String(j.node))))
    const head=this.info.joints.find(j=>j.name.toLowerCase().endsWith('head'))
    if(head)$('piece-joint').value=String(head.node)
    $('piece-slot').value='Accessories'
    $('piece-fit').value='anchor'
    $('piece-name').value=''
    $('piece-size').value=18;$('piece-scale').value=100
    const coords=$('piece-coordinates')
    coords.replaceChildren()
    for(const [kind,text] of [['offset','Move (% of height)'],['rotation','Rotate (degrees)']]){
      const group=element('fieldset','')
      group.append(element('legend','',text))
      for(const axis of ['X','Y','Z']){
        const field=element('label','',axis)
        const input=element('input',kind)
        input.type='number';input.step='any';input.value=0
        input.setAttribute('aria-label',kind+' '+axis)
        field.append(input);group.append(field)
      }
      coords.append(group)
    }
    this.pieceOptions()
    this.previewPiece=false
    show('piece-error',false);show('piece-sample',false)
    $('mix-piece').showModal()
  }
  pieceSource(){
    const option=$('piece-source').selectedOptions[0]
    if(option?.value)$('piece-name').value=option.text.slice(0,64)
  }
  pieceOptions(){
    const fit=$('piece-fit').value,slot=$('piece-slot').value
    const group=this.info.slots.find(s=>s.name===slot)
    $('piece-fit').querySelector('[value=surface]').disabled=!this.info.joints.length
    show('piece-reference-label',fit==='surface')
    $('piece-reference').replaceChildren(...(group?.choices||[]).filter(s=>s!=='None').map(s=>new Option(s,s)))
    if(this.recipe.parts[slot]&&this.recipe.parts[slot]!=='None')$('piece-reference').value=this.recipe.parts[slot]
    show('piece-joint-label',fit!=='surface'&&this.info.joints.length)
    show('piece-size-label',fit==='anchor')
    $('fit-note').textContent={
      surface:'Fits the bounding box and copies nearby skin weights. Use a matching rest pose and check the seams in motion.',
      anchor:'Place the piece at a joint or the model center. Adjust the offset to position it.',
      authored:'Keep the original alignment. Skinned parts must match the base bind pose.'
    }[fit]
  }
  pieceError(text){
    $('piece-error').textContent=text
    show('piece-error',!!text)
  }
  async addPiece(preview){
    if(!$('piece-form').reportValidity())return
    const slot=$('piece-slot').value.trim(),choice=$('piece-name').value.trim()
    const coords=kind=>[...$('piece-coordinates').querySelectorAll('.'+kind)].map(e=>Number(e.value))
    const piece={model:$('piece-source').value,slot,choice,fit:$('piece-fit').value,
      scale:+$('piece-scale').value/100,size:+$('piece-size').value/100,offset:coords('offset').map(v=>v/100),rotation:coords('rotation')}
    if(this.info.joints.length)piece.joint=Number($('piece-joint').value)
    if(piece.fit==='surface')piece.reference=$('piece-reference').value
    const body=this.data({piece,parts:{...this.recipe.parts,[slot]:choice},name:this.info.name+' · '+choice})
    const actions=[...$('piece-form').querySelectorAll('.dialog-actions button')]
    for(const el of actions)el.disabled=true
    this.pieceError('')
    try{
      if(preview){
        const stats=await this.render(false,body)
        if(!stats)throw new Error($('mix-status').textContent||'Review the selected part.')
        this.previewPiece=true
        const src=this.v.renderer.domElement
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
        const span=Math.min(src.width,src.height)
        const ctx=$('piece-sample').querySelector('canvas').getContext('2d')
        ctx.clearRect(0,0,360,360)
        ctx.drawImage(src,(src.width-span)/2,(src.height-span)/2,span,span,0,0,360,360)
        show('piece-sample',true)
      }else{
        const result=await this.api('mix',body)
        this.extraJobs.set(result.id,result)
        this.previewPiece=false
        $('mix-piece').close()
        this.sources(result.id)
        await this.load(result.id)
        await this.refresh()
      }
    }catch(e){this.pieceError(e.message)}
    finally{for(const el of actions)el.disabled=false}
  }
}
