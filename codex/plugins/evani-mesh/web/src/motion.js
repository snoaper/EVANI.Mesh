import * as THREE from 'three'

// These frame-space curves are also evaluated in backend/emesh/layers.py on export.
const clamp=THREE.MathUtils.clamp
const ease=t=>t*t*(3-2*t)
const quat=k=>new THREE.Quaternion().fromArray(k.rotation).normalize()
const modes=['rotate','move','pin','translate']
export const control=(owner,mode)=>owner+'/'+mode

export function hold(k,end){
  if(k.scope==='clip')return [0,end]
  if(k.scope==='from')return [k.frame,end]
  if(k.scope==='range')return [k.start,k.stop]
  return [k.frame,k.frame]
}

export function makeCurve(keys,end,position=false){
  const read=k=>position?new THREE.Vector3().fromArray(k.translation):quat(k)
  const mix=(a,b,t)=>position?a.lerp(b,t):a.slerp(b,t)
  const sorted=[...keys].sort((a,b)=>a.frame-b.frame)
  const base=[],overrides=[]
  let previous=-1
  for(const key of sorted){
    if(key.scope==='clip'||(!key.scope&&!key.blend)){
      base.push({frame:key.frame,q:read(key)})
      continue
    }
    const [a,b]=hold(key,end)
    overrides.push({a:Math.max(a,previous+1),b,left:Math.max(previous,a-key.blend),right:b+key.blend,q:read(key)})
    previous=key.frame
  }
  return frame=>{
    let q=position?new THREE.Vector3():new THREE.Quaternion()
    if(base.length){
      const i=base.findIndex(k=>frame<=k.frame)
      q.copy(base[i<0?base.length-1:Math.max(i-1,0)].q)
      if(i>0)mix(q,base[i].q,ease((frame-base[i-1].frame)/(base[i].frame-base[i-1].frame)))
    }
    for(const {a,b,left,right,q:target} of overrides){
      if(frame<left||frame>right)continue
      const amount=frame<a?(frame-left)/(a-left):frame>b?(right-frame)/(right-b):1
      mix(q,target,ease(amount))
    }
    return q
  }
}

export function curvesFor(keys,end){
  const groups=new Map()
  for(const k of keys){
    const id=control(k.owner,k.mode)
    if(!groups.has(id))groups.set(id,[])
    groups.get(id).push(k)
  }
  const entries=[...groups].map(([id,items])=>({
    ...items[0],id,sample:makeCurve(items,end,items[0].mode==='translate'),
    upperSample:items.some(k=>k.upper)?makeCurve(items.map(k=>({...k,rotation:k.upper||[0,0,0,1]})),end):null
  })).sort((a,b)=>modes.indexOf(a.mode)-modes.indexOf(b.mode)||a.node-b.node||a.owner-b.owner)
  return new Map(entries.map(c=>[c.id,c]))
}

// Keep the end joint on its animated path, including its world orientation.
// The rotation encoded about X is just the signed swivel. The actual axis moves.
export function applySwivel(upper,bend,tip,angle){
  const axis=tip.position.clone().multiply(bend.scale).applyQuaternion(bend.quaternion)
    .add(bend.position).multiply(upper.scale)
  if(axis.lengthSq()<1e-18)return
  const turn=new THREE.Quaternion().setFromAxisAngle(axis.normalize(),angle)
  upper.quaternion.multiply(turn).normalize()
  tip.quaternion.premultiply(bend.quaternion.clone().invert().multiply(turn.invert()).multiply(bend.quaternion)).normalize()
}

export function applyCurves(nodes,curves,frame){
  for(const c of curves.values()){
    const q=c.sample(frame),bone=nodes.get(c.node).bone
    if(c.mode==='translate'){bone.position.add(q);continue}
    if(c.upperSample)bone.parent.quaternion.multiply(c.upperSample(frame)).normalize()
    if(c.mode==='pin'){
      applySwivel(bone,nodes.get(c.owner).bone,nodes.get(c.tip).bone,2*Math.atan2(q.x,q.w))
    }else{
      bone.quaternion.multiply(q).normalize()
    }
  }
}

