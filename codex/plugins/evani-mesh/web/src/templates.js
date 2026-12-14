import * as THREE from 'three'
import { clone } from 'three/examples/jsm/utils/SkeletonUtils.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { sceneSpec, buildProps } from './props.js'
import { icon } from './icons.js'

const $=id=>document.getElementById(id)
const V=THREE.Vector3
const point=node=>node.getWorldPosition(new V())
const keyStore='evani.favorite.motion.templates'
const pageSize=12
const normalize=text=>String(text).toLowerCase().replace(/[-_]+/g,' ')
function make(tag,cls,text=null){
  const el=document.createElement(tag)
  el.className=cls
  if(text!==null)el.textContent=text
  return el
}
function glyph(name){
  const i=document.createElement('i')
  i.innerHTML=icon(name)
  return i
}
function setPressed(el,value){el.setAttribute('aria-pressed',String(value))}

// A single offscreen WebGL context renders the live character at card size.
// The mesh and textures are shared read-only. Only the cloned rig is animated.
class CardStage{
  constructor(viewer){
    this.scene=new THREE.Scene()
    this.camera=new THREE.PerspectiveCamera(29,1.34,.005,150)
    this.light=new THREE.DirectionalLight(0xfff0dc,1.69)
    this.light.position.set(1.7,2.4,2.3)
    const rim=new THREE.DirectionalLight(0xffd5aa,1.52)
    rim.position.set(-2,3,-2)
    this.scene.add(this.light,rim,new THREE.HemisphereLight(0xfff8fb,0x765957,.8))
    const source=viewer.root.children[0]
    this.model=clone(source)
    const original=[],copied=[]
    source.traverse(o=>original.push(o))
    this.model.traverse(o=>copied.push(o))
    this.bones=new Map()
    for(const j of viewer.joints){
      const bone=copied[original.indexOf(j.bone)]
      if(!bone)throw new Error('Could not match this skeleton to the viewer.')
      this.bones.set(j.node,{bone,rest:j.rest})
    }
    copied.forEach((obj,i)=>{
      if(original[i].userData.reference){obj.visible=false;return}
      if(obj.isMesh){
        obj.material=original[i].userData.original||original[i].material
        obj.frustumCulled=false
      }
    })
    this.restore()
    this.scene.add(this.model)
    this.model.updateMatrixWorld(true)
    this.scale=this.model.getWorldScale(new V()).x
    const box=new THREE.Box3()
    for(const o of copied)if(o.isMesh&&o.visible){
      if(o.isSkinnedMesh)o.computeBoundingBox()
      else if(!o.geometry.boundingBox)o.geometry.computeBoundingBox()
      box.union((o.isSkinnedMesh?o.boundingBox:o.geometry.boundingBox).clone().applyMatrix4(o.matrixWorld))
    }
    if(box.isEmpty())throw new Error('Load a character mesh to preview templates.')
    this.center=box.getCenter(new V())
    this.size=box.getSize(new V())
    this.base=new Map()
    for(const [id,{bone}] of this.bones)this.base.set(id,point(bone))
    this.renderer=new THREE.WebGLRenderer({antialias:true,alpha:true,preserveDrawingBuffer:true,powerPreference:'low-power'})
    this.renderer.setSize(360,268,false)
    this.renderer.toneMapping=THREE.NeutralToneMapping
    this.renderer.toneMappingExposure=.92
    const room=new RoomEnvironment()
    const pmrem=new THREE.PMREMGenerator(this.renderer)
    this.env=pmrem.fromScene(room,.05)
    room.dispose();pmrem.dispose()
    this.scene.environment=this.env.texture
    this.scene.environmentIntensity=.78
  }
  restore(){
    for(const {bone,rest} of this.bones.values()){
      bone.position.copy(rest.position)
      bone.quaternion.copy(rest.quaternion)
      bone.scale.copy(rest.scale)
    }
  }
  bind(data){
    this.restore()
    this.props?.clear();this.props=null
    const spec=sceneSpec(data.scene)
    if(spec)this.props=buildProps(this.model,spec)
    this.bound=data
    this.tracks=data.tracks.map(t=>{
      const joint=this.bones.get(t.node)
      if(!joint)throw new Error('The active skeleton has changed. Reopen Templates.')
      const rotation=t.path==='rotation'
      const ref=rotation?joint.bone.quaternion:t.path==='scale'?joint.bone.scale:joint.bone.position
      return {values:t.values,ref,next:ref.clone(),size:rotation?4:3}
    })
  }
  draw(card,phase){
    const data=card.data
    if(this.bound!==data)this.bind(data)
    const frame=THREE.MathUtils.clamp(phase*data.frames,0,data.frames)
    const i=Math.min(Math.floor(frame),data.frames-1),t=frame-i
    for(const {values,ref,next,size} of this.tracks){
      ref.fromArray(values,i*size);next.fromArray(values,(i+1)*size)
      if(size===4)ref.slerp(next,t)
      else ref.lerp(next,t)
    }
    this.props?.update(phase*data.seconds)
    this.model.updateMatrixWorld(true)
    let target,eye,height
    if(this.props){
      const spec=this.props.spec
      target=this.model.localToWorld(new V(...spec.focus))
      eye=new V(...spec.eye)
      height=spec.span*this.scale*1.12
    }else{
      const hip=this.bones.get(data.hip)
      const delta=hip?point(hip.bone).sub(this.base.get(data.hip)):new V()
      target=this.center.clone().add(new V(delta.x,delta.y*.63,delta.z))
      eye=new V(.56,.14,1)
      height=Math.max(this.size.y,this.size.x*.81,this.size.z*.75)*1.21
    }
    const distance=height/(2*Math.tan(THREE.MathUtils.degToRad(this.camera.fov/2)))
    this.camera.position.copy(target).addScaledVector(eye.normalize(),distance)
    this.camera.near=distance/500;this.camera.far=distance*100
    this.camera.lookAt(target)
    this.camera.updateProjectionMatrix()
    this.renderer.render(this.scene,this.camera)
    const ctx=card.canvas.getContext('2d')
    ctx.clearRect(0,0,360,268)
    ctx.drawImage(this.renderer.domElement,0,0)
  }
  destroy(){
    this.props?.clear()
    const skeletons=new Set()
    this.model.traverse(o=>{if(o.isSkinnedMesh)skeletons.add(o.skeleton)})
    for(const skeleton of skeletons)skeleton.dispose()
    this.env.dispose();this.renderer.dispose()
    this.renderer.forceContextLoss()
  }
}

