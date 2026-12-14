import { Editor } from './editor.js'

const $ = id => document.getElementById(id)
const show = (id,on)=>{ $(id).hidden=!on }
const pressed = (id,on)=>$(id).setAttribute('aria-pressed',String(on))
function el(tag, label, cls) {
  const item=document.createElement(tag)
  if (label!=null) item.textContent=label
  if (cls) item.className=cls
  return item
}
const pendingKey='evani.mesh.request'

export class Studio {
  constructor({viewer,api,model,showModel,loaded,health,notice,warn,images,pause,mode,engine,settings}) {
    Object.assign(this,{viewer,api,model,showModel,loaded,health,notice,warn,images,pause,mode,engine,settings})
    this.editor=viewer?new Editor(viewer,{api,notice,warn,done:m=>this.afterEdit(m),ask:req=>this.request(req)}):null
    this.ticket=null
    this.inspecting=false
    $('image-tab').onclick=()=>this.input(false)
    $('text-tab').onclick=()=>this.input(true)
    $('paste-image').onclick=()=>this.paste()
    $('ask-image').onclick=()=>{
      const prompt=$('object-prompt').value.trim()
      if (!prompt) return $('object-prompt').focus()
      if (!this.engine()) return $('settings').showModal()
      if (!$('seed').reportValidity() || !$('seed').value) return warn('Enter a valid seed.')
      this.request({kind:'image',prompt,...this.settings()}).catch(warn)
    }
    $('copy-draft').onclick=async()=>{
      try {
        await navigator.clipboard.writeText($('draft-content').value)
        $('copy-draft').textContent='Copied'
      } catch {
        $('draft-content').focus();$('draft-content').select()
        $('draft-help').textContent='Copy the selected request, then paste it in Codex.'
      }
    }
    $('cancel-draft').onclick=async()=>{
      try {
        if(this.ticket) await api('requests/'+this.ticket.request_id+'/cancel',{})
        this.reset()
        $('draft').close()
      } catch(e) { $('draft-help').textContent=e.message }
    }
    $('resume-prompt').onclick=()=>this.openDraft()
    $('edit').onclick=()=>{
      this.exitInspection()
      if (!this.loaded())return warn('Wait until the model has loaded.')
      this.editor?.open(model())
    }
    $('analyze').onclick=()=>this.analyze()
    $('repair').onclick=()=>this.repair()
    $('versions').onclick=()=>this.versions()
    $('editor-size').onclick=()=>this.versions()
    this.building=null
    $('exit-inspect').onclick=()=>this.exitInspection()
    for (const id of ['clips','time','toggle-play','still','fit','spin','rig']) {
      $(id).addEventListener('pointerdown',()=>this.exitInspection(),{capture:true})
    }
    window.addEventListener('keydown',e=>{ if(e.key==='Escape' && this.inspecting)this.exitInspection() })
    try {
      const key=localStorage.getItem(pendingKey)
      if(key&&/^[a-f0-9]{24}$/.test(key))this.ticket={request_id:key}
    } catch {}
  }

  input(text){
    pressed('image-tab',!text);pressed('text-tab',text)
    show('image-input',!text);show('text-input',text)
    show('generate',!text);show('ask-image',text)
    const native=this.health()?.codex
    $('codex-hint').textContent=native?'Use Codex image generation, then build the 3D model locally.':
      'Open a draft in Codex to create the image. Evani Mesh handles the 3D build here.'
    if(text)$('object-prompt').focus()
  }

  async paste(){
    try {
      const contents=await navigator.clipboard.read()
      for (const item of contents){
        const type=item.types.find(t=>['image/png','image/jpeg','image/webp'].includes(t))
        if (type) {
          const image=await item.getType(type)
          this.images([new File([image],'Pasted image.'+type.split('/')[1],{type})])
          return
        }
      }
      this.notice('Copy a PNG, JPEG or WebP first.')
    } catch {
      $('drop').focus()
      this.notice('Press '+(/Mac/i.test(navigator.platform)?'⌘V':'Ctrl+V')+' to paste your image into the viewer.')
    }
  }