export function swivelAngle(a,b,c,goal){
  const axis=c.clone().sub(a)
  if(axis.lengthSq()<1e-12)return null
  axis.normalize()
  const radial=p=>{
    const v=p.clone().sub(a)
    return v.addScaledVector(axis,-v.dot(axis))
  }
  const x=radial(b),y=radial(goal)
  if(x.lengthSq()<1e-10||y.lengthSq()<1e-10)return null
  return Math.atan2(axis.dot(x.clone().cross(y)),x.dot(y))
}

// Piecewise-linear monotone warp. Each point stores [output frame, source frame].
// Shift acts after the warp. At the ends, hold the nearest available sample.
export function frameMap(row,end,inverse=false){
  if(!row)return t=>t
  const anchors=[[0,0],...row.points,[end,end]]
  const a=inverse?1:0,b=1-a
  return t=>{
    const x=clamp(t-(inverse?0:row.shift),0,end)
    let l=0,r=anchors.length-1
    while(r-l>1){
      const m=(l+r)>>1
      if(anchors[m][a]<=x)l=m
      else r=m
    }
    const p=anchors[l],q=anchors[r]
    return p[b]+(q[b]-p[b])*(x-p[a])/(q[a]-p[a])+(inverse?row.shift:0)
  }
}

export function timedTracks(timing,rows,end){
  return timing.map(t=>({row:rows.get(t.node),map:frameMap(t,end)}))
}

export function sampleTimed(tracks,frame,secondsPerFrame){
  for(const {row,map} of tracks){
    const time=map(frame)*secondsPerFrame
    for(const {prop,sampler} of row.inputs)row.joint.bone[prop].fromArray(sampler.evaluate(time))
  }
}

// Build the dope sheet from source tracks (including constant channels), not just
// the keys created in this session. Keep all distinct key times at subframe precision.
export function sourceRows(clip,nodes,end,duration){
  const rows=new Map(),names=new Map()
  for(const j of nodes.values()){
    const row={joint:j,inputs:[],samples:new Set(),motion:new Float32Array(end+1),
      inherited:new Uint8Array(end+1),world:new THREE.Matrix4()}
    rows.set(j.node,row)
    names.set(j.bone.name,row)
    names.set(j.bone.uuid,row)
  }
  for(const track of clip?.tracks||[]){
    const binding=THREE.PropertyBinding.parseTrackName(track.name)
    const row=names.get(binding.nodeName),prop=binding.propertyName
    if(!row||!['quaternion','position','scale'].includes(prop))continue
    for(const t of track.times)row.samples.add(t*end/duration)
    row.inputs.push({prop,sampler:track.createInterpolant()})
  }
  const local=new THREE.Matrix4(),before=new THREE.Matrix4()
  const o=new THREE.Object3D()
  // The viewer traverses bones parent-first. Measure local change separately from
  // parent movement so even a hand with a constant channel has an intelligible row.
  for(const row of rows.values()){
    row.times=[...row.samples].sort((a,b)=>a-b)
    delete row.samples
    row.parent=rows.get(row.joint.parent?.node)
    row.previous=new THREE.Matrix4()
  }
  for(let f=0;f<=end;f++){
    for(const row of rows.values()){
      const rest=row.joint.rest
      o.position.copy(rest.position);o.quaternion.copy(rest.quaternion);o.scale.copy(rest.scale)
      for(const {prop,sampler} of row.inputs)o[prop].fromArray(sampler.evaluate(f*duration/end))
      local.compose(o.position,o.quaternion,o.scale)
      before.copy(row.world)
      if(row.parent)row.world.multiplyMatrices(row.parent.world,local)
      else row.world.copy(local)
      if(f){
        let diff=0,world=0
        for(let i=0;i<16;i++){
          diff=Math.max(diff,Math.abs(row.previous.elements[i]-local.elements[i]))
          world=Math.max(world,Math.abs(before.elements[i]-row.world.elements[i]))
        }
        if(diff>1e-6)row.motion[f]=diff
        else if(world>1e-6)row.inherited[f]=1
      }
      row.previous.copy(local)
    }
  }
  for(const row of rows.values()){
    row.peak=row.motion.reduce((a,b)=>Math.max(a,b),0)
    row.moves=!!row.peak||row.inherited.some(x=>x)
    row.beats=[]
    for(let i=1;i<end;i++){
      const v=row.motion[i]
      if(v>row.peak*.08&&v>=row.motion[i-1]&&v>row.motion[i+1])row.beats.push(i)
    }
    delete row.world;delete row.previous;delete row.parent
  }
  return rows
}

