import * as THREE from 'three'

const $=id=>document.getElementById(id)
const V=THREE.Vector3
const axes=[new V(1,0,0),new V(0,1,0),new V(0,0,1)]
const clamp=THREE.MathUtils.clamp
const TAU=Math.PI*2
const screen=(v,camera,r)=>{
  const p=v.clone().project(camera)
  return new THREE.Vector2((p.x+1)*r.width/2,(1-p.y)*r.height/2)
}
const str=v=>v.x.toFixed(2)+' '+v.y.toFixed(2)
const worldQ=o=>o.getWorldQuaternion(new THREE.Quaternion())
const point=o=>o.getWorldPosition(new THREE.Vector3())

function path(cls,color){
  const node=document.createElementNS('http://www.w3.org/2000/svg','path')
  node.setAttribute('class',cls)
  node.setAttribute('stroke',color)
  $('axis-lines').append(node)
  return node
}

export function twoBoneTarget(a,b,c,goal){
  const upper=a.distanceTo(b),lower=b.distanceTo(c)
  if(upper<1e-6||lower<1e-6)return null
  const direction=goal.clone().sub(a)
  if(direction.lengthSq()<1e-12)return null
  const d=clamp(direction.length(),Math.abs(upper-lower)+1e-7,upper+lower-1e-7)
  const axis=direction.normalize()
  const distance=(upper*upper-lower*lower+d*d)/(2*d)
  const height=Math.sqrt(Math.max(0,upper*upper-distance*distance))
  // Transport the original bend plane instead of picking an arbitrary new pole.
  const prev=c.clone().sub(a).normalize()
  const pole=b.clone().sub(a)
  pole.addScaledVector(prev,-prev.dot(pole))
  if(pole.lengthSq()<1e-12){
    pole.copy(Math.abs(prev.z)<.9?axes[2]:axes[0])
    pole.addScaledVector(prev,-prev.dot(pole))
  }
  pole.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(prev,axis))
  return {bend:a.clone().addScaledVector(axis,distance).addScaledVector(pole.normalize(),height),
    tip:a.clone().addScaledVector(axis,d),limited:Math.abs(d-goal.distanceTo(a))>.00001}
}