export class TemplateLibrary{
  constructor(studio){
    this.studio=studio
    this.modal=$('templates')
    this.cache=new Map()
    this.generation=0
    this.favorites=new Set()
    try {
      const ids=JSON.parse(localStorage.getItem(keyStore)||'[]')
      if(Array.isArray(ids))this.favorites=new Set(ids)
    } catch {}
    for(const id of ['library','editor-library'])$(id).onclick=()=>this.open()
    this.modal.addEventListener('close',()=>this.close())
    this.modal.addEventListener('cancel',e=>{if(this.busy)e.preventDefault()})
    $('template-search').oninput=()=>this.filter()
    for(const id of ['template-source','template-category'])$(id).onchange=()=>this.filter()
    for(const id of ['template-mirror','template-still','template-speed'])$(id).onchange=()=>this.page(this.index)
    $('favorites-only').onclick=()=>{
      this.only=!this.only
      setPressed($('favorites-only'),this.only)
      this.filter()
    }
    $('template-clear').onclick=()=>this.clear()
    $('template-prev').onclick=()=>this.page(this.index-1)
    $('template-next').onclick=()=>this.page(this.index+1)
    $('keep-template').onclick=()=>{
      $('template-name').value=this.clip?.name||''
      $('template-save-error').hidden=true
      $('capture-template').showModal()
      $('template-name').select()
    }
    $('template-name').onkeydown=ev=>{if(ev.key==='Enter')this.capture()}
    $('template-confirm').onclick=()=>this.capture()
  }
  note(text){
    $('template-notice').hidden=!text
    $('template-notice').textContent=text||''
  }
  async open(){
    const s=this.studio,v=s.viewer,e=s.editor
    if(!s.loaded()||!v.root||!v.joints?.length||v.skins!==1)return s.warn('Rig a single biped first.')
    if(this.modal.open||this.busy)return
    this.model=s.model()
    this.clip=e.active?e.selectedClip:v.action?.getClip()
    this.blocked=e.active&&(e.dirty||e.previewOptions&&!e.reopened)
    this.wasPlaying=e.active?e.playing:!!v.mixer?.timeScale
    this.spinning=v.autoRotate
    v.autoRotate=false
    if(e.active)e.play(false)
    else v.pause(true)
    this.committed=false
    this.modal.showModal()
    $('template-model').textContent=this.model.name
    $('template-count').textContent=''
    $('keep-template').disabled=!this.clip||!!this.blocked
    $('template-search').focus()
    this.note(this.blocked?'Save your open edits before applying a template. You can still preview motions.':'')
    try{
      this.stage=new CardStage(v)
      await this.catalog()
    }catch(error){this.note(error.message)}
  }
  async catalog(){
    const all=[]
    let result
    do{
      result=await this.studio.api('templates?offset='+all.length)
      if(!this.modal.open)return
      all.push(...result.items)
    }while(result.items.length&&all.length<result.total)
    this.entries=all
    $('template-count').textContent=' · '+all.length+' templates'
    for(const [id,data,title] of [['template-source',result.sources,'All collections'],['template-category',result.categories,'All categories']]){
      const filter=$(id),before=filter.value
      filter.replaceChildren(new Option(title,''),...data.map(n=>new Option(n,n)))
      if(data.includes(before))filter.value=before
    }
    this.filter()
  }
  close(){
    this.generation++
    this.stop()
    this.observer?.disconnect()
    this.stage?.destroy();this.stage=null
    this.cache.clear()
    this.cards=[]
    $('template-grid').replaceChildren()
    const s=this.studio
    if(!this.committed&&s.model()?.id===this.model.id){
      s.viewer.autoRotate=this.spinning
      if(s.editor.active)s.editor.play(this.wasPlaying)
      else s.viewer.pause(!this.wasPlaying)
    }
  }
  options(entry){
    return {key:entry.key,speed:Number($('template-speed').value),mirror:$('template-mirror').checked,
      in_place:!entry.key.startsWith('scene-')&&$('template-still').checked,revision:this.model.revision}
  }
  async capture(){
    const button=$('template-confirm')
    if(button.disabled||!$('template-name').reportValidity())return
    button.disabled=true
    try{
      await this.studio.api('models/'+this.model.id+'/save_template',{source:this.clip.name,
        name:$('template-name').value.trim(),revision:this.model.revision})
      $('capture-template').close()
      await this.catalog()
      this.clear('My templates')
      this.note('Saved locally. Choose My templates to apply this motion to another biped.')
    }catch(e){$('template-save-error').textContent=e.message;$('template-save-error').hidden=false}
    finally{button.disabled=false}
  }
  async push(card){
    if(this.busy||this.blocked)return
    const s=this.studio
    if(s.model()?.id!==this.model.id||s.model().revision!==this.model.revision)return this.note('The model changed. Reopen Templates to pick up the latest version.')
    this.busy=true
    this.stop()
    card.push.textContent='Fitting…'
    this.modal.classList.add('applying')
    this.note('Fitting '+card.entry.name+' to '+this.model.name+'…')
    try{
      const result=await s.api('models/'+this.model.id+'/template',this.options(card.entry))
      this.committed=true
      this.modal.close()
      if(s.editor.active)s.editor.close(result)
      else s.showModel(result)
      s.notice('Added '+result.result.latest_edit.details.name+' to '+this.model.name+'.')
    }catch(error){
      this.note(error.message);card.push.textContent='Push to character'
    }finally{
      this.modal.classList.remove('applying')
      this.busy=false
      this.pump()
    }
  }
  clear(source=''){
    this.only=false;setPressed($('favorites-only'),false)
    $('template-source').value=source;$('template-search').value='';$('template-category').value=''
    this.filter()
  }
  filter(){
    if(!this.entries||!this.stage)return
    const source=$('template-source').value,cat=$('template-category').value
    const terms=normalize($('template-search').value).trim().split(/\s+/)
    this.results=this.entries.filter(c=>{
      if(this.only&&!this.favorites.has(c.key)||source&&source!==c.source||cat&&c.category!==cat)return false
      const txt=normalize([c.name,c.tags,c.category,c.source].join(' '))
      return terms.every(q=>txt.includes(q))
    })
    this.page(0)
  }
  page(index){
    if(!this.results||!this.stage)return
    this.stop()
    this.observer?.disconnect()
    this.index=index
    this.generation++
    this.queue=[]
    const first=index*pageSize,count=this.results.length
    const grid=$('template-grid')
    $('template-list').scrollTop=0
    $('template-empty').hidden=!!count
    $('template-prev').disabled=!index
    $('template-next').disabled=first+pageSize>=count
    $('template-page').textContent=count?(first+1)+'–'+Math.min(count,first+pageSize)+' of '+count:'0 results'
    this.cards=this.results.slice(first,first+pageSize).map(entry=>this.card(entry))
    grid.replaceChildren(...this.cards.map(c=>c.el))
    this.observer=new IntersectionObserver(entries=>{
      for(const entry of entries){
        if(!entry.isIntersecting)continue
        const card=this.cards.find(c=>c.el===entry.target)
        if(card)this.request(card)
      }
    },{root:$('template-list'),rootMargin:'100px 0px'})
    for(const card of this.cards)this.observer.observe(card.el)
  }
  card(entry){
    const el=make('article','motion-card')
    el.dataset.key=entry.key
    el.setAttribute('aria-label',entry.name)
    const preview=make('button','motion-preview')
    preview.setAttribute('aria-label','Preview '+entry.name)
    setPressed(preview,false)
    const canvas=make('canvas','')
    canvas.width=360;canvas.height=268
    const state=make('span','spinner')
    const duration=make('span','duration',entry.seconds?(entry.seconds/Number($('template-speed').value)).toFixed(1)+' s':'')
    const line=make('span','card-progress')
    const star=make('button','favorite')
    star.append(glyph('star'))
    star.setAttribute('aria-label','Favorite '+entry.name)
    star.title='Favorite'
    setPressed(star,this.favorites.has(entry.key))
    const name=make('h3','',entry.name)
    name.title=entry.name
    const source=entry.source==='Local library'?'Local':entry.source
    const meta=make('p','',entry.category+' · '+source)
    const push=make('button','push-motion','Push to character')
    push.setAttribute('aria-label','Push '+entry.name+' to '+this.model.name)
    push.disabled=!!this.blocked
    const card={entry,el,canvas,state,line,preview,push,generation:this.generation}
    preview.append(canvas,state,duration,line)
    el.append(preview,star,name,meta,push)
    star.onclick=()=>{
      if(this.favorites.has(entry.key))this.favorites.delete(entry.key)
      else this.favorites.add(entry.key)
      try{localStorage.setItem(keyStore,JSON.stringify([...this.favorites]))}catch{}
      setPressed(star,this.favorites.has(entry.key))
      if(this.only)this.filter()
    }
    el.onpointerenter=event=>{if(event.pointerType!=='touch')this.start(card)}
    el.onpointerleave=event=>{if(event.pointerType!=='touch'&&this.active===card)this.stop()}
    preview.onfocus=()=>{if(preview.matches(':focus-visible'))this.start(card)}
    preview.onblur=()=>{if(this.active===card&&!el.matches(':hover'))this.stop()}
    preview.onclick=()=>{if(this.active===card&&this.tapped===card)this.stop();else{this.start(card);this.tapped=card}}
    push.onclick=()=>this.push(card)
    return card
  }
  request(card,priority=false){
    if(card.data||card.pending)return
    const index=this.queue.indexOf(card)
    if(index>=0)this.queue.splice(index,1)
    if(priority)this.queue.unshift(card)
    else this.queue.push(card)
    this.pump()
  }
  pump(){
    this.loading=this.loading||0
    while(!this.busy&&this.modal.open&&this.loading<2&&this.queue?.length){
      const card=this.queue.shift()
      if(card.generation!==this.generation||card.data||card.pending)continue
      this.loading++
      this.fetch(card).finally(()=>{this.loading--;this.pump()})
    }
  }
  async fetch(card){
    card.pending=true
    try{
      const opts=this.options(card.entry)
      const key=JSON.stringify(opts)
      const data=this.cache.get(key)||await this.studio.api('models/'+this.model.id+'/template',{...opts,preview:true})
      if(!this.stage||card.generation!==this.generation)return
      card.data=data
      if(!this.cache.has(key)){
        for(const t of data.tracks)t.values=new Float32Array(t.values)
        this.cache.set(key,data)
        if(this.cache.size>42)this.cache.delete(this.cache.keys().next().value)
      }
      card.state.hidden=true
      this.render(card,.36)
      card.el.classList.add('loaded')
      if(this.active===card)this.animate(card)
    }catch(e){
      if(!this.stage||card.generation!==this.generation)return
      card.data=null
      card.state.className='preview-error'
      card.state.textContent=e.message;card.state.hidden=false
      card.push.disabled=true
    }finally{card.pending=false}
  }
  render(card,phase){
    this.stage.draw(card,phase)
    card.line.style.transform='scaleX('+phase+')'
  }
  start(card){
    if(this.busy||this.active===card||!this.stage)return
    this.stop()
    this.active=card
    card.el.classList.add('playing')
    setPressed(card.preview,true)
    if(card.data)this.animate(card)
    else this.request(card,true)
  }
  stop(){
    cancelAnimationFrame(this.raf)
    const c=this.active
    if(c){
      c.el.classList.remove('playing')
      setPressed(c.preview,false)
      if(this.stage&&c.data)this.render(c,.36)
    }
    this.active=null;this.tapped=null
  }
  animate(card){
    const start=performance.now()
    let last=-Infinity
    const loop=now=>{
      if(!this.stage||this.active!==card||card.generation!==this.generation)return
      if(now-last>30){
        this.render(card,((now-start)/1000/card.data.seconds)%1)
        last=now
      }
      this.raf=requestAnimationFrame(loop)
    }
    this.raf=requestAnimationFrame(loop)
  }
}
