import { icon } from './icons.js'
import { frameMap, hold } from './motion.js'

const $=id=>document.getElementById(id)
const clamp=(v,min,max)=>Math.min(max,Math.max(min,v))
function element(tag,cls,text){
  const node=document.createElement(tag)
  node.className=cls
  if(text!==undefined)node.textContent=text
  return node
}
function button(cls,name,tooltip=name){
  const el=element('button',cls)
  el.setAttribute('aria-label',name)
  el.title=tooltip
  return el
}

// Each row keeps the source channels separate from user-authored corrections.
// The canvas is a read-only drawing. Interactive keys are real focusable controls.
function paint(row,timing,end,grid){
  const {canvas}=row
  const w=Math.min(8192,Math.max(1,Math.round(row.surface.clientWidth*Math.min(devicePixelRatio,2))))
  const h=32
  if(!w)return
  const signature=[w,end,grid,JSON.stringify(timing)].join(':')
  if(row.lastPaint===signature)return
  row.lastPaint=signature
  canvas.width=w;canvas.height=h
  const ctx=canvas.getContext('2d')
  const map=frameMap(timing,end,true)
  const px=i=>map(i)*w/end
  ctx.fillStyle='#fffbef16'
  for(let f=0;f<=end;f+=grid)ctx.fillRect(Math.round(f*w/end),0,1,h)
  ctx.fillStyle='#f6ede91b';ctx.fillRect(0,h/2,w,1)
  ctx.lineWidth=2;ctx.strokeStyle='#ada29a';ctx.setLineDash([6,5]);ctx.beginPath()
  let previous=false
  for(let i=1;i<=end;i++){
    if(row.inherited[i]){
      if(!previous)ctx.moveTo(px(i-1),h/2)
      ctx.lineTo(px(i),h/2)
    }
    previous=row.inherited[i]
  }
  ctx.stroke()
  ctx.setLineDash([])
  ctx.fillStyle='#82c7ed'
  for(let i=1;i<=end;i++){
    const change=row.motion[i]
    if(!change)continue
    const a=px(i-1),b=px(i)
    const height=3+Math.sqrt(change/row.peak)*10
    ctx.globalAlpha=.5+.4*Math.sqrt(change/row.peak)
    ctx.fillRect(a,(h-height)/2,b-a+.25,height)
  }
  ctx.globalAlpha=1
  const sparse=row.times.length<Math.min(end*.6,w/12)
  // Even a constant rotation or baked per-frame sample has a source tick.
  let last=-2
  for(const time of row.times){
    const x=Math.round(px(time))
    if(x===last||x<0||x>w)continue
    last=x
    const active=row.motion[Math.round(time)]||row.motion[Math.round(time)+1]
    ctx.fillStyle=active?'#b9def9':row.peak?'#818b91':'#958b85'
    const size=sparse?7:active?6:3
    ctx.fillRect(Math.min(w-1,Math.max(0,x-(sparse?1.5:.65))),h/2-size,sparse?3:1.3,size*2)
  }
}

