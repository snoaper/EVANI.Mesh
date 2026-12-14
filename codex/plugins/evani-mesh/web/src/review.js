import * as THREE from 'three'

// Evaluate the same four-weight linear blend as the viewer's vertex shader.
// Only the active review mode runs. Never write into the GLB's materials.
function prepare(mesh,modelHeight) {
  const geo=mesh.geometry
  const p=geo.attributes.position,j=geo.attributes.skinIndex,w=geo.attributes.skinWeight
  if(!mesh.isSkinnedMesh || !j || !w || !p || p.count>550000)return null
  const pos=new Float32Array(p.count*3)
  const joints=new Uint16Array(p.count*4)
  const weights=new Float32Array(p.count*4)
  let min=Infinity,max=-Infinity
  for(let n=0;n<p.count;n++){
    const i=3*n
    pos[i]=p.getX(n);pos[i+1]=p.getY(n);pos[i+2]=p.getZ(n)
    min=Math.min(min,pos[i+1]);max=Math.max(max,pos[i+1])
    for(let k=0;k<4;k++){
      joints[n*4+k]=j.getComponent(n,k)
      weights[n*4+k]=w.getComponent(n,k)
    }
  }
  const height=Math.max(1e-6,max-min,modelHeight)
  const indices=geo.index?.array||Uint32Array.from({length:p.count},(_,i)=>i)
  const edges=new Float32Array(indices.length)
  for(let i=0;i<edges.length;i++){
    const a=indices[i]*3,b=indices[i%3===2?i-2:i+1]*3
    edges[i]=Math.hypot(pos[a]-pos[b],pos[a+1]-pos[b+1],pos[a+2]-pos[b+2])
  }
  const colors=new THREE.BufferAttribute(new Float32Array(p.count*3),3)
  colors.setUsage(THREE.DynamicDrawUsage)
  const oldColor=geo.attributes.color
  const oldMaterial=mesh.material
  const material=new THREE.MeshStandardMaterial({vertexColors:true,roughness:.89,metalness:0,side:THREE.DoubleSide})
  geo.setAttribute('color',colors)
  mesh.material=material
  const matrices=mesh.skeleton.bones.map(()=>new THREE.Matrix4())
  const posed=new Float32Array(pos.length)
  const amount=new Float32Array(p.count)
  function stretch(){
    for(let i=0;i<matrices.length;i++) {
      matrices[i].copy(mesh.bindMatrixInverse).multiply(mesh.skeleton.bones[i].matrixWorld)
        .multiply(mesh.skeleton.boneInverses[i]).multiply(mesh.bindMatrix)
    }
    for(let n=0;n<p.count;n++){
      const i=3*n, x=pos[i],y=pos[i+1],z=pos[i+2]
      let vx=0,vy=0,vz=0
      for(let k=4*n;k<4*n+4;k++) {
        const weight=weights[k]
        if(weight===0)continue
        const m=matrices[joints[k]].elements
        vx+=(m[0]*x+m[4]*y+m[8]*z+m[12])*weight
        vy+=(m[1]*x+m[5]*y+m[9]*z+m[13])*weight
        vz+=(m[2]*x+m[6]*y+m[10]*z+m[14])*weight
      }
      posed[i]=vx;posed[i+1]=vy;posed[i+2]=vz
    }
    amount.fill(0)
    for(let i=0;i<indices.length;i++) {
      const first=indices[i],second=indices[i%3===2?i-2:i+1]
      const a=first*3,b=second*3,len=edges[i]
      if(len<height*.00025)continue
      const x=posed[a]-posed[b],y=posed[a+1]-posed[b+1],z=posed[a+2]-posed[b+2]
      const d=Math.sqrt(x*x+y*y+z*z)
      const t=Math.min(1,(d-len)/(.008*height),(d/len-1.1)/1.4)
      if(t>0){amount[first]=Math.max(amount[first],t);amount[second]=Math.max(amount[second],t)}
    }
  }
  function influence(bone) {
    const index=mesh.skeleton.bones.indexOf(bone)
    amount.fill(0)
    for(let i=0;i<joints.length;i++) if(joints[i]===index)amount[i>>2]+=weights[i]
  }
  return {
    paint(mode,bone) {
      if(mode==='stretch')stretch()
      else influence(bone)
      let severe=0
      for(let i=0;i<amount.length;i++){
        const t=amount[i],j=i*3
        if(t>.999)severe++
        colors.array[j]=.048+.95*Math.min(1,t*1.65)
        colors.array[j+1]=.097+.52*Math.min(t,1-t)*2
        colors.array[j+2]=.17*(1-t)+.014
      }
      colors.needsUpdate=true
      return severe
    },
    clear(){
      mesh.material=oldMaterial
      if(oldColor)geo.setAttribute('color',oldColor)
      else geo.deleteAttribute('color')
      material.dispose()
    }
  }
}

export class Review {
  constructor(viewer){
    this.v=viewer;this.items=[];this.mode='normal';this.last=0;this.key=''
  }
  set(mode) {
    this.clear()
    if(mode==='normal')return
    this.mode=mode
    const bounds=new THREE.Box3()
    for (const {mesh} of this.v.parts){
      if(!mesh.isSkinnedMesh)continue
      if(!mesh.geometry.boundingBox)mesh.geometry.computeBoundingBox()
      bounds.union(mesh.geometry.boundingBox)
    }
    const height=bounds.getSize(new THREE.Vector3()).y
    this.items=this.v.parts.map(p=>prepare(p.mesh,height)).filter(Boolean)
    this.v.dirty=true
  }
  update(joint,frame,playing,revision){
    if(this.mode==='normal')return
    const key=this.mode==='weights'?String(joint.node):frame+'/'+revision
    if(key===this.key || (playing&&performance.now()-this.last<80))return
    this.key=key;this.last=performance.now()
    const severe=this.items.reduce((sum,item)=>sum+item.paint(this.mode,joint.bone),0)
    const label=document.getElementById('review-text')
    label.textContent=!this.items.length?'Review needs a skinned part under 550k vertices.':
      this.mode==='weights'?joint.name+' · red is full weight':severe.toLocaleString('en-US')+' vertices at severe stretch'
  }
  clear(){
    this.items.forEach(item=>item.clear())
    this.items=[]; this.mode='normal';this.key=''
    this.v.dirty=true
  }
}
