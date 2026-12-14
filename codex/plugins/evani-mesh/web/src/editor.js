import * as THREE from 'three'
import { icon } from './icons.js'
import { Review } from './review.js'
import { Timeline } from './timeline.js'
import { Gizmo, twoBoneTarget } from './gizmo.js'
import { BindEditor } from './bind.js'
import { applyCurves, control, curvesFor, readEdits, sampleTimed, sourceRows, swivelAngle, timedTracks } from './motion.js'

const $ = id => document.getElementById(id)
const show = (id,on) => { $(id).hidden = !on }
const pressed = (id,on) => $(id).setAttribute('aria-pressed',String(on))
const clamp = THREE.MathUtils.clamp
const fps = 30
const point = o => o.getWorldPosition(new THREE.Vector3())
const worldQ = o => o.getWorldQuaternion(new THREE.Quaternion())
const swivelAxis=new THREE.Vector3(1,0,0)
const copy=state=>structuredClone({keys:state.keys,timing:state.timing})
const suffix = name => name.replace(/^(mixamorig|armature)[_:. ]*/i,'').replace(/[^a-z0-9]/gi,'')
function label(name) {
  const match = suffix(name).match(/^(left|right)(.+)$/i)
  const part = match?.[2].toLowerCase()
  if (match) {
    const human = { forearm:'elbow', lowerarm:'elbow', hand:'wrist', arm:'shoulder', shoulder:'clavicle',
      upleg:'hip',leg:'knee',lowerleg:'knee',foot:'ankle',toebase:'toe' }
    return (match[1].toLowerCase()==='left'?'Left ':'Right ')+(human[part]||match[2])
  }
  return name.replace(/([a-z])([A-Z])/g,'$1 $2')
}

function swing(parent, joint, target) {
  const origin=point(parent)
  const current=point(joint).sub(origin)
  const desired=target.clone().sub(origin)
  if (Math.min(current.length(),desired.length())<1e-6) return
  const delta=new THREE.Quaternion().setFromUnitVectors(current.normalize(),desired.normalize())
  const local=worldQ(parent.parent).invert().multiply(delta).multiply(worldQ(parent))
  parent.quaternion.copy(local.normalize())
  parent.updateWorldMatrix(true,true)
}