  async request(data){
    if (this.ticket?.state==='pending') {
      this.openDraft()
      $('draft-help').textContent='A request is already waiting. Send it or cancel it before starting another.'
      return
    }
    this.ticket=await this.api('requests',data)
    try { localStorage.setItem(pendingKey,this.ticket.request_id) } catch {}
    show('resume-prompt',true)
    this.openDraft()
  }
  openDraft(){
    const t=this.ticket
    if(!t?.kind)return
    const action=t.kind==='image'?'Create a source image and turn it into a textured GLB':'Create a new animation clip and show it in the motion editor'
    const message='[@Evani Mesh](plugin://evani-mesh@evani) '+action+'. Use evani_request with request_id '+t.request_id+
      ' and return the result to that same request. My description is '+JSON.stringify(t.prompt)
    $('draft-title').textContent=t.kind==='image'?'Create with Codex':'Animate with Codex'
    $('draft-content').value=message
    $('open-draft').href='codex://new?prompt='+encodeURIComponent(message)
    $('copy-draft').textContent='Copy request'
    $('draft-help').textContent='You can say “use my pending Evani Mesh request” in this chat, or open a Codex draft with the plugin selected.'
    if (!$('draft').open)$('draft').showModal()
  }
  reset() {
    this.ticket=null
    try { localStorage.removeItem(pendingKey) } catch {}
    show('resume-prompt',false)
  }
  async tick(){
    if(this.building){
      const m=await this.api('models/'+this.building.id)
      if(!['running','queued'].includes(m.state)){
        const key=this.building.key
        this.building=null
        if(m.id===this.model()?.id && m.urls[key]){
          this.showModel(m)
          this.versions(m)
        }
      }
    }
    if(!this.ticket)return
    try {
      const result=await this.api('requests/'+this.ticket.request_id)
      if(result.request_id!==this.ticket?.request_id)return
      this.ticket=result
      show('resume-prompt',result.state==='pending')
      if(result.state==='done'){
        const model=await this.api('models/'+result.model_id)
        this.reset()
        $('draft').close()
        if(this.editor?.active && (this.editor.dirty||this.editor.previewOptions&&!this.editor.reopened)){
          this.notice('Codex saved the result. Close your draft to see it.')
          return
        }
        if(this.editor?.active)this.editor.close()
        this.showModel(model)
        this.notice(result.kind==='image'?'Codex image received. Opening the build.':'Codex saved a new clip. Choose Edit motion to adjust it.')
      } else if(result.state==='cancelled') this.reset()
    } catch(e) {
      if(e.message.includes('not found')) this.reset()
    }
  }

  afterEdit(model){
    if (model) {
      this.showModel(model)
        this.notice(model.source==='rig'?'Saved a new rig copy.':model.result.latest_edit?.details?.scene_key
        ?'Saved the clip and scene. Download either from the size menu.'
          :'Clip saved. Your original is still available.')
    }
  }

  exitInspection(){
    if (!this.inspecting)return
    this.inspecting=false
    const v=this.viewer
    v.clearHighlights()
    v.grid.visible=this.hadGrid; v.shade.visible=true;v.ground.visible=true
    pressed('grid',v.grid.visible)
    v.frame()
    show('exit-inspect',false)
  }
  inspect(clip, underside=false){
    const v=this.viewer
    if (!v?.root) return
    this.exitInspection()
    $('analysis').close()
    this.hadGrid=v.grid.visible
    this.inspecting=true
    v.setAutoRotate(false);pressed('spin',false)
    if(clip && v.clips.length) {
      $('clips').value=clip.clip
      v.play(clip.clip)
      this.pause(true)
      v.setTime(Math.max(0,clip.worst_frame/30))
      $('time').value=clip.worst_frame/Math.max(1,clip.frames)
    }
    this.mode('clay')
    const groups=underside ? (this.report.skin?.overlays||[]) :
      (clip?clip.overlays||[{mesh:clip.mesh, primitive:clip.primitive, vertices:clip.hotspots}]:[])
    v.inspect(groups,underside,clip?.focusElbow)
    show('exit-inspect',true)
    $('exit-inspect').textContent=(underside?'Underside':clip.clip+' · frame '+clip.worst_frame)+'   ×'
  }

