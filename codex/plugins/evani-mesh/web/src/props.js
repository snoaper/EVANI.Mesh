import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js'

const vector = a => Array.isArray(a) && a.length===3 && a.every(x=>Number.isFinite(x) && Math.abs(x)<10000)
export function sceneSpec(data){
  if (!data || data.version!==1 || !['door','car_door','stairs'].includes(data.kind))return null
  if (![data.focus,data.eye,data.pivot].every(vector) || !(data.span>0&&data.span<10000))return null
  if(!Array.isArray(data.parts)||data.parts.length>128||data.parts.some(p=>![p.p,p.s,p.r].every(vector)||!/^#[\da-f]{6}$/i.test(p.c)))return null
  if(!Array.isArray(data.times)||!Array.isArray(data.angles)||data.times.length>4000||
      data.times.length!==data.angles.length||!data.times.every(Number.isFinite)||!data.angles.every(Number.isFinite))return null
  return data
}

export function buildProps(root,spec) {
  const group=new THREE.Group(), pivot=new THREE.Group()
  group.name='Interaction props'
  group.add(pivot)
  pivot.position.set(...spec.pivot)
  if(!spec.baked)for(const p of spec.parts){
    let geometry
    if(p.shape==='cylinder'){
      geometry=new THREE.CylinderGeometry(.5,.5,1,32)
      geometry.rotateX(Math.PI*.5); geometry.scale(...p.s)
    }else if(p.shape==='round'){
      geometry=new THREE.SphereGeometry(.5,24,16)
      geometry.scale(...p.s)
    }else{
      geometry=new RoundedBoxGeometry(...p.s,2,Math.min(...p.s)*.115)
    }
    const material=new THREE.MeshStandardMaterial({color:p.c,metalness:.18,roughness:.55})
    const part=new THREE.Mesh(geometry,material)
    part.userData.reference=true
    part.position.set(...p.p)
    part.rotation.set(...p.r.map(a=>THREE.MathUtils.degToRad(a)))
    part.receiveShadow=true;part.castShadow=true
    ;(p.g==='hinge'?pivot:group).add(part)
  }
  root.add(group)
  return {
    spec,group,pivot,
    update(time){
      const t=spec.times,a=spec.angles
      if(t.length<2||!group.visible)return
      const n=THREE.MathUtils.clamp(Math.floor(time/(t[t.length-1]||1)*(t.length-1)),0,t.length-2)
      const u=THREE.MathUtils.clamp((time-t[n])/(t[n+1]-t[n]||1),0,1)
      pivot.rotation.y=THREE.MathUtils.lerp(a[n],a[n+1],u)
    },
    clear(){
      root.remove(group)
      group.traverse(o=>{o.geometry?.dispose();o.material?.dispose()})
    }
  }
}