export class Editor {
  constructor(viewer, {api, notice, warn, done, ask}) {
    this.v=viewer
    this.api=api
    this.done=done
    this.ask=ask
    this.notice=notice
    this.warn=warn
    this.active=false
    this.review=new Review(viewer)
    this.updateId=0
    this.looping=true
    this.sheet=new Timeline(this,label)
    this.gizmo=new Gizmo(this)
    this.keys=[];this.timing=[];this.past=[];this.future=[]
    this.preferences=new Map()
    this.curves=new Map()
    const bind=(id,fn)=>$(id).addEventListener('click',()=>this.active && fn())
    bind('edit-fit',()=>viewer.frame())
    bind('editor-play',()=>this.play(!this.playing))
    bind('prev-key',()=>this.jump(-1))
    bind('next-key',()=>this.jump(1))
    bind('loop',()=>{ this.looping=!this.looping; pressed('loop',this.looping) })
    bind('move',()=>this.mode('move'))
    bind('rotate',()=>this.mode('rotate'))
    bind('adjust-tab',()=>this.tab(false))
    bind('author-tab',()=>this.tab(true))
    bind('interact-tab',()=>this.tab('interact'))
    $('action-kind').onchange=()=>{
      const kind=$('action-kind').value
      $('side-name').textContent=kind==='stairs'?'Lead foot':'Hand'
      for (const group of ['stair','door']) {
        const hidden=group==='stair'?kind!=='stairs':kind==='stairs'
        for(const label of document.querySelectorAll('.'+group+'-field')){
          label.hidden=hidden
          label.querySelector('input,select').disabled=hidden
        }
      }
      $('direction').disabled=kind!=='door'
      if(kind==='car_door')$('direction').value='pull'
      $('contact-note').textContent=kind==='stairs'?'Rise and tread depth use a percentage of model height. Auto fits the steps to the feet.':
        'Handle height and forward reach are percentages of model height. Auto fits the door to the selected hand.'
    }
    $('contact-form').onsubmit=e=>{e.preventDefault();this.ifClean(()=>this.previewAction())}
    $('contact-form').oninput=()=>{
      if(this.previewOptions){
        $('contact-result').textContent='Preview again to apply the new settings.'
        $('save-clip').disabled=true
      }
    }
    bind('undo',()=>this.undo(false))
    bind('redo',()=>this.undo(true))
    bind('compare',()=>{ this.compare=!this.compare; pressed('compare',this.compare); this.updateId++;this.pose() })
    bind('reset-joint',()=>{
      this.snapshot();this.originalOff();this.selected=null
      this.keys=this.keys.filter(k=>k.owner!==this.joint.node)
      if(this.sheet.advanced)this.setTiming(this.joint.node,null)
      this.sync()
    })
    bind('add-key',()=>this.key())
    bind('close-editor',()=>this.ifClean(()=>this.close()))
    bind('discard-yes',()=>{ $('discard').close();this.next?.() })
    bind('reset-small',()=>$('reset-joint').click())
    $('review').onchange=()=>{
      const mode=$('review').value
      this.review.set(mode)
      show('review-legend',mode!=='normal')
      this.v.dirty=true
    }
    bind('save-clip',()=>{
      this.play(false)
      const base = this.previewOptions&&!this.reopened ? this.previewOptions.name : (this.selectedClip?.name||'Pose').slice(0,51)+' · edit'
      let name=base,n=1
      while (this.v.clips.some(c=>c.name.toLowerCase()===name.toLowerCase())) name=base+' '+(++n)
      $('clip-name').value=name
      show('save-error',false)
      $('save-dialog').showModal()
      $('clip-name').select()
    })
    bind('save-confirm',()=>this.save())
    $('clip-name').onkeydown=e=>{ if(e.key==='Enter') this.save() }
    bind('ask-motion',()=>this.ifClean(async()=>{
      if(this.previewOptions&&!this.reopened)return this.notice('Save the interaction first or select an existing clip.')
      const prompt=$('motion-prompt').value.trim()
      if (!prompt) return $('motion-prompt').focus()
      try {
        await this.ask({kind:'motion',prompt,model_id:this.model.id,source:this.selectedClip?.name||'Rest'})
        this.setClip(this.index,this.time)
      } catch(e) { this.warn(e) }
    }))
    $('edit-clip').onchange=e=>{
      const target=Number(e.target.value)
      e.target.value=String(this.index)
      if(!this.fits(this.v.clips[target]))return this.notice('Choose a shorter clip for this skeleton.')
      this.ifClean(()=>this.setClip(target,0))
    }
    $('joint').onchange=e=>this.select(Number(e.target.value))
    $('show-joints').onchange=()=>{show('handles',$('show-joints').checked);this.v.dirty=true}
    $('scrub').oninput=e=>this.seek(+e.target.value)
    $('pin').onchange=()=>{this.selected=null;this.refreshControls()}
    $('scope-key').onclick=()=>{const k=this.activeKey();if(k)this.focusKey(k)}
    $('scope').onchange=()=>{
      const scope=$('scope').value
      const k=this.activeKey(),f=k?.frame??this.frame
      const settings={scope,blend:scope==='nearby'?8:0}
      if(scope==='range')Object.assign(settings,{start:f,stop:Math.min(this.end,f+Math.max(1,Math.round(this.end/3)))})
      this.changeDuration(settings)
    }
    $('blend').oninput=e=>this.changeDuration({...this.settings(),blend:Number(e.target.value)},true)
    $('blend').onchange=()=>{this.blending=false}
    $('blend').onblur=()=>{this.blending=false}
    for(const edge of ['start','stop']){
      const set=value=>{
        const f=this.activeKey()?.frame??this.frame
        const n=Math.round(Number(value))
        if(!Number.isFinite(n))return this.durationControls()
        this.changeDuration({...this.settings(),[edge]:edge==='start'?clamp(n,0,f):clamp(n,f,this.end)})
      }
      $('range-'+edge).onchange=e=>set(e.target.value)
      $(edge==='start'?'range-in':'range-out').onclick=()=>set(this.frame)
    }
    $('row-shift').onchange=e=>this.shift(Number(e.target.value))
    bind('earlier',()=>this.shift((this.rowTiming()?.shift||0)-1))
    bind('later',()=>this.shift((this.rowTiming()?.shift||0)+1))
    bind('reset-timing',()=>{
      this.play(false);this.snapshot();this.originalOff()
      this.setTiming(this.joint.node,null);this.sync()
    })
    for (const id of ['rx','ry','rz']) {
      const input=$(id)
      input.onpointerdown=()=>{ this.snapshot();this.play(false) }
      input.onkeydown=e=>{if(/^(Arrow|Page|Home|End)/.test(e.key))this.snapshot()}
      input.oninput=()=>{
        const rot=['rx','ry','rz'].map(k=>Number($(k).value)*Math.PI/180)
        if(this.playing)this.play(false)
        this.originalOff()
        this.put('rotate',new THREE.Quaternion().setFromEuler(new THREE.Euler(...rot,'XYZ')))
        this.sync(false)
        this.output();this.durationControls()
      }
    }
    document.addEventListener('keydown',e=>{
      if(e.defaultPrevented||!this.active||document.querySelector('dialog[open]')||/TEXTAREA|INPUT|SELECT/.test(e.target.tagName))return
      if(e.key==='Escape')this.ifClean(()=>this.close())
      if(e.code==='Space' && e.target.tagName!=='BUTTON'){e.preventDefault();this.binding?this.binding.toggle():this.play(!this.playing)}
      if(!this.binding&&(e.key==='ArrowRight'||e.key==='ArrowLeft')){e.preventDefault();this.seek(this.frame+(e.key==='ArrowRight'?1:-1))}
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='z'){ e.preventDefault();this.undo(e.shiftKey) }
    })
  }
  openRig(model){
    if(this.active)return
    this.open(model,true)
    if(!this.active)return
    this.setClip(-1,0)
    this.mode('move')
    this.binding=new BindEditor(this,model)
    this.binding.begin()
  }
  open(model,rigOnly=false) {
    const v=this.v
    show('notice',false)
    this.author=false
    if (!v.root || !v.joints?.length || v.skins!==1) return this.warn('Load a GLB with one skeleton to edit its motion.')
    if(!rigOnly&&!this.fits(v.action?.getClip()))return this.warn('Select a shorter clip for this skeleton. The editor supports up to two minutes.')
    this.model=model
    this.previewOptions=null
    this.previewClip=null
    $('contact-result').textContent=''
    $('action-kind').onchange()
    this.active=true
    this.oldMode=v.mode
    v.setMode('textured')
    $('review').value='normal'
    this.nodes=new Map(v.joints.map(j=>[j.node,j]))
    this.byBone=new Map(v.joints.map(j=>[j.bone,j]))
    this.previous={clip:v.action?.getClip()?.name,paused:v.mixer?.timeScale===0,time:v.action?.time||0}
    v.setAutoRotate(false); pressed('spin',false)
    v.showSkeleton(false);pressed('bones',false)
    document.body.classList.remove('expanded')
    pressed('expand',false)
    document.body.classList.add('editing')
    window.scrollTo({top:0})
    for(const id of ['editor-header','motion-inspector','timeline','edit-view','handles'])show(id,true)
    $('show-joints').checked=true
    $('edit-model').textContent=model.name
    $('edit-clip').replaceChildren(...v.clips.map((clip,i)=>new Option(clip.name,i)),new Option('Rest pose',-1))
    $('joint').replaceChildren(...v.joints.map(j=>new Option(label(j.name),String(j.node))))
    this.buildHandles()
    this.joint=v.joints.find(j=>label(j.name)==='Right elbow') || v.joints.find(j=>j.bone.parent?.isBone) || v.joints[0]
    this.tab(false)
    this.sheet.open()
    this.setClip(rigOnly?-1:v.clips.findIndex(c=>c.name===this.previous.clip),this.previous.time)
    this.select(this.joint.node)
    if(!this.keys.length)this.mode('move')
    v.editor=this
    v.frame()
    v.dirty=true
  }
  tab(author){
    if(author==='interact' && this.author!=='interact'){
      this.handlesBeforeAction=$('show-joints').checked
      $('show-joints').checked=false
      $('show-joints').onchange()
    }else if(author!=='interact' && this.author==='interact'){
      $('show-joints').checked=this.handlesBeforeAction
      $('show-joints').onchange()
    }
    this.author=author
    this.v.dirty=true
    pressed('adjust-tab',!author);pressed('author-tab',author===true)
    pressed('interact-tab',author==='interact')
    show('interaction',author==='interact')
    document.querySelector('.clip-fields').hidden=author==='interact'
    show('adjust',!author);show('joint-control',!author);show('author',author===true)
  }
  async previewAction(){
    const kind=$('action-kind').value
    const names={stairs:'Climb stairs',door:'Open door',car_door:'Open car door'}
    const base=names[kind]
    let name=base,n=1
    while(this.v.clips.some(c=>c.name===name))name=base+' '+(++n)
    const props={name,kind,side:$('side').value,revision:this.model.revision}
    if($('seconds').value)props.seconds=+$('seconds').value
    if(kind==='stairs'){
      props.steps=+$('step-count').value;props.rise=+$('rise').value/100
      if($('depth').value)props.depth=+$('depth').value/100
      props.gait=$('stride').value
    }else{
      props.angle=+$('angle').value;props.direction=$('direction').value
      if($('handle').value)props.handle_height=+$('handle').value/100
      if($('reach').value)props.reach=+$('reach').value/100
    }
    $('preview-action').disabled=true
    $('contact-result').textContent='Fitting the pose and contacts…'
    try {
      const result=await this.api('models/'+this.model.id+'/interaction',{...props,preview:true})
      if(!this.active)return
      if(this.previewClip && this.v.mixer)this.v.mixer.uncacheClip(this.previewClip)
      const generated=this.generatedClip(result.name,result.seconds,result.scene,result.tracks,result.times)
      this.previewClip=generated;this.previewOptions=props
      this.previewTracks=generated.tracks.length
      if(!this.v.mixer)this.v.mixer=new THREE.AnimationMixer(this.v.root.children[0])
      $('edit-clip').querySelector('[value="-2"]')?.remove()
      $('edit-clip').add(new Option(result.name+' · preview',-2))
      this.setClip(-2,0)
      this.play(true)
      const r=result.report
      const info=kind==='stairs'?r.steps+' steps · '+r.depth_percent+'% tread · '+r.gait:
        r.angle+'° swing · '+r.handle_height_percent+'% handle height'
      const error=kind==='stairs'?r.max_foot_target_error_percent:r.max_grip_target_error_percent
      $('contact-result').textContent=info+'. '+(error<.01?'On target':error.toFixed(2)+'% target drift')+
        ' over '+r.contact_frames+' frames. Save to keep the scene.'
    }catch(error){ $('contact-result').textContent=error.message }
    finally { $('preview-action').disabled=false }
  }
  ifClean(next) {
    if(this.binding)this.binding.playing=false
    this.play(false)
    if(!this.dirty)return next()
    this.next=next
    $('discard').showModal()
  }
  fits(clip){
    const seconds=clip?.duration||2
    return seconds<=120.00001&&(Math.round(seconds*fps)+1)*this.v.joints.length<=400000
  }
  generatedClip(name,seconds,scene,tracks,times){
    const inputs=tracks.map(t=>{
      const bone=this.nodes.get(t.node)?.bone
      if(!bone)throw new Error('Could not match this skeleton to the viewer.')
      const rotation=t.path==='rotation'
      const Track=rotation?THREE.QuaternionKeyframeTrack:THREE.VectorKeyframeTrack
      return new Track(bone.uuid+(rotation?'.quaternion':'.position'),times,t.values)
    })
    if(!this.v.mixer)this.v.mixer=new THREE.AnimationMixer(this.v.root.children[0])
    const generated=new THREE.AnimationClip(name,seconds,inputs)
    generated.evani=scene
    return generated
  }
  setClip(index,time){
    if(index!==-2){
      this.previewOptions=null
      if(this.previewClip)this.v.mixer?.uncacheClip(this.previewClip)
      this.previewClip=null
      $('edit-clip').querySelector('[value="-2"]')?.remove()
    }
    this.index=index
    $('edit-clip').value=String(index)
    this.selectedClip=index===-2?this.previewClip:this.v.clips[index]
    this.duration=this.selectedClip?.duration || 2
    this.end=Math.max(1,Math.round(this.duration*fps))
    const edits=index>=0?readEdits(this.v.clips,index,this.nodes,this.end):null
    this.reopened=!!edits
    this.source=edits?edits.source:index>=0?index:null
    if(edits?.base){
      const times=Array.from({length:this.end+1},(_,i)=>this.duration*i/this.end)
      this.previewClip=this.generatedClip(this.selectedClip.name,this.duration,this.selectedClip.evani,edits.base,times)
      this.previewOptions={...edits.options,name:this.selectedClip.name,revision:this.model.revision}
      this.previewTracks=edits.base.length
    }
    this.clip=this.previewOptions?this.previewClip:this.source===null?null:this.v.clips[this.source]
    this.v.setReference(this.clip?.evani)
    this.frame=clamp(Math.round(time*fps),0,this.end)
    this.time=this.frame/this.end*this.duration
    this.keys=edits?.keys||[]
    this.timing=edits?.timing||[]
    this.preferences=new Map()
    this.selected=null;this.past=[];this.future=[];this.blending=false
    this.originalOff()
    $('pin').checked=false
    $('scrub').max=this.end
    this.v.pause(true)
    this.v.mixer?.stopAllAction()
    this.playing=false
    this.action=this.clip?this.v.mixer.clipAction(this.clip):null
    this.v.action=this.action
    if(this.action){this.action.reset().play();this.action.paused=true}
    this.rows=sourceRows(this.clip,this.nodes,this.end,this.duration)
    this.initial=JSON.stringify(copy(this))
    this.sheet.load()
    this.sync()
    this.play(false)
  }
  originalOff() { this.compare=false; pressed('compare',false) }
  buildHandles(){
    const overlay=$('hot-joints'),lines=$('bone-lines')
    overlay.replaceChildren();lines.replaceChildren()
    for (const j of this.nodes.values()) {
      j.parent=this.byBone.get(j.bone.parent)
      const button=document.createElement('button')
      button.className='joint'
      button.setAttribute('aria-label','Adjust '+label(j.name))
      button.title=label(j.name)
      button.onpointerdown=e=>this.start(e,j)
      button.onpointermove=e=>this.drag(e)
      button.onpointerup=button.onpointercancel=e=>this.endDrag(e)
      button.onclick=e=>{ if(e.detail===0)this.select(j.node) }
      overlay.append(button)
      j.button=button
      if(j.parent) {
        const path=document.createElementNS('http://www.w3.org/2000/svg','line')
        lines.append(path)
        j.path=path
      }
    }
  }
  select(node,reveal=true) {
    this.selected=null
    this.joint=this.nodes.get(node)
    $('joint').value=String(node)
    for(const j of this.nodes.values()) j.button.classList.toggle('chosen',j===this.joint)
    $('joint-label').textContent=label(this.joint.name)
    $('pin').checked=false
    const part=label(this.joint.name).toLowerCase()
    const knee=part.endsWith('knee'), elbow=part.endsWith('elbow')
    this.endJoint=this.joint.bone.children.find(b=>b.isBone)
    this.canPin=!!this.byBone.get(this.endJoint) && (knee||elbow)
    const upper=this.joint.parent?.parent
    this.reach=upper&&(/(wrist|ankle)$/.test(part)||elbow&&/clavicle$/i.test(label(upper.name)))?upper:null
    $('pin-label').querySelector('span').textContent=knee?'Keep ankle in place':'Keep wrist in place'
    this.mode(this.editMode||'move')
    this.sheet.select(reveal)
    this.binding?.selection()
    this.v.dirty=true
  }
  mode(type){
    if(this.binding){this.editMode='move';this.v.dirty=true;return}
    const movable=!this.joint?.parent || this.joint.bone.position.lengthSq()>1e-10
    if(type!==this.editMode)this.selected=null
    this.editMode=movable?type:'rotate'
    const move=this.editMode==='move'
    $('move').disabled=!movable
    pressed('move',move);pressed('rotate',!move)
    show('pin-label',move&&this.canPin)
    show('rotations',!move)
    const axes=$('axis-space').value!=='off'
    $('drag-tip').textContent=move?(axes?'Drag an axis arrow or move the center freely.':'Drag the orange joint in the viewport.'):
      (axes?'Drag a colored ring or use the local angles below.':'Turn the joint with a drag or the sliders.')
    this.v.dirty=true
    this.refreshControls()
  }
  pose() {
    if(this.binding)return this.binding.pose()
    // Restore every joint before sampling. Corrections can never accumulate across playback frames.
    const v=this.v
    for(const j of this.nodes.values()){
      j.bone.position.copy(j.rest.position)
      j.bone.quaternion.copy(j.rest.quaternion)
      j.bone.scale.copy(j.rest.scale)
    }
    if (this.action) {
      // Reset the action to guarantee that repeated evaluation of the same time updates live transforms.
      this.v.mixer.stopAllAction()
      this.action.reset().play(); this.action.paused=true
      this.action.time=Math.min(this.duration-1e-6,Math.max(0,this.time))
      this.v.mixer.update(0)
    }
    const frame=this.time/this.duration*this.end
    if(!this.compare){
      sampleTimed(this.timed,frame,this.duration/this.end)
      applyCurves(this.nodes,this.curves,frame)
    }
    v.root.updateMatrixWorld(true)
    v.dirty=true
    $('clock').textContent=this.time.toFixed(2)+' / '+this.duration.toFixed(2)+' s'
    this.sheet.cursor(this.frame)
    $('scrub').value=String(this.frame)
    this.keyStatus()
  }
  overlay(){
    if(!this.active)return
    this.review.update(this.joint,this.frame,this.playing,this.updateId)
    if($('handles').hidden)return
    const rect=$('handles').getBoundingClientRect()
    const cam=this.v.camera
    cam.updateMatrixWorld()
    for(const j of this.nodes.values()){
      const p=point(j.bone).project(cam)
      j.x=(.5+.5*p.x)*rect.width
      j.y=(.5-.5*p.y)*rect.height
      j.button.style.transform='translate('+j.x+'px,'+j.y+'px)'
      j.button.hidden=p.z>1||p.z< -1
    }
    for(const j of this.nodes.values()){
      if(!j.path) continue
      j.path.setAttribute('x1',j.parent.x);j.path.setAttribute('y1',j.parent.y)
      j.path.setAttribute('x2',j.x);j.path.setAttribute('y2',j.y)
    }
    const l=$('joint-label'),j=this.joint
    const width=l.offsetWidth
    const space=this.gizmo.draw(j,cam,rect)
    const gap=Math.max(space,24)
    const left=(j.x<rect.width/2&&j.x>width+gap+6)||j.x>rect.width-width-gap-6
    l.style.left=clamp(left?j.x-gap-width:j.x+gap,6,rect.width-width-6)+'px'
    l.style.top=clamp(j.y+8,8,rect.height-40)+'px'
  }
  start(e,j,part=null) {
    if(this.binding)return this.binding.start(e,j,part)
    if(e.button!==0||this.dragging)return
    e.preventDefault(); e.stopPropagation()
    this.play(false);this.tab(false)
    if (this.joint!==j)this.select(j.node)
    this.originalOff();this.pose()
    this.beginDrag(e,j,part)
    e.currentTarget.setPointerCapture(e.pointerId)
    this.v.controls.enabled=false
  }
  beginDrag(e,j,part){
    const v=this.v
    const position=point(j.bone)
    const plane=new THREE.Plane().setFromNormalAndCoplanarPoint(v.camera.getWorldDirection(new THREE.Vector3()),position)
    const mode=this.controlMode()
    const upper=this.curves.get(control(j.node,'move'))?.upperSample?.(this.frame)
    this.dragging={pointer:e.pointerId,x:e.clientX,y:e.clientY,plane,position,mode,
      parent:j.parent?.bone.quaternion.clone(),initial:this.offset(mode),world:worldQ(j.bone),
      rootParent:j.bone.parent.matrixWorld.clone().invert(),
      upper,grand:this.reach?.bone.quaternion.clone(),
      a:this.reach?point(this.reach.bone):null,b:j.parent?point(j.parent.bone):null,
      end:mode==='pin'?point(this.endJoint):null,changed:false}
    this.gizmo.start(this.dragging,part)
    const hit=this.target(e)
    this.dragging.offset=hit?position.clone().sub(hit):new THREE.Vector3()
  }
  nudge(part,sign){
    if(this.binding)return this.binding.nudge(part,sign)
    if(this.dragging)return
    this.play(false);this.originalOff();this.pose()
    const r=part.cap.getBoundingClientRect()
    const e={pointerId:-1,clientX:r.left+r.width/2,clientY:r.top+r.height/2}
    this.beginDrag(e,this.joint,part)
    const amount=this.editMode==='rotate'?sign*Math.PI/180:sign*part.units*2
    this.drag(e,amount)
    this.endDrag(e)
  }
  target(e,plane=this.dragging.plane){
    const r=$('handles').getBoundingClientRect()
    const ray=new THREE.Raycaster()
    ray.setFromCamera(new THREE.Vector2((e.clientX-r.left)*2/r.width-1,1-(e.clientY-r.top)*2/r.height),this.v.camera)
    return ray.ray.intersectPlane(plane,new THREE.Vector3())
  }
  drag(e,step) {
    if(this.binding)return this.binding.drag(e,step)
    const d=this.dragging
    if(!d||d.pointer!==e.pointerId)return
    const dx=e.clientX-d.x,dy=e.clientY-d.y
    if(step===undefined&&Math.hypot(dx,dy)<2&&!d.changed)return
    const amount=d.part?step??this.gizmo.delta(d,e):0
    const j=this.joint,p=j.parent
    let dest,angle,limited=false
    let q,upper=d.upper
    if(d.mode!=='rotate'){
      dest=d.part?d.position.clone().addScaledVector(d.axis,amount):this.target(e)?.add(d.offset)
      if(!dest)return
      if(!d.part&&e.shiftKey)dest.lerp(d.position,.9)
    }
    if(d.mode==='rotate'){
      const axis=d.part?d.axis.clone():new THREE.Vector3(dy,dx,0).normalize().applyQuaternion(this.v.camera.quaternion)
      angle=d.part?amount:Math.hypot(dx,dy)*.012*(e.shiftKey ? .1 : 1)
      if(!axis.lengthSq())return
      axis.applyQuaternion(d.world.clone().invert())
      q=d.initial.clone().multiply(new THREE.Quaternion().setFromAxisAngle(axis,angle))
    }else if(d.mode==='translate'){
      const local=dest.clone().applyMatrix4(d.rootParent).sub(d.position.clone().applyMatrix4(d.rootParent))
      q=d.initial.clone().add(local)
    }else if(d.end){
      const a=swivelAngle(d.b,d.position,d.end,dest)
      if(a===null){this.notice('Straight limb. Uncheck the pin to move it freely.');return}
      q=d.initial.clone().multiply(new THREE.Quaternion().setFromAxisAngle(swivelAxis,a))
    }else{
      // When a wrist, ankle or elbow has a suitable two-link chain, use both
      // joints to reach an axis target. A single link instead pivots on its sphere.
      p.bone.quaternion.copy(d.parent)
      if(d.part&&this.reach){
        const solution=twoBoneTarget(d.a,d.b,d.position,dest)
        if(!solution)return
        const first=this.reach.bone
        first.quaternion.copy(d.grand)
        first.updateWorldMatrix(true,true)
        swing(first,p.bone,solution.bend)
        dest=solution.tip
        limited=solution.limited
        upper=(d.upper?.clone()||new THREE.Quaternion()).multiply(d.grand.clone().invert()).multiply(first.quaternion)
      }
      p.bone.updateWorldMatrix(true,true)
      swing(p.bone,j.bone,dest)
      q=d.initial.clone().multiply(d.parent.clone().invert()).multiply(p.bone.quaternion)
    }
    if(!d.changed){this.snapshot();d.changed=true}
    this.put(d.mode,q,upper)
    this.sync(false)
    if(d.part){
      const displacement=point(j.bone).sub(d.position)
      const modelScale=this.v.root.children[0].getWorldScale(new THREE.Vector3()).x
      const value=angle!==undefined?(angle*180/Math.PI).toFixed(1)+'°':(displacement.dot(d.axis)/modelScale).toFixed(4)
      this.gizmo.showAmount(d.part.name+'  '+value+(limited?' · Reach limit':d.end?' · Pinned':''))
    }
    if(d.mode==='rotate')this.refreshControls()
  }
  endDrag(e) {
    if(this.binding)return this.binding.endDrag(e)
    if(!this.dragging||this.dragging.pointer!==e.pointerId)return
    const cancel=this.dragging.changed&&e.type==='pointercancel'
    this.dragging=null
    this.gizmo.highlight(null);this.gizmo.showAmount('')
    this.v.controls.enabled=true
    if(cancel)this.undo(false)
    this.refreshControls()
    this.sheet.draw()
  }
  controlMode(){
    return this.editMode==='rotate'?'rotate':!this.joint.parent?'translate':this.canPin&&$('pin').checked?'pin':'move'
  }
  offset(mode=this.controlMode()){
    return this.curves.get(control(this.joint.node,mode))?.sample(this.frame)||
      (mode==='translate'?new THREE.Vector3():new THREE.Quaternion())
  }
  here(){
    const mode=this.controlMode()
    return this.keys.find(k=>k.owner===this.joint.node&&k.mode===mode&&k.frame===this.frame)
  }
  activeKey(){
    if(!this.joint)return null
    const here=this.here()
    if(here)return here
    const k=this.selected
    return k&&this.keys.includes(k)&&k.owner===this.joint.node&&k.mode===this.controlMode()?k:null
  }
  focusKey(k){
    this.play(false);this.tab(false)
    this.select(k.owner,false)
    this.mode(k.mode==='rotate'?'rotate':'move')
    $('pin').checked=k.mode==='pin'
    this.selected=k
    this.seek(k.frame);this.sheet.select(true)
  }
  settings(key=this.activeKey()){
    const k=key||this.preferences.get(control(this.joint.node,this.controlMode()))||{scope:'clip',blend:0}
    const settings={scope:k.scope,blend:k.blend}
    if(k.scope==='range'){
      settings.start=k.start
      settings.stop=k.stop
    }
    return settings
  }
  changeDuration(settings,sliding=false){
    const k=this.activeKey()
    this.play(false);this.originalOff()
    this.preferences.set(control(this.joint.node,this.controlMode()),settings)
    if(!k){this.durationControls();return}
    if(!sliding||!this.blending)this.snapshot()
    this.blending=sliding
    delete k.start;delete k.stop
    Object.assign(k,settings)
    this.selected=k
    this.sync()
  }
  durationControls(){
    const key=this.activeKey(),s=this.settings(key),f=key?.frame??this.frame
    $('scope-key').textContent=key?'Key '+key.frame:'Auto-key'
    $('scope-key').disabled=!key
    $('scope').value=s.scope
    const range=s.scope==='range',whole=s.scope==='clip'
    show('hold-limits',range)
    if(range){
      $('range-start').max=f;$('range-start').value=s.start
      $('range-stop').min=f;$('range-stop').max=this.end;$('range-stop').value=s.stop
      $('range-in').disabled=this.frame>f
      $('range-out').disabled=this.frame<f
    }
    for(const id of ['blend','blend-label'])show(id,!whole)
    $('blend-label').firstElementChild.textContent=s.scope==='from'?'Ease in':range?'Ease outside':'Ease'
    $('blend').max=Math.max(60,s.blend)
    $('blend').min=s.scope==='nearby'?1:0
    $('blend').value=s.blend
    $('blend-value').textContent=s.blend?s.blend+(s.blend===1?' frame':' frames'):'None'
    $('blend-hint').textContent={
      clip:'One key follows the whole motion. Add a second key to change the adjustment over time.',
      from:'Hold from frame '+f+' to the end. Earlier frames stay unchanged unless you add easing.',
      range:'Hold from '+s.start+' to '+s.stop+'. Easing softens the transition outside this range.',
      nearby:'Fade back to the original motion over '+s.blend+' frames on either side of the key.'
    }[s.scope]
  }
  put(mode,rotation,upper){
    const j=this.joint,owner=j.node,node=mode==='rotate'||mode==='translate'?owner:j.parent.node
    const frame=this.frame
    let k=this.keys.find(v=>v.frame===frame&&v.mode===mode&&v.owner===owner)
    if(!k){
      const settings=this.settings(null)
      if(settings.scope==='range'){
        settings.start=Math.min(frame,settings.start)
        settings.stop=Math.max(frame,settings.stop)
      }
      k={node,owner,mode,frame,...settings}
      if(mode==='pin')k.tip=this.byBone.get(this.endJoint).node
      this.keys.push(k)
    }
    if(mode==='translate'){
      k.translation=rotation.toArray()
      k.rotation=[0,0,0,1]
    }else k.rotation=rotation.normalize().toArray()
    if(mode==='move'){
      const extra=upper||this.curves.get(control(owner,mode))?.upperSample?.(frame)
      if(extra)k.upper=extra.normalize().toArray()
    }
    this.selected=k
  }
  keyStatus(){
    const k=this.here()
    $('add-key').lastElementChild.textContent=k?'Remove key':'Add key'
  }
  key(){
    this.seek(this.frame)
    this.snapshot();this.originalOff()
    const k=this.here()
    if(k){this.keys=this.keys.filter(o=>o!==k);this.selected=null}
    else this.put(this.controlMode(),this.offset())
    this.sync()
  }
  rowTiming(node=this.joint.node){
    return this.timing.find(row=>row.node===node)
  }
  setTiming(node,timing){
    this.timing=this.timing.filter(row=>row.node!==node)
    if(timing&&(timing.shift||timing.points.length))this.timing.push(timing)
  }
  shift(value){
    this.play(false)
    const row=this.rowTiming(),shift=clamp(Math.round(value),1-this.end,this.end-1)
    if(!Number.isFinite(shift)||shift===(row?.shift||0))return this.refreshControls()
    this.snapshot();this.originalOff()
    this.setTiming(this.joint.node,{node:this.joint.node,shift,points:row?.points||[]})
    this.sync()
  }
  sync(controls=true){
    this.updateId++
    this.curves=curvesFor(this.keys,this.end)
    this.timed=timedTracks(this.timing,this.rows,this.end)
    const editable=this.keys.length||this.timing.length
    if(!editable)this.originalOff()
    this.dirty=JSON.stringify(copy(this))!==this.initial
    this.pose()
    const saved=this.model.sizes[this.model.active_glb] || 0
    const count=new Set(this.keys.flatMap(k=>k.mode==='pin'?[k.node,k.tip]:k.upper?[k.node,this.nodes.get(k.node).parent.node]:[k.node])).size+
      this.timing.reduce((a,t)=>a+this.rows.get(t.node).inputs.length,0)+(this.previewOptions?this.previewTracks||0:0)
    const rough=count?Math.round((this.end+1)*(4+16*count)+430*count+400)+JSON.stringify(copy(this)).length:0
    const size=saved+rough
    $('editor-size').querySelector('span').textContent=(rough?'≈ ':'')+(size>1048576?(size/1048576).toFixed(1)+' MB':Math.ceil(size/1024)+' kB')
    if(controls)this.refreshControls()
    $('undo').disabled=!this.past.length
    $('redo').disabled=!this.future.length
    $('save-clip').disabled=!(this.previewOptions&&!this.reopened)&&(!this.dirty||!editable)
    $('reset-small').disabled=$('reset-joint').disabled=!this.keys.some(k=>k.owner===this.joint.node)&&!(this.sheet.advanced&&this.rowTiming())
    $('compare').disabled=!editable
    this.sheet.draw()
  }
  refreshControls(){
    if(!this.joint||!this.rows)return
    const row=this.rowTiming(),delta=row?.shift||0
    $('reset-small').disabled=$('reset-joint').disabled=!this.keys.some(k=>k.owner===this.joint.node)&&!(this.sheet.advanced&&row)
    $('reset-timing').disabled=!row
    $('row-shift').min=1-this.end;$('row-shift').max=this.end-1;$('row-shift').value=delta
    $('earlier').disabled=delta<=1-this.end
    $('later').disabled=delta>=this.end-1
    show('timing-tools',this.sheet.advanced&&!!this.rows.get(this.joint.node)?.peak)
    this.keyStatus()
    const key=this.here()
    if(key)this.selected=key
    this.durationControls()
    const ang=new THREE.Euler().setFromQuaternion(this.offset('rotate'),'XYZ')
    for(const k of ['x','y','z'])$('r'+k).value=Math.round(ang[k]*180/Math.PI)
    this.output()
  }
  output(){
    for(const id of ['rx','ry','rz'])$(id).nextElementSibling.textContent=$(id).value+'°'
  }
  snapshot(){
    this.past.push(copy(this))
    if(this.past.length>64)this.past.shift()
    this.future=[]
  }
  undo(redo){
    if(this.binding)return this.binding.undo(redo)
    const from=redo?this.future:this.past,to=redo?this.past:this.future
    if(!from.length)return
    this.play(false);this.originalOff();to.push(copy(this))
    const selection=this.activeKey()
    Object.assign(this,from.pop())
    this.selected=selection?this.keys.find(k=>k.owner===selection.owner&&k.frame===selection.frame&&k.mode===selection.mode):null
    this.sync()
  }
  jump(direction){
    const keys=this.keys.filter(k=>!this.sheet.advanced||k.owner===this.joint.node)
    const t=this.rowTiming(),row=this.rows.get(this.joint.node)
    const frames=[...keys.map(k=>k.frame),...(this.sheet.advanced&&t?t.points.map(p=>p[0]+t.shift):[])]
    const targets=[0,...(frames.length||!this.sheet.advanced?frames:this.sheet.sourceFrames(row)),this.end].filter(t=>direction*(t-this.frame)>0)
    const frame=targets.length?(direction===1?Math.min(...targets):Math.max(...targets)):(direction===1?0:this.end)
    const k=keys.find(k=>k.frame===frame)
    if(k)this.focusKey(k)
    else this.seek(frame)
  }
  seek(frame) {
    if(this.playing)this.play(false)
    this.frame=clamp(Math.round(frame),0,this.end)
    this.time=this.frame/this.end*this.duration
    this.pose();this.refreshControls();this.sheet.revealTime()
  }
  play(value){
    this.playing=value
    if(value&&this.time>=this.duration)this.time=0
    const button=$('editor-play')
    button.querySelector('i').innerHTML=icon(value?'pause':'play')
    button.setAttribute('aria-label',value?'Pause preview':'Play preview')
    button.title=value?'Pause preview':'Play preview'
    if(!value && this.curves && this.nodes){
      this.time=this.frame/this.end*this.duration
      this.pose()
      this.refreshControls()
    }
  }
  step(dt){
    if(this.binding)return this.binding.step(dt)
    if(!this.playing)return
    this.time+=dt
    if (this.time>=this.duration) {
      if(!this.looping){this.frame=this.end;this.play(false);return}
      this.time%=this.duration
    }
    this.frame=Math.round(this.time/this.duration*this.end)
    this.pose()
  }
  async save(){
    if($('save-confirm').disabled||!$('clip-name').reportValidity())return
    $('save-confirm').disabled=true
    try {
      const data={name:$('clip-name').value.trim(),revision:this.model.revision,source:this.source,
        keys:this.keys,timing:this.timing}
      const result=this.previewOptions?
        await this.api('models/'+this.model.id+'/interaction',{...this.previewOptions,name:data.name,keys:data.keys,timing:data.timing}):
        await this.api('models/'+this.model.id+'/motion',data)
      $('save-dialog').close()
      this.close(result)
    } catch (e) { $('save-error').textContent=e.message;show('save-error',true) }
    finally { $('save-confirm').disabled=false }
  }
  close(result=null){
    if(!this.active)return
    if(this.binding){this.binding.close();this.binding=null}
    this.playing=false;this.active=false
    this.sheet.close()
    this.review.clear()
    this.v.setMode(this.oldMode)
    show('review-legend',false)
    this.v.editor=null
    this.v.controls.enabled=true
    this.v.mixer?.stopAllAction()
    if(this.previewClip&&this.v.mixer)this.v.mixer.uncacheClip(this.previewClip)
    this.v.setReference(null)
    for(const j of this.nodes.values()){
      j.bone.position.copy(j.rest.position)
      j.bone.scale.copy(j.rest.scale)
      j.bone.quaternion.copy(j.rest.quaternion)
    }
    this.v.action=null
    if(this.previous.clip){
      this.v.play(this.previous.clip)
      this.v.setTime(this.previous.time)
      this.v.pause(this.previous.paused)
    }
    this.v.dirty=true
    document.body.classList.remove('editing')
    for (const id of ['editor-header','motion-inspector','timeline','edit-view','handles'])show(id,false)
    $('hot-joints').replaceChildren();$('bone-lines').replaceChildren()
    this.done(result)
  }
}