// A GLB from outside the application is untrusted. Only restore an edit layer
// when it references a compatible earlier clip and a real chain on this rig.
export function readEdits(clips,index,nodes,end){
  const raw=clips[index]?.edits
  if(!raw||raw.version!==1||raw.frames!==end)return null
  const src=raw.source
  if(src!==null&&(!Number.isInteger(src)||src<0||src>=index||clips[src]?.name!==raw.sourceName||
    Math.abs(clips[src].duration-clips[index].duration)>1e-4))return null
  if(!Array.isArray(raw.keys)||raw.keys.length>5000||!Array.isArray(raw.timing)||raw.timing.length>512)return null
  const valid=f=>Number.isInteger(f)&&f>=0&&f<=end
  const seen=new Set(),keys=[],timing=[]
  for(const k of raw.keys){
    if(!k||!valid(k.frame)||!nodes.has(k.owner)||!nodes.has(k.node)||!modes.includes(k.mode)||
      !Array.isArray(k.rotation)||k.rotation.length!==4||!k.rotation.every(Number.isFinite)||
      Math.abs(Math.hypot(...k.rotation)-1)>1e-4||!['clip','from','range','nearby'].includes(k.scope)||
      !Number.isInteger(k.blend)||k.blend<0||k.blend>3600)return null
    if(['rotate','translate'].includes(k.mode)?k.owner!==k.node:nodes.get(k.owner).parent?.node!==k.node)return null
    if(k.mode==='translate'&&(nodes.get(k.node).parent||!Array.isArray(k.translation)||k.translation.length!==3||!k.translation.every(Number.isFinite)))return null
    if(k.upper&&(k.mode!=='move'||!nodes.get(k.node).parent||!Array.isArray(k.upper)||k.upper.length!==4||!k.upper.every(Number.isFinite)||Math.abs(Math.hypot(...k.upper)-1)>1.e-4))return null
    if(k.mode==='pin'&&nodes.get(k.tip)?.parent?.node!==k.owner)return null
    if(k.scope==='range'&&(!valid(k.start)||!valid(k.stop)||k.start>k.frame||k.stop<k.frame))return null
    const id=control(k.owner,k.mode)+'/'+k.frame
    if(seen.has(id))return null
    seen.add(id)
    const {node,frame,owner,mode,tip,rotation,blend,scope,start,stop}=k
    keys.push({node,frame,owner,mode,tip,rotation:[...rotation],blend,scope,start,stop,
      upper:k.upper?[...k.upper]:undefined,translation:mode==='translate'?[...k.translation]:undefined})
  }
  for(const row of raw.timing){
    if(!row||!nodes.has(row.node)||seen.has(row.node)||!Number.isInteger(row.shift)||Math.abs(row.shift)>=end||
       !Array.isArray(row.points)||row.points.length>end)return null
    let x=0,y=0
    for(const pair of row.points){
      if(!Array.isArray(pair)||pair.length!==2||!valid(pair[0])||!Number.isFinite(pair[1])||
          pair[0]<=x||pair[1]<=y||pair[0]>=end||pair[1]>=end)return null
      ;[x,y]=pair
    }
    seen.add(row.node)
    timing.push({node:row.node,shift:row.shift,points:row.points.map(p=>[...p])})
  }
  if(raw.interaction){
    if(src!==null||!['stairs','door','car_door'].includes(raw.interaction.kind)||
       !Array.isArray(raw.base)||!raw.base.length||raw.base.length>128)return null
    for(const t of raw.base){
      if(!t||!nodes.has(t.node)||!['translation','rotation'].includes(t.path)||!Array.isArray(t.values)||
        t.values.length!==(end+1)*(t.path==='rotation'?4:3)||!t.values.every(Number.isFinite))return null
    }
    const options={}
    for(const k of ['kind','side','steps','rise','depth','gait','angle','direction','handle_height','reach','seconds']){
      const v=raw.interaction[k]
      if(typeof v==='number'||typeof v==='string'||v===null)options[k]=v
    }
    return {source:src,keys,timing,base:raw.base,options}
  }
  if(src===null&&(timing.length||Math.abs(clips[index].duration-2)>1.e-4))return null
  return {source:src,keys,timing}
}