  async analyze(){
    this.exitInspection()
    const model=this.model()
    if(!model || !this.loaded())return this.warn('Wait until the model has loaded.')
    this.analysisModel=model
    const body=$('analysis-content')
    show('analysis-fixes',false)
    body.replaceChildren(el('p','Checking topology, skin weights and animated frames…'))
    $('analysis').showModal()
    try {
      const current=this.viewer?.clips?.length?$('clips').value:null
      const query=this.viewer?.clips?.length>16 && current?'?clip='+encodeURIComponent(current):''
      const report=await this.api('models/'+model.id+'/analysis'+query)
      if (this.analysisModel!==model)return
      this.analysisClip=current
      this.report=report
      this.reportView()
    } catch (e) {body.replaceChildren(el('p',e.message))}
  }
  reportView(){
    const r=this.report,m=r.mesh
    const root=$('analysis-content')
    root.replaceChildren()
    const figures=el('div',null,'figures')
    for(const [name,value] of [
      ['Triangles',m.triangles],['Vertices',m.vertices],['Parts',m.parts],
      ['Open edges',m.open_edges],['Non-manifold',m.nonmanifold_edges],['Zero area',m.degenerate_faces]
    ]) {
      const metric=el('div')
      metric.append(el('strong',value.toLocaleString('en-US')),el('small',name))
      figures.append(metric)
    }
    root.append(figures)
    if (!r.skin) {
      root.append(el('p',r.issues.join(' · ') || 'No topology flags.'),el('p','Rig a character to check animation and skinning.','muted'))
      return
    }
    const s=r.skin
    root.append(el('h3','Skin weights · '+s.bones+' joints'))
    const feet=s.feet.filter(f=>f.affected)
    const issue=el('p',[
      ...feet.map(f=>f.side+' boot and lower leg · '+f.affected.toLocaleString('en-US')+' vertices follow the opposite leg.'),
      s.hand_leg_vertices?s.hand_leg_vertices+' arm vertices follow the legs.':'',
      s.torso_arm_vertices?s.torso_arm_vertices+' torso vertices follow a separate arm.':'',
      s.unweighted?s.unweighted+' unweighted vertices.':''
    ].filter(Boolean).join(' ') || 'No cross-limb or missing weights detected on the tested regions.',r.can_repair?'warning':'muted')
    root.append(issue)
    if (r.clips.length){
      root.append(el('h3',s.clips>16?'Selected motion · '+this.analysisClip:'Motion'))
      for (const clip of r.clips){
        for(const e of clip.elbows||[]){
          if(clip.clip!==this.analysisClip)continue
          const note=e.repairable?'Try Smooth elbow bends.':'Check the bend and pivot before saving.'
          root.append(el('p',e.side+' elbow · '+e.affected+' triangles folded or pinched at frame '+e.frame+' of '+clip.clip+'. '+note,'warning'))
          if(e.vertices?.length&&this.viewer?.root&&this.loaded()===r.source){
            const inspect=el('button','Inspect '+e.side.toLowerCase()+' elbow at frame '+e.frame,'outline')
            inspect.onclick=()=>this.inspect({...clip,focusElbow:e.side,worst_frame:e.frame,
              overlays:[{mesh:clip.mesh,primitive:clip.primitive,vertices:e.vertices}]})
            root.append(inspect)
          }
        }
      }
      const table=el('div',null,'motion-table')
      const head=el('div')
      for(const lab of ['Clip','Stretched','Sole','Below floor','Peak frame'])head.append(el('small',lab))
      table.append(head)
      const inspectable=!!this.viewer?.root && this.loaded()===r.source
      for(const c of r.clips){
        const row=el('button')
        row.disabled=!inspectable
        row.title='Inspect '+c.clip+' at frame '+c.worst_frame+' · '+c.samples+' sampled poses'
        for(const v of [c.clip,c.stretched_edges,c.sole_edges,c.floor_penetration_percent.toFixed(1)+'%',c.worst_frame])row.append(el('span',v))
        row.onclick=()=>this.inspect(c)
        table.append(row)
      }
      root.append(table,el('p',inspectable?'Select a clip to inspect its worst frame. Pink dots mark severe stretching.':'Show the animated model first to inspect a pose.','muted'))
      root.append(el('p','Counts include sampled edges stretched over 2.5× by more than 0.8% of the model height. Floor depth is relative to the rest pose.','muted'))
      if(inspectable){
        const button=el('button','View from underneath','outline')
        const worst=r.clips.reduce((a,b)=>a.sole_edges>=b.sole_edges?a:b)
        button.onclick=()=>this.inspect(worst.sole_edges?worst:
          (r.clips.find(c=>c.clip===$('clips').value)||worst),true)
        root.append(button)
      }
    }
    const active=r.clips.find(c=>c.clip===this.analysisClip)
    const elbows=!!active?.elbows?.some(e=>e.repairable)
    show('elbow-option',elbows)
    $('fix-elbows').checked=elbows
    const floor=s.feet.length>=2 && !!active && active.floor_penetration_percent>.05
    show('weight-option',r.can_repair)
    $('fix-weights').checked=r.can_repair&&!elbows
    show('floor-option',floor)
    $('fix-floor').checked=floor&&!elbows
    show('analysis-fixes',r.can_repair||floor||elbows)
  }
  async repair(){
    const m=this.analysisModel
    const body={revision:this.report.revision, weights:$('fix-weights').checked, floor:$('fix-floor').checked,
      elbows:$('fix-elbows').checked,clip:this.analysisClip||undefined}
    if(!body.weights&&!body.floor&&!body.elbows)return
    $('repair').disabled=true
    $('repair').textContent='Repairing…'
    try {
      const updated=await this.api('models/'+m.id+'/repair',body)
      $('analysis').close()
      this.showModel(updated)
      this.notice('Repaired GLB saved. Analyze it again to compare.')
    } catch(e) { $('analysis-content').append(el('p',e.message,'warning')) }
    finally { $('repair').disabled=false;$('repair').textContent='Save repaired copy' }
  }
  async versions(m=this.model()){
    const list=$('download-list')
    $('version-note').textContent=this.editor?.active?
      'These downloads contain saved edits only. The ≈ size in the editor estimates the GLB after you save the current clip.':
      'Estimated sizes depend on the textures and geometry. Built versions show their actual size.'
    list.replaceChildren()
    if (!$('downloads').open)$('downloads').showModal()
    const size = n => !n?'':n<1048576?(n/1024).toFixed(0)+' kB':(n/1048576).toFixed(1)+' MB'
    const version=(key,name,hint,estimate=0)=>{
      const exists=!!m.urls[key]
      const row=el(exists?'a':'button')
      const details=el('span')
      details.append(el('strong',name),el('small',hint))
      const end=el('span')
      end.append(el('code',exists?size(m.sizes[key]):estimate?'≈ '+size(estimate):''),el('span',exists?'Download':'Build'))
      row.append(details,end)
      if(exists){
        row.href=m.urls[key]+'?download=1'
        row.setAttribute('download','')
        row.title=m.sizes[key].toLocaleString('en-US')+' bytes'
      }else row.onclick=async()=>{
        $('downloads').close()
        this.building={id:m.id,key}
        try {
          this.showModel(await this.api('models/'+m.id+'/export',{format:key}))
        }catch(e){this.warn(e);this.building=null}
      }
      list.append(row)
    }
    version(m.active_glb,m.files.edited?'Edited GLB':m.files.rigged?'Animated GLB':'Full GLB','Full resolution · latest version')
    if(m.files.kit)version('kit','Editable kit','Reopen in Mix & Match to change the parts')
    if(m.files.variations)version('variations','Batch ZIP',m.result.mix.count+' different looks and the recipes')
    if(m.files.recipes)version('recipes','Selection JSON','Reusable part and color choices')
    if (m.active_glb!=='glb')version('glb','Original GLB','Unmodified source model')
    if (m.files.edited&&m.files.rigged)version('rigged','Original rig','Before animation edits or repairs')
    for (const [name,key] of Object.entries(m.result.scenes||{})) {
      if(m.urls[key])version(key,name+' · scene GLB','Character and synchronized scene objects')
    }
    if (m.files.obj)version('obj','OBJ archive','Geometry, material and textures')
    if (m.files.fbx)version('fbx','FBX','Original model')
    if (m.files.editfbx || m.files.rigfbx)version(m.files.editfbx?'editfbx':'rigfbx','Animated FBX','Rig and motion clips')
    try {
      const estimated=await this.api('models/'+m.id+'/sizes')
      if(!$('downloads').open)return
      for(const [key,name,hint] of [['web','Web GLB','Full mesh · up to 1024 px textures'],
        ['mobile','Compact GLB',(estimated.decimation?'Reduced mesh when possible':'Full mesh')+' · up to 512 px textures']]){
        let detail=hint
        if(m.files[key] && m.result.export?.format===key)detail=m.result.export.triangles.toLocaleString('en-US')+' triangles · '+(key==='web'?'1024':'512')+' px maximum'
        version(key,name,detail,estimated[key])
      }
    }catch(error){list.append(el('p',error.message,'warning'))}
  }
}