export class Timeline{
  constructor(editor,label){
    this.e=editor
    this.label=label
    this.pane=$('timeline')
    this.scroll=$('lane-scroll')
    this.content=$('lane-content')
    this.advanced=false
    try {this.advanced=localStorage.getItem('evani.motion.layout')==='advanced'}catch{}
    $('simple-view').onclick=()=>this.switchView(false)
    $('advanced-view').onclick=()=>this.switchView(true)
    const grip=$('resize-timeline')
    grip.onpointerdown=event=>{
      if(event.button!==0)return
      event.preventDefault()
      this.expanded=false
      this.resizing={y:event.clientY,height:this.pane.offsetHeight}
      grip.setPointerCapture(event.pointerId)
    }
    grip.onpointermove=event=>{
      if(this.resizing)this.height(this.resizing.height+this.resizing.y-event.clientY)
    }
    grip.onpointerup=grip.onpointercancel=()=>{this.resizing=null}
    grip.ondblclick=()=>{this.expanded=false;this.height(null)}
    grip.onkeydown=e=>{
      if(['ArrowUp','ArrowDown','Home','End'].includes(e.key)){
        e.preventDefault();this.expanded=false
        this.height(e.key==='Home'?0:e.key==='End'?Infinity:this.pane.offsetHeight+(e.key==='ArrowUp'?32:-32))
      }
    }
    $('expand-timeline').onclick=()=>{
      if(!this.expanded)this.oldHeight=this.customHeight
      this.expanded=!this.expanded
      this.height(this.expanded?null:this.oldHeight)
      this.select(true)
    }
    $('timeline-help').onclick=()=>$('sheet-guide').showModal()
    $('filter-tracks').onchange=()=>{this.draw();this.select(true)}
    $('zoom-timeline').onclick=()=>{
      this.zoom=this.zoom>=8?1:this.zoom*2
      this.layout()
      this.revealTime(true)
    }
    this.scroll.onpointerdown=e=>this.down(e)
    this.scroll.onpointermove=e=>this.move(e)
    this.scroll.onpointerup=e=>this.finish(e)
    this.scroll.onpointercancel=e=>this.finish(e,true)
    this.scroll.onlostpointercapture=e=>{if(e.target===this.scroll)this.finish(e)}
    const observer=new ResizeObserver(()=>{
      if(!this.e.active||!this.e.rows)return
      this.height(this.customHeight)
      this.layout()
      if(!this.gesture)this.select(true)
    })
    observer.observe(this.pane.parentElement)
    observer.observe(this.scroll)
  }
  open(){
    this.zoom=1
    this.expanded=false
    this.setView()
    this.height(this.customHeight)
    $('filter-tracks').value='all'
  }
  setView(){
    this.pane.classList.toggle('simple',!this.advanced)
    $('simple-view').setAttribute('aria-pressed',String(!this.advanced))
    $('advanced-view').setAttribute('aria-pressed',String(this.advanced))
  }
  switchView(advanced){
    if(advanced===this.advanced)return
    if(!advanced)this.savedScroll={y:this.scroll.scrollTop,x:this.scroll.scrollLeft}
    this.advanced=advanced
    try{localStorage.setItem('evani.motion.layout',advanced?'advanced':'simple')}catch{}
    this.setView()
    this.height(this.customHeight);this.layout()
    this.scroll.scrollLeft=advanced?this.savedScroll?.x||0:0
    this.scroll.scrollTop=advanced?this.savedScroll?.y||0:0
    this.select(true);this.revealTime()
    this.e.refreshControls()
    this.e.v.dirty=true
  }
  close(){
    this.gesture=null
    this.resizing=null
    $('joint-rows').replaceChildren()
    $('simple-keys').replaceChildren()
  }
  height(n){
    const space=this.pane.parentElement.clientHeight
    const small=innerWidth<=730
    if(!this.advanced){
      this.pane.style.height=Math.round(Math.min(space*.34,small?110:clamp(space*.18,125,175)))+'px'
      return
    }
    const min=Math.min(small?120:155,Math.round(space*.47))
    const max=Math.max(min,space-Math.min(small?175:245,space*.41))
    const total=($('joint-rows').childElementCount||22)*(small?19:16)+90
    const base=small?Math.max(128,space*.365):Math.min(Math.max(222,space*.48),Math.max(228,total))
    this.customHeight=n==null?null:clamp(Math.round(n),min,max)
    const size=clamp(Math.round(this.expanded?Math.max(total,space*.63):this.customHeight??base),min,max)
    this.pane.style.height=size+'px'
    const grip=$('resize-timeline')
    grip.setAttribute('aria-valuenow',size)
    grip.setAttribute('aria-valuemin',min)
    grip.setAttribute('aria-valuemax',max)
    const b=$('expand-timeline')
    b.setAttribute('aria-pressed',String(this.expanded))
    b.title=this.expanded?'Restore timeline height':'Expand timeline'
    b.setAttribute('aria-label',b.title)
  }
  load(){
    this.gesture=null
    this.zoom=1
    this.savedScroll=null
    this.scroll.scrollLeft=0;this.scroll.scrollTop=0
    const root=$('joint-rows')
    root.replaceChildren()
    const rows=this.e.rows
    $('filter-tracks').options[0].textContent='All joints'
    for(const [id,row] of rows){
      const label=this.label(row.joint.name)
      const outer=element('div','joint-row')
      outer.dataset.joint=id
      const heading=element('div','lane-name')
      const select=button('pick-row','Select '+label,label)
      select.textContent=label
      select.onclick=()=>{
        this.e.tab(false);this.e.select(id,false)
      }
      const shift=button('shift-row','Shift '+label+' motion','Drag to shift the original motion of '+label.toLowerCase())
      shift.innerHTML=icon('shift')
      shift.hidden=!row.peak
      shift.onkeydown=e=>{
        if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
          e.preventDefault()
          this.e.select(id,false)
          this.e.shift((this.e.rowTiming(id)?.shift||0)+(e.key==='ArrowRight'?1:-1))
        }
      }
      shift.onclick=e=>{if(e.detail===0){this.e.tab(false);this.e.select(id,false);$('row-shift').focus()}}
      heading.append(select,shift)
      const surface=element('div','track-surface')
      const canvas=element('canvas','source-keys')
      const marks=element('div','user-keys')
      canvas.setAttribute('role','img')
      const kind=row.peak?'Motion':row.moves?'Inherited movement':'Stationary'
      canvas.setAttribute('aria-label',label+' · '+kind+' · '+row.times.length+' source keys')
      surface.dataset.motion=row.peak?'direct':row.moves?'inherited':'still'
      surface.title=kind+' · '+row.times.length+' source keys'+(row.peak?' · Drag a beat to retime it':'')
      surface.append(canvas,marks)
      outer.append(heading,surface)
      root.append(outer)
      Object.assign(row,{outer,select,shift,surface,canvas,marks,label})
    }
    this.layout()
    this.select(true)
  }
  layout(){
    const width=this.scroll.clientWidth,side=$('row-tools').offsetWidth
    this.content.style.width=this.advanced?Math.max(width,Math.min(8192,side+Math.max(1,width-side)*this.zoom))+'px':'100%'
    $('zoom-timeline').textContent=this.zoom+'×'
    const slots=Math.max(2,Math.floor($('ruler').offsetWidth/(this.advanced?59:96)))
    this.interval=[1,2,5,10,15,20,30,45,60,90,120,180,240,300,480,600,900,1200,1800].find(n=>this.e.end/n<=slots)||this.e.end
    const ticks=$('ticks')
    ticks.replaceChildren()
    for(let i=0;i<=this.e.end;i+=this.interval){
      const tick=element('span','',i)
      tick.style.left=i/this.e.end*100+'%'
      ticks.append(tick)
    }
    this.draw()
  }
  cursor(frame){
    this.content.style.setProperty('--position',frame/this.e.end)
    $('playhead').firstElementChild.textContent=frame
    if(this.e.playing&&this.zoom>1&&!this.gesture)this.revealTime()
  }
  revealTime(center=false){
    if(!this.advanced||this.zoom===1||this.gesture)return
    const margin=$('row-tools').offsetWidth
    const w=this.scroll.clientWidth-margin
    const x=$('ruler').clientWidth*this.e.frame/this.e.end+12
    if(center||x<this.scroll.scrollLeft+2||x>this.scroll.scrollLeft+w-2){
      this.scroll.scrollLeft=Math.round(x-w*(center ? .5 : .23))
    }
  }
  sourceFrames(row){
    const map=frameMap(this.e.rowTiming(row.joint.node),this.e.end,true)
    return row.times.map(t=>Math.round(map(t))).filter(x=>x>=0&&x<=this.e.end)
  }
  select(reveal=false){
    if(!this.e.rows)return
    if(!this.advanced){this.simpleMarks();return}
    const id=this.e.joint.node
    if($('filter-tracks').value==='one')this.draw()
    for(const [j,row] of this.e.rows){
      row.outer.classList.toggle('selected',j===id)
      row.select.setAttribute('aria-pressed',String(j===id))
    }
    if(!reveal)return
    const selected=this.e.rows.get(id)?.outer
    if(!selected||selected.hidden)return
    const r=selected.getBoundingClientRect(),s=this.scroll.getBoundingClientRect()
    const top=s.top+$('row-tools').offsetHeight
    if(r.top<top||r.bottom>s.bottom){
      this.scroll.scrollTop+=r.top-(top+s.bottom-r.height)/2
    }
  }
  simpleMarks(){
    const e=this.e,grouped=new Map()
    for(const key of e.keys){
      if(!grouped.has(key.frame))grouped.set(key.frame,[])
      grouped.get(key.frame).push(key)
    }
    const marks=$('simple-keys')
    marks.replaceChildren()
    for(const [frame,keys] of grouped){
      const key=keys.find(k=>k.owner===e.joint.node&&k.mode===e.controlMode())||keys.find(k=>k.owner===e.joint.node)||keys[0]
      const name=keys.map(k=>this.label(e.nodes.get(k.owner).name)).join(', ')
      const mark=button('edit-mark','Key at frame '+frame,name+' · Frame '+frame)
      mark.style.left=frame/e.end*100+'%'
      mark.key=key;mark.dataset.frame=frame
      mark.onclick=ev=>{if(ev.detail===0)e.focusKey(key)}
      mark.onkeydown=ev=>this.adjustMarker(ev,e.rows.get(key.owner),key,null)
      if(keys.length>1)mark.dataset.count=keys.length
      marks.append(mark)
    }
  }
  draw(){
    const e=this.e
    if(!e.rows)return
    if(!this.advanced){this.simpleMarks();return}
    const filter=$('filter-tracks').value
    let visible=0
    const owned=new Map()
    for(const k of e.keys){
      if(!owned.has(k.owner))owned.set(k.owner,[])
      owned.get(k.owner).push(k)
    }
    for(const [id,row] of e.rows){
      const keys=owned.get(id)||[],t=e.rowTiming(id)
      const dirty=!!(keys.length||t)
      row.outer.hidden=filter==='one'?id!==e.joint.node:filter==='motion'?!row.moves&&!dirty:filter==='edited'&&!dirty
      if(row.outer.hidden)continue
      visible++
      row.outer.classList.toggle('has-keys',dirty)
      row.shift.classList.toggle('retimed',!!t)
      const signature=JSON.stringify([t,keys])
      paint(row,t,e.end,this.interval)
      if(row.lastMarks===signature&&row.markerRefs?.every((k,i)=>k===keys[i])&&row.timingRef===t)continue
      row.lastMarks=signature
      row.markerRefs=keys;row.timingRef=t
      row.marks.replaceChildren()
      const pos=frame=>frame/e.end*100+'%'
      const lanes=[...new Set(keys.map(k=>k.mode))]
      if(t?.points.some(([x])=>keys.some(k=>k.frame===x+t.shift)))lanes.push('timing')
      // Separate coincident move, rotate and timing keys vertically. Keep
      // their horizontal position exact so each is selectable independently.
      const levels=Math.max(1,lanes.length)
      row.outer.style.setProperty('--levels',levels)
      const separate=(el,mode)=>{
        if(levels<=1)return
        el.style.height=100/levels+'%'
        el.style.top=100*Math.max(0,lanes.indexOf(mode))/levels+'%'
      }
      for(const k of keys){
        const [start,stop]=hold(k,e.end)
        const band=element('span','edit-band')
        const a=Math.max(0,start-k.blend),b=Math.min(e.end,stop+k.blend)
        band.style.left=pos(a);band.style.width=pos(b-a)
        if(levels>1)band.style.bottom=(levels-1-lanes.indexOf(k.mode))/levels*100+'%'
        if(k.blend&&a<b){
          band.style.background='linear-gradient(to right,transparent,#ff862c '+(start-a)/(b-a)*100+'%,#ff862c '+(stop-a)/(b-a)*100+'%,transparent)'
        }
        row.marks.append(band)
        const mark=button('edit-mark',row.label+' '+k.mode+' key at frame '+k.frame)
        mark.style.left=pos(k.frame);mark.key=k
        mark.dataset.frame=k.frame
        mark.dataset.mode=k.mode
        separate(mark,k.mode)
        mark.onclick=ev=>{if(ev.detail===0)e.focusKey(k)}
        mark.onkeydown=ev=>this.adjustMarker(ev,row,k,null)
        row.marks.append(mark)
      }
      if(t)for(const p of t.points){
        const x=p[0]+t.shift
        if(x<0||x>e.end)continue
        const mark=button('time-mark',row.label+' timing point at frame '+x,'Source '+Number(p[1].toFixed(2))+' → frame '+x)
        mark.style.left=pos(x);mark.point=p;mark.dataset.frame=x
        separate(mark,'timing')
        mark.onclick=event=>{if(event.detail===0){e.select(id);e.seek(x)}}
        mark.onkeydown=ev=>this.adjustMarker(ev,row,null,p)
        row.marks.append(mark)
      }
    }
    $('no-tracks').hidden=!!visible
  }
  adjustMarker(ev,row,key,point){
    if(!['ArrowLeft','ArrowRight','Delete','Backspace'].includes(ev.key))return
    ev.preventDefault();ev.stopPropagation()
    const e=this.e,id=row.joint.node
    e.tab(false)
    if(key)e.focusKey(key)
    else {e.select(id);e.seek(point[0]+e.rowTiming(id).shift)}
    e.snapshot();e.originalOff()
    const erase=ev.key==='Delete'||ev.key==='Backspace'
    const delta=ev.key==='ArrowLeft'?-1:1
    if(key){
      if(erase){e.keys=e.keys.filter(k=>k!==key);e.selected=null}
      else this.moveKey(key,key.frame+delta)
    }else{
      const t=e.rowTiming(id)
      if(erase)e.setTiming(id,{...t,points:t.points.filter(p=>p!==point)})
      else this.placeTime(t,point[1],point[0]+delta)
    }
    e.sync()
    if(!erase){
      const container=this.advanced?row.marks:$('simple-keys')
      const next=[...container.children].find(m=>key?m.key===key:m.point?.[1]===point[1])
      if(next){e.seek(+next.dataset.frame);next.focus({preventScroll:true})}
    }else (this.advanced?row.select:$('add-key')).focus({preventScroll:true})
  }
  moveKey(k,to){
    let min=0,max=this.e.end
    for(const other of this.e.keys){
      if(other.owner!==k.owner||other.mode!==k.mode||k===other)continue
      if(other.frame<k.frame)min=Math.max(min,other.frame+1)
      if(other.frame>k.frame)max=Math.min(max,other.frame-1)
    }
    const next=clamp(to,min,max)
    if(k.scope==='range'){
      const length=k.stop-k.start
      k.start=clamp(k.start+next-k.frame,0,this.e.end-length)
      k.stop=k.start+length
    }
    k.frame=next
    return next
  }
  placeTime(t,source,target){
    const points=t.points.filter(p=>p[1]!==source)
    let low=Math.max(1,-t.shift),high=Math.min(this.e.end-1,this.e.end-t.shift)
    for(const [x,y] of points){
      if(y<source)low=Math.max(low,x+1)
      else high=Math.min(high,x-1)
    }
    if(low>high)return null
    const f=clamp(target,low,high)
    points.push([f,source]);points.sort((a,b)=>a[0]-b[0])
    this.e.setTiming(t.node,{...t,points})
    return f+t.shift
  }
  down(event){
    if(event.button!==0||this.gesture)return
    const el=event.target.closest('.joint-row')
    const simple=event.target.closest('#simple-keys .edit-mark')
    if((!el&&!simple)||event.target.closest('.pick-row'))return
    const e=this.e,id=simple?simple.key.owner:Number(el.dataset.joint),row=e.rows.get(id)
    const area=(simple?$('ruler'):row.surface).getBoundingClientRect()
    const hit=clamp((event.clientX-area.left)/area.width*e.end,0,e.end)
    const control=event.target.closest('button')
    const key=control?.key,point=control?.point
    const timing=e.rowTiming(id)||{node:id,points:[],shift:0}
    const shift=control===row.shift||event.shiftKey&&row.peak
    e.play(false);e.tab(false)
    let type='scrub',start=Math.round(hit),source
    if(key){
      e.focusKey(key)
      start=key.frame;type='key'
    }else{
      if(e.joint.node!==id)e.select(id,false)
      if(shift){type='shift';start=e.frame}
      else if(point){type='time';source=point[1];start=point[0]+timing.shift}
      else if(row.peak&&e.end>1){
        const forward=frameMap(timing,e.end,true)
        source=frameMap(timing,e.end)(start)
        let closest=6
        for(const t of row.times){
          const x=forward(t)
          const distance=Math.abs(x-hit)*area.width/e.end
          if(distance<closest){source=t;start=Math.round(x);closest=distance}
        }
        if(source>.00001&&source<e.end-.00001&&start>=0&&start<=e.end)type='time'
      }
    }
    this.gesture={pointer:event.pointerId,x:event.clientX,scale:e.end/area.width,start,source,type,timing,key,id,changed:false}
    this.scroll.setPointerCapture(event.pointerId)
    if(!shift)e.seek(start)
  }
  move(event){
    const g=this.gesture,e=this.e
    if(!g||g.pointer!==event.pointerId)return
    const dx=event.clientX-g.x
    const d=Math.round(dx*g.scale)
    if((Math.abs(dx)<3||!d)&&!g.changed)return
    if(g.delta===d)return
    let f=clamp(g.start+d,0,e.end)
    if(g.type==='scrub'){e.seek(f);return}
    if(!g.changed){
      e.snapshot();e.originalOff()
      g.changed=true
    }
    g.delta=d
    if(g.type==='key')f=this.moveKey(g.key,f)
    if(g.type==='shift'){
      const shift=clamp(g.timing.shift+d,1-e.end,e.end-1)
      e.setTiming(g.id,{...g.timing,shift})
      f=g.start
    }
    if(g.type==='time'){
      if(!d)e.setTiming(g.id,g.timing)
      else f=this.placeTime(g.timing,g.source,f-g.timing.shift)??g.start
    }
    e.frame=f;e.time=f/e.end*e.duration
    e.sync()
  }
  finish(event,cancelled=false){
    const g=this.gesture
    if(!g||g.pointer!==event.pointerId)return
    this.gesture=null
    if(this.scroll.hasPointerCapture(event.pointerId))this.scroll.releasePointerCapture(event.pointerId)
    if(cancelled&&g.changed)this.e.undo(false)
    this.e.refreshControls()
    this.revealTime()
  }
}