// Project true 3D axes onto the viewport. The extra letter caps remain usable
// when a ring is nearly edge-on or the user is looking down a move axis.
export class Gizmo{
  constructor(editor){
    this.e=editor
    this.parts=axes.map((_,i)=>{
      const name='XYZ'[i],color='var(--'+name.toLowerCase()+')'
      const back=path('axis-stroke axis-back',color)
      const line=path('axis-stroke',color)
      const hit=path('axis-hit','transparent')
      const cap=document.createElement('button')
      cap.className='axis-cap'
      cap.style.setProperty('--axis',color)
      cap.textContent=name
      $('joint-axes').append(cap)
      const item={i,name,cap,back,line,hit}
      for(const el of [hit,cap]){
        el.onpointerdown=ev=>editor.start(ev,editor.joint,item)
        el.onpointermove=ev=>editor.drag(ev)
        el.onpointerup=el.onpointercancel=ev=>editor.endDrag(ev)
        el.onpointerenter=()=>this.highlight(item)
        el.onpointerleave=()=>this.highlight(null)
      }
      cap.onkeydown=ev=>{
        if(!['ArrowLeft','ArrowUp','ArrowDown','ArrowRight'].includes(ev.key))return
        ev.preventDefault();ev.stopPropagation()
        const sign=['ArrowUp','ArrowRight'].includes(ev.key)?1:-1
        editor.nudge(item,sign*(ev.shiftKey ? .1 : 1))
      }
      return item
    })
    $('axis-space').onchange=()=>{
      this.e.v.dirty=true
      this.e.mode(this.e.editMode)
    }
  }
  highlight(part){
    const active=this.e.dragging?.part||part
    for(const obj of this.parts){
      obj.line.classList.toggle('active',obj===active)
      obj.cap.classList.toggle('active',obj===active)
    }
  }
  showAmount(value){
    $('axis-value').hidden=!value
    $('axis-value').textContent=value||''
  }
  draw(j,camera,r){
    const enabled=!this.e.author&&!this.e.playing&&!j.button.hidden
    $('axis-toolbar').hidden=!enabled
    const visible=enabled&&$('axis-space').value!=='off'
    $('joint-axes').hidden=!visible
    if(!visible)return 0
    const rotate=this.e.editMode==='rotate'
    const origin=point(j.bone)
    const center=screen(origin,camera,r)
    const depth=-origin.clone().applyMatrix4(camera.matrixWorldInverse).z
    const scale=2*depth*Math.tan(camera.fov*Math.PI/360)/(camera.zoom*r.height)
    const radius=clamp(Math.min(r.width,r.height)*.145,42,72)
    const q=worldQ($('axis-space').value==='local'?j.bone:this.e.v.root.children[0])
    const vectors=axes.map(a=>a.clone().applyQuaternion(q))
    const occupied=[]
    const joints=[...this.e.nodes.values()].filter(b=>b!==j&&!b.button.hidden)
    const clearance=p=>{
      let nearest=Infinity
      for(const b of joints)nearest=Math.min(nearest,Math.hypot(b.x-p.x,b.y-p.y))
      return nearest
    }
    for(const item of this.parts){
      const {i,name,hit,cap,line,back}=item
      const axis=vectors[i]
      const title=(rotate?'Rotate around ':'Move along ')+name+' axis'
      if(cap.getAttribute('aria-label')!==title){
        cap.title=title+' · Shift for fine adjustment'
        cap.setAttribute('aria-label',title)
      }
      let xy,front='',hidden='',tangent
      if(!rotate){
        const direction=screen(origin.clone().addScaledVector(axis,scale*radius),camera,r).sub(center)
        const extent=direction.length()
        if(extent<radius*.13)direction.set(0,axis.dot(camera.getWorldDirection(new V()))>0?1:-1)
        direction.normalize()
        let unit=direction.clone(),best=-Infinity
        const length=clamp(extent,.74*radius,1.12*radius)
        // Prefer changing the shaft length to covering a neighboring joint.
        // An edge-on axis can use a short fan to stay separable from the others.
        for(const a of [0,.48,-.48,.95,-.95,Math.PI]){
          const dir=direction.clone().rotateAround(new THREE.Vector2(),a)
          for(const extra of [0,24,-24,43,-42]){
            const reach=length+11+extra
            if(reach<38)continue
            const p=center.clone().addScaledVector(dir,reach)
            const edge=Math.min(p.x,p.y,r.width-p.x,r.height-p.y)
            let score=-Math.abs(extra)-Math.abs(a)*125
            score-=Math.max(0,22-clearance(p))*42
            score-=Math.max(0,13-edge)*60
            if(occupied.some(prev=>prev.distanceTo(p)<25))score-=650
            if(score>best){best=score;xy=p;unit=dir}
          }
          if(best>=-43)break
        }
        // If depth is foreshortened, give that cap a stable drag direction.
        item.direction=unit
        item.units=scale/clamp(extent/radius,.50,1.25)
        const start=center.clone().addScaledVector(unit,14)
        const tip=xy.clone().addScaledVector(unit,-12)
        const wing=tip.clone().addScaledVector(unit,-7)
        const perp=new THREE.Vector2(-unit.y,unit.x)
        front='M'+str(start)+'L'+str(tip)+'M'+str(wing.clone().addScaledVector(perp,3.8))+'L'+str(tip)+'L'+str(wing.clone().addScaledVector(perp,-3.8))
      }else{
        const a=vectors[(i+1)%3],b=vectors[(i+2)%3]
        const eye=camera.position.clone().sub(origin).normalize()
        const preferred=[[-.42,-.9],[.95,.28],[-.86,.52]][i]
        let prev,score=-Infinity
        for(let n=0;n<=80;n++){
          const theta=n/80*TAU
          const v=a.clone().multiplyScalar(Math.cos(theta)).addScaledVector(b,Math.sin(theta))
          const at=origin.clone().addScaledVector(v,radius*scale)
          const projected=screen(at,camera,r)
          const depth=v.dot(eye)
          if(prev){
            const segment='M'+str(prev)+'L'+str(projected)
            if(depth<-.03)hidden+=segment
            else front+=segment
          }
          prev=projected
          const d=projected.clone().sub(center)
          const edge=Math.min(projected.x,projected.y,r.width-projected.x,r.height-projected.y)<14
          const overlap=occupied.some(p=>p.distanceTo(projected)<24)
          const rank=(d.x*preferred[0]+d.y*preferred[1]+d.length()*.97)/radius+depth*.22-
            (edge?5:0)-(overlap?6:0)-Math.max(0,22-clearance(projected))*.7
          if(rank>score){
            score=rank;xy=projected
            tangent=screen(at.clone().addScaledVector(axis.clone().cross(v),scale*radius),camera,r).sub(projected)
          }
        }
        if(tangent.length()<radius*.28)tangent.set(-axis.clone().applyQuaternion(camera.quaternion.clone().invert()).y,-axis.clone().applyQuaternion(camera.quaternion.clone().invert()).x)
        item.tangent=tangent.normalize()
        item.units=1/radius
      }
      item.axis=axis
      item.center=center
      item.radius=radius
      occupied.push(xy)
      cap.style.transform='translate('+xy.x+'px,'+xy.y+'px)'
      line.setAttribute('d',front)
      back.setAttribute('d',hidden)
      hit.setAttribute('d',front+hidden)
    }
    return radius+28
  }
  start(d,part){
    this.highlight(part)
    if(!part)return
    d.part=part
    d.axis=part.axis.clone()
    d.direction=(d.mode==='rotate'?part.tangent:part.direction).clone()
    d.units=part.units
    if(d.mode!=='rotate')return
    const rect=$('handles').getBoundingClientRect()
    d.center=part.center.clone().add(new THREE.Vector2(rect.left,rect.top))
    const start=new THREE.Vector2(d.x,d.y).sub(d.center)
    const view=this.e.v.camera.position.clone().sub(d.position).normalize()
    d.facing=view.dot(d.axis)
    if(Math.abs(d.facing)>.14&&start.length()>8){
      // Use ray-plane intersections rather than screen angles on foreshortened rings.
      d.ringPlane=new THREE.Plane().setFromNormalAndCoplanarPoint(d.axis,d.position)
      d.prevVector=this.ringVector(d,d.x,d.y)
      d.sum=0
    }
  }
  ringVector(d,x,y){
    const hit=this.e.target({clientX:x,clientY:y},d.ringPlane)
    if(!hit||hit.distanceToSquared(d.position)<1e-9)return null
    return hit.sub(d.position).normalize()
  }
  delta(d,event){
    const dx=event.clientX-d.x,dy=event.clientY-d.y
    const fine=event.shiftKey ? .1 : 1
    if(d.ringPlane&&d.prevVector){
      const next=this.ringVector(d,event.clientX,event.clientY)
      if(next){
        d.sum+=Math.atan2(d.axis.dot(d.prevVector.clone().cross(next)),d.prevVector.dot(next))
        d.prevVector=next
      }
      return d.sum*fine
    }
    return (dx*d.direction.x+dy*d.direction.y)*d.units*fine
  }
}
