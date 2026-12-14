import * as THREE from 'three'
import { icon } from './icons.js'

const $=id=>document.getElementById(id)
const show=(id,on)=>{$(id).hidden=!on}
const V=THREE.Vector3
const point=o=>o.getWorldPosition(new V())
const setCoords=(v)=>['x','y','z'].forEach(k=>{$('pivot-'+k).value=String(+v[k].toFixed(6))})
const round=n=>+n.toFixed(7)
const key=name=>name.toLowerCase().replace(/[^a-z0-9]/g,'')

function counterpart(j,nodes){
  const n=key(j.name)
  const other=n.includes('left')?n.replace('left','right'):n.includes('right')?n.replace('right','left'):
    /[_\.][lr]$/i.test(j.name)?n.slice(0,-1)+(n.endsWith('l')?'r':'l'):null
  return [...nodes.values()].find(x=>key(x.name)===other)
}

export class BindEditor{
  constructor(editor,model){
    this.e=editor
    this.model=model
    this.v=editor.v
    this.root=this.v.root.children[0]
    this.nodes=editor.nodes
    this.points=new Map()
    this.delta=new Map()
    this.past=[];this.future=[]
    this.playing=false
    this.advance=0
    this.test='rest'
    this.originals=new Map()
    this.joints=[]
  }
  begin(){
    document.body.classList.add('binding')
    $('editor-header').querySelector('div span').textContent='Rig editor'
    show('timeline',false);show('rig-trial',true);show('pivot-panel',true)
    show('save-clip',false);show('save-pivots',true)
    this.v.root.updateMatrixWorld(true)
    const worldToModel=this.root.matrixWorld.clone().invert()
    for(const j of this.nodes.values()){
      const local=worldToModel.clone().multiply(j.bone.matrixWorld)
      const parent=worldToModel.clone().multiply(j.bone.parent.matrixWorld)
      this.points.set(j.node,{base:new V().setFromMatrixPosition(local),world:local,
        toParent:new THREE.Matrix3().setFromMatrix4(parent.invert()),mirror:counterpart(j,this.nodes)})
    }
    const skeletons=new Set(this.v.parts.map(p=>p.mesh.skeleton).filter(Boolean))
    for(const skin of skeletons){
      const backup=skin.boneInverses.map(m=>m.clone())
      this.originals.set(skin,backup)
      skin.bones.forEach((b,i)=>{
        const j=this.e.byBone.get(b)
        if(j)this.joints.push({id:j.node,inverse:skin.boneInverses[i],base:backup[i]})
      })
    }
    for(const k of ['x','y','z']){
      const input=$('pivot-'+k)
      input.onchange=()=>{
        const v=Number(input.value)
        if(!Number.isFinite(v)||!input.value)return this.selection()
        this.rest()
        const p=this.position(this.e.joint.node)
        p[k]=v
        this.snapshot();this.move(p,this.copy())
      }
    }
    $('rig-mirror').checked=false
    $('rig-chain').checked=false
    const presets=!this.v.clips.length&&this.model.result.rig?.kind!=='quadruped'
    show('presets-label',presets)
    $('rig-presets').checked=!!(presets&&this.model.result.rig?.setup_only)
    $('rig-presets').onchange=()=>this.refresh()
    $('reset-pivot').onclick=()=>{
      this.snapshot();this.rest()
      const current=this.e.joint
      this.move(this.points.get(current.node).base.clone(),this.copy())
    }
    $('save-pivots').onclick=()=>this.save()
    $('rig-trial-mode').replaceChildren(new Option('Bend test','rest'),
      ...this.v.clips.map((clip,i)=>new Option(clip.name,i)))
    $('rig-trial-mode').onchange=()=>{
      const mode=$('rig-trial-mode').value
      if(mode==='rest')return this.rest()
      this.test=mode
      this.advance=0
      this.e.originalOff()
      this.act=this.v.mixer.clipAction(this.v.clips[+mode])
      this.v.action=this.act
      this.v.setReference(this.v.clips[+mode].evani)
      this.playing=true
      this.testControls();this.pose()
    }
    $('rig-scrub').oninput=e=>{this.playing=false;this.advance=Number(e.target.value);this.testControls();this.pose()}
    $('bend-axis').onchange=()=>this.pose()
    $('rest-pose').onclick=()=>this.rest()
    $('rig-trial-play').onclick=()=>this.toggle()
    this.rest();this.selection();this.refresh()
    this.v.frame()
  }
  position(id){
    const base=this.points.get(id).base.clone()
    return base.add(this.delta.get(id)||new V())
  }
  selection(){
    const j=this.e.joint
    show('mirror-label',!!this.points.get(j.node)?.mirror)
    setCoords(this.position(j.node))
    $('reset-pivot').disabled=!this.delta.has(j.node)
    if(this.test==='rest'&&this.advance!==0)this.rest()
    this.e.updateId++
    this.v.dirty=true
  }
  testControls(){
    const bend=this.test==='rest',slider=$('rig-scrub')
    const duration=bend?0:this.v.clips[+this.test].duration
    slider.min=bend?-115:0
    slider.max=bend?115:duration
    slider.step=bend?1:.001
    slider.value=this.advance
    show('bend-axis',bend)
    const play=$('rig-trial-play')
    play.querySelector('i').innerHTML=icon(this.playing?'pause':'play')
    play.setAttribute('aria-label',this.playing?'Pause rig test':'Play rig test')
    this.readTime()
  }
  readTime(){
    $('trial-value').textContent=this.test==='rest'?Math.round(this.advance)+'°':this.advance.toFixed(2)+' s'
    $('rig-scrub').value=String(this.advance)
  }
  rest(){
    this.playing=false
    this.test='rest';this.advance=0;this.phase=0
    this.act=null
    this.v.action=null
    this.v.mixer?.stopAllAction()
    this.v.setReference(null)
    $('rig-trial-mode').value='rest'
    this.e.originalOff()
    this.testControls();this.pose()
  }
  toggle(){
    this.playing=!this.playing
    if(this.test==='rest'&&this.playing)this.phase=Math.asin(THREE.MathUtils.clamp(this.advance/65,-1,1))
    this.testControls()
  }
  step(dt){
    if(!this.playing)return
    if(this.test==='rest'){
      this.phase+=dt*2.7
      this.advance=Math.sin(this.phase)*65
    }else this.advance=(this.advance+dt)%this.v.clips[+this.test].duration
    this.readTime();this.pose()
  }
  pose(){
    const changes=this.e.compare?new Map():this.delta
    const zero=new V()
    const v=this.v
    v.mixer?.stopAllAction()
    for(const j of this.nodes.values()){
      j.bone.position.copy(j.rest.position)
      j.bone.quaternion.copy(j.rest.quaternion)
      j.bone.scale.copy(j.rest.scale)
    }
    if(this.act){
      this.act.reset().play();this.act.paused=true
      this.act.time=Math.min(this.act.getClip().duration-1.e-6,this.advance)
      v.mixer.update(0)
    }
    for(const j of this.nodes.values()){
      const difference=(changes.get(j.node)||zero).clone().sub(changes.get(j.parent?.node)||zero)
      j.bone.position.add(difference.applyMatrix3(this.points.get(j.node).toParent))
    }
    for(const {id,inverse,base} of this.joints){
      const offset=changes.get(id)
      if(!offset){inverse.copy(base);continue}
      const original=this.points.get(id).world
      const moved=original.clone().setPosition(this.points.get(id).base.clone().add(offset))
      inverse.copy(moved.invert().multiply(original).multiply(base))
    }
    if(!this.act&&this.advance){
      const axis=new V()
      axis[$('bend-axis').value.toLowerCase()]=1
      this.e.joint.bone.rotateOnAxis(axis,this.advance*Math.PI/180)
    }
    v.root.updateMatrixWorld(true)
    this.e.updateId++
    v.dirty=true
  }
  refresh(){
    const count=this.delta.size
    this.e.dirty=count>0
    $('pivot-summary').textContent=count?count+(count===1?' pivot moved':' pivots moved'):'Rest pose · '+this.nodes.size+' joints'
    $('save-pivots').disabled=!count&&!$('rig-presets').checked
    $('reset-pivot').disabled=!this.delta.has(this.e.joint.node)
    $('undo').disabled=!this.past.length
    $('redo').disabled=!this.future.length
    $('compare').disabled=!count
    $('editor-size').querySelector('span').textContent=(count?'≈ ':'')+(this.model.sizes[this.model.active_glb]/1048576).toFixed(1)+' MB'
    setCoords(this.position(this.e.joint.node))
    this.pose()
  }
  copy(){return new Map([...this.delta].map(([id,d])=>[id,d.clone()]))}
  snapshot(){
    this.past.push(this.copy())
    if(this.past.length>64)this.past.shift()
    this.future=[]
  }
  undo(redo){
    const src=redo?this.future:this.past,dst=redo?this.past:this.future
    if(!src.length)return
    this.e.originalOff()
    dst.push(this.copy());this.delta=src.pop();this.refresh()
  }
  move(p,initial){
    const j=this.e.joint
    const d=p.clone().sub(this.points.get(j.node).base).sub(initial.get(j.node)||new V())
    const apply=(joint,amount)=>{
      const v=(initial.get(joint.node)||new V()).clone().add(amount)
      if(v.length()<1.e-8)this.delta.delete(joint.node)
      else this.delta.set(joint.node,v)
      if($('rig-chain').checked){
        for(const child of joint.bone.children){
          const next=this.e.byBone.get(child)
          if(next)apply(next,amount)
        }
      }
    }
    apply(j,d)
    const other=this.points.get(j.node).mirror
    if(other&&$('rig-mirror').checked)apply(other,new V(-d.x,d.y,d.z))
    this.e.originalOff();this.refresh()
  }
  start(event,j,part){
    if(event.button!==0||this.e.dragging)return
    event.preventDefault();event.stopPropagation()
    if(this.test!=='rest'||this.advance||this.playing||this.e.compare){
      this.rest();this.e.notice('Back in the rest pose. Drag the pivot to place it.')
      if(this.e.joint!==j)this.e.select(j.node)
      return
    }
    if(this.e.joint!==j)this.e.select(j.node)
    this.beginDrag(event,part)
    event.currentTarget.setPointerCapture(event.pointerId)
    this.v.controls.enabled=false
  }
  beginDrag(event,part){
    const e=this.e
    const position=point(e.joint.bone)
    const plane=new THREE.Plane().setFromNormalAndCoplanarPoint(this.v.camera.getWorldDirection(new V()),position)
    e.dragging={pointer:event.pointerId,x:event.clientX,y:event.clientY,plane,position,mode:'move',initial:this.copy()}
    e.gizmo.start(e.dragging,part)
    const hit=e.target(event)
    e.dragging.offset=hit?position.clone().sub(hit):new V()
  }
  nudge(part,sign){
    if(this.e.dragging)return
    this.rest()
    const event={pointerId:-1,clientX:0,clientY:0}
    this.beginDrag(event,part)
    this.drag(event,part.units*sign)
    this.endDrag(event)
  }
  drag(event,step){
    const e=this.e,d=e.dragging
    if(!d||event.pointerId!==d.pointer)return
    if(step===undefined&&!d.changed&&Math.hypot(event.clientX-d.x,event.clientY-d.y)<2)return
    const target=d.part?d.position.clone().addScaledVector(d.axis,step??e.gizmo.delta(d,event)):e.target(event)?.add(d.offset)
    if(!target)return
    if(!d.part&&event.shiftKey)target.lerp(d.position,.9)
    if(!d.changed){this.snapshot();d.changed=true}
    const pos=this.root.worldToLocal(target)
    this.move(pos,d.initial)
    if(d.part)e.gizmo.showAmount(d.part.name+'  '+round(pos[d.part.name.toLowerCase()]))
  }
  endDrag(event){
    const e=this.e,d=e.dragging
    if(!d||event.pointerId!==d.pointer)return
    e.dragging=null
    e.gizmo.highlight(null);e.gizmo.showAmount('')
    this.v.controls.enabled=true
    if(event.type==='pointercancel'&&d.changed)this.undo(false)
  }
  async save(){
    const save=$('save-pivots')
    if(save.disabled)return
    save.disabled=true
    this.playing=false;this.testControls()
    const data={revision:this.model.revision,presets:$('rig-presets').checked,
      joints:[...this.delta.keys()].map(node=>({node,position:this.position(node).toArray()}))}
    try{
      const result=await this.e.api('models/'+this.model.id+'/rig_edit',data)
      if(this.e.binding===this)this.e.close(result)
    }catch(error){this.e.notice(error.message);save.disabled=false}
  }
  close(){
    this.playing=false;this.v.mixer?.stopAllAction()
    for(const [skin,original] of this.originals)skin.boneInverses.forEach((m,i)=>m.copy(original[i]))
    document.body.classList.remove('binding')
    $('editor-header').querySelector('div span').textContent='Motion editor'
    show('rig-trial',false);show('pivot-panel',false)
    show('save-clip',true);show('save-pivots',false)
    this.e.gizmo.showAmount('')
    this.e.dirty=false
  }
}
