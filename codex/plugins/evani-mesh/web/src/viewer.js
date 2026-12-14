// E.Mesh 3D viewer: three.js scene with orbit controls, PBR lighting, view modes and animation playback.
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { sceneSpec, buildProps } from './props.js'

export class Viewer {
  constructor(container, { onStats } = {}) {
    this.container = container
    this.onStats = onStats || (() => {})
    this.mode = 'textured'
    this.autoRotate = false
    this.root = null
    this.mixer = null
    this.clips = []
    this.libraryClips = new Set() // names of clips added from the animation library
    this.action = null
    this.skeletonHelper = null
    this.timer = new THREE.Timer()

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.NeutralToneMapping // keeps the model's own colours (Khronos PBR Neutral)
    renderer.toneMappingExposure = 1.07
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFShadowMap
    container.prepend(renderer.domElement) // under the toolbars and overlays
    renderer.domElement.className = 'viewer-canvas'
    this.renderer = renderer

    const scene = new THREE.Scene()
    const pmrem = new THREE.PMREMGenerator(renderer)
    const room = new RoomEnvironment()
    scene.environment = pmrem.fromScene(room, 0.04).texture
    room.dispose()
    pmrem.dispose()
    scene.environmentIntensity = 0.83
    this.scene = scene

    const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 100)
    camera.position.set(1.6, 1.1, 2.2)
    this.camera = camera

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.target.set(0, 0.5, 0)
    controls.minDistance = 0.2
    controls.maxDistance = 20
    this.controls = controls
    this.dirty = true
    controls.addEventListener('change', () => { this.dirty = true })

    const key = new THREE.DirectionalLight(0xffeee0, 1.64)
    key.position.set(2, 4, 3)
    key.castShadow = true
    key.shadow.mapSize.set(1024, 1024)
    key.shadow.camera.near = 0.1
    Object.assign(key.shadow.camera, { left: -1.05, right: 1.05, bottom: -1.05, top: 1.05, far: 20 })
    key.shadow.camera.updateProjectionMatrix()
    key.shadow.bias = -0.0003
    key.shadow.normalBias = 0.003
    key.shadow.radius = 3
    scene.add(key)
    this.key = key
    scene.add(new THREE.HemisphereLight(0xfff8fb, 0x513e36, 0.34))
    const rim = new THREE.DirectionalLight(0xffdfca, 2.22)
    rim.position.set(-3, 2, -3)
    scene.add(rim)

    const ground = new THREE.Mesh(new THREE.CircleGeometry(3, 64), new THREE.ShadowMaterial({ opacity: 0.115, depthWrite:false }))
    ground.rotation.x = -Math.PI / 2
    ground.receiveShadow = true
    scene.add(ground)
    this.ground = ground
    const grid = new THREE.Mesh(new THREE.PlaneGeometry(12, 12), new THREE.ShaderMaterial({
      transparent:true, depthWrite:false,
      vertexShader:'varying vec2 p; void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
      fragmentShader:'varying vec2 p; void main(){vec2 v=p*4.5;vec2 d=abs(fract(v-.5)-.5)/fwidth(v);float a=1.-min(min(d.x,d.y),1.);float f=1.-smoothstep(.15,2.4,length(p));gl_FragColor=vec4(.76,.7,.67,a*f*.17);}'
    }))
    grid.rotation.x = -Math.PI / 2
    grid.position.y = -0.001
    scene.add(grid)
    this.grid = grid
    const shade = new THREE.Mesh(new THREE.PlaneGeometry(1,1), new THREE.ShaderMaterial({
      transparent:true, depthWrite:false,
      vertexShader:'varying vec2 p; void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
      fragmentShader:'varying vec2 p;void main(){float a=exp(-19.*dot(p,p));gl_FragColor=vec4(.05,.022,.012,a*.55);}'
    }))
    shade.rotation.x = -Math.PI / 2
    shade.position.y = .00001
    shade.visible = false
    shade.renderOrder = 2
    scene.add(shade)
    this.shade = shade

    this.clay = new THREE.MeshStandardMaterial({ color: 0xbfb8ad, roughness: 0.75, metalness: 0 })
    this.wire = new THREE.MeshBasicMaterial({ color: 0xffb06c, wireframe: true, transparent: true, opacity: 0.42 })

    this._resize = this._resize.bind(this)
    this.resizeObserver=new ResizeObserver(this._resize)
    this.resizeObserver.observe(container)
    this._resize()
    renderer.setAnimationLoop(() => this._frame())
  }

  _resize() {
    const w = Math.max(1, this.container.clientWidth)
    const h = Math.max(1, this.container.clientHeight)
    this.renderer.setSize(w, h, false)
    this.camera.aspect = w / h
    // A panel over the right side (the animation library): the picture moves left by half its width, so the
    // model stays in the middle of the part still showing. Not when the panel covers nearly all of it.
    // It also zooms out so the model fits the narrower part.
    const inset = this.insetRight > 0 && this.insetRight < w * 0.7 ? this.insetRight : 0
    if (inset) this.camera.setViewOffset(w, h, inset / 2, 0, w, h)
    else this.camera.clearViewOffset()
    this.camera.zoom = inset ? Math.max(0.45, (w - inset) / w) : 1
    this.camera.updateProjectionMatrix()
    this.dirty = true
    if (this.root && this.autoFit) this.frame()
  }

  dispose(){
    this.renderer.setAnimationLoop(null)
    this.resizeObserver.disconnect()
    this.controls.dispose()
    this.clear()
    this.scene.environment?.dispose()
    this.renderer.dispose()
    this.renderer.forceContextLoss()
    this.renderer.domElement.remove()
  }

  // Clips that travel (a run, a jump forward, a dance across the floor) would leave the picture: the camera
  // follows the hips sideways (not up and down), and the floor grid stays put, so the travel still shows.
  _follow() {
    if (!this.root) return
    if (this.hips === undefined) {
      this.hips = null
      this.root.traverse((o) => { if (!this.hips && o.isBone && /hips/i.test(o.name)) this.hips = o })
    }
    if (!this.hips) return
    // The camera keeps the offset the hips have from where they stood when the model was framed: a clip that
    // starts elsewhere, or loops back, moves the camera with it rather than leaving it behind.
    const p = this.hips.getWorldPosition(this._hipsNow || (this._hipsNow = new THREE.Vector3()))
    if (!this._hipsLast) {
      this._hipsLast = p.clone() // where the hips were when framed: the camera's reference
      this._followed = new THREE.Vector2()
      return
    }
    const dx = p.x - this._hipsLast.x - this._followed.x
    const dz = p.z - this._hipsLast.z - this._followed.y
    if (Math.abs(dx) + Math.abs(dz) < 1e-6) return
    this._followed.x += dx
    this._followed.y += dz
    this.camera.position.x += dx
    this.camera.position.z += dz
    this.controls.target.x += dx
    this.controls.target.z += dz
    this.key.position.x += dx
    this.key.position.z += dz
    this.key.target.position.set(this.controls.target.x, 0, this.controls.target.z)
    this.key.target.updateMatrixWorld()
  }

  setInsetRight(px) {
    this.insetRight = Math.max(0, px || 0)
    this._resize()
  }

  _frame() {
    this.timer.update()
    const dt = Math.min(this.timer.getDelta(), 0.1)
    if (this.editor) this.editor.step(dt)
    if (this.mixer && this.mixer.timeScale && this.action) {
      this.mixer.update(dt)
      if(!this.reference)this._follow()
      this.dirty = true
    }
    if (this.autoRotate && this.root) {
      this.root.rotation.y += dt * 0.5
      this.dirty = true
    }
    this.controls.update()
    if (!this.dirty) return
    this.reference?.update(this.action?.time || 0)
    if (this.editor) this.editor.overlay()
    this.renderer.render(this.scene, this.camera)
    this.dirty = false
  }

  clear() {
    this.reference?.clear()
    this.reference=null
    this.clearHighlights()
    this.joints = []
    this.parts = []
    this.dirty = true
    this.shade.visible = false
    if (this.root) {
      this.setMode('textured')
      this.scene.remove(this.root)
      this.root.traverse((o) => {
        if (o.geometry) o.geometry.dispose()
        const mats = Array.isArray(o.material) ? o.material : o.material ? [o.material] : []
        for (const m of mats) {
          if (m === this.clay || m === this.wire) continue
          for (const k of Object.keys(m)) if (m[k] && m[k].isTexture) m[k].dispose()
          m.dispose()
        }
      })
    }
    if (this.skeletonHelper) {
      this.scene.remove(this.skeletonHelper)
      this.skeletonHelper.dispose()
    }
    this.skeletonHelper = null
    this.root = null
    this.mixer = null
    this.clips = []
    this.libraryClips = new Set()
    this.action = null
    this.hips = undefined // found again on the next model (see _follow)
    this._hipsLast = null
  }

  async loadArrayBuffer(buffer, current = () => true) {
    const failed = []
    const manager = new THREE.LoadingManager()
    manager.setURLModifier((url) => {
      if (!url.startsWith('blob:')) throw new Error('Only embedded GLB resources are supported')
      return url
    })
    manager.onError = (url) => failed.push(url)
    const loader = new GLTFLoader(manager)
    // Textures inside a GLB are handed to the image loader as blob: addresses. three.js normally reads them
    // with fetch() (ImageBitmapLoader), but the Evani tab's frame allows no fetch at all (connect-src 'none'),
    // so every texture failed quietly and models showed plain white. An <img> may show blob: pictures there
    // (img-src blob:), so the viewer always decodes textures through TextureLoader instead.
    loader.register((parser) => {
      const tl = new THREE.TextureLoader(parser.options.manager)
      tl.setCrossOrigin(parser.options.crossOrigin)
      parser.textureLoader = tl
      return { name: 'EMESH_img_textures' }
    })
    const gltf = await new Promise((resolve, reject) => loader.parse(buffer, '', resolve, reject))
    if (failed.length) throw new Error('One or more textures could not be decoded.')
    if (!current()) return null
    const previousMode = this.mode
    this.clear()
    const root = gltf.scene
    this.joints = []
    this.parts = []
    this.skins = gltf.parser.json.skins?.length || 0
    let tris = 0
    let verts = 0
    let textured = false
    root.traverse((o) => {
      const assoc = gltf.parser.associations.get(o)
      if (o.isBone && assoc?.nodes !== undefined) {
        this.joints.push({ node:assoc.nodes, bone:o, name:gltf.parser.json.nodes[assoc.nodes].name || o.name || 'Joint ' + assoc.nodes,
          rest: { position:o.position.clone(),quaternion:o.quaternion.clone(),scale:o.scale.clone() } })
      }
      if (o.isMesh) {
        this.parts.push({mesh:o, index:assoc?.meshes ?? 0, primitive:assoc?.primitives ?? 0})
        o.castShadow = true
        o.receiveShadow = true
        o.userData.original = o.material
        const g = o.geometry
        verts += g.attributes.position.count
        tris += g.index ? g.index.count / 3 : g.attributes.position.count / 3
        const m = Array.isArray(o.material) ? o.material[0] : o.material
        if (m && m.map) textured = true
        if (o.isSkinnedMesh) o.frustumCulled = false
      }
    })
    // Stand it on the ground, centred, about 1 unit tall.
    const box = new THREE.Box3().setFromObject(root)
    const size = box.getSize(new THREE.Vector3())
    const scale = 1 / Math.max(size.x, size.y, size.z, 1e-6)
    root.scale.setScalar(scale)
    const box2 = new THREE.Box3().setFromObject(root)
    const center = box2.getCenter(new THREE.Vector3())
    root.position.x -= center.x
    root.position.z -= center.z
    root.position.y -= box2.min.y
    const pivot = new THREE.Group() // turns about the model's own centre
    pivot.add(root)
    this.scene.add(pivot)
    this.root = pivot
    this.shade.scale.set(Math.max(.4, size.x * scale * 1.65), Math.max(.45, size.z * scale * 2.3), 1)
    this.shade.visible = true
    this.clips = gltf.animations || []
    this.clips.forEach((clip,i) => {
      clip.name = gltf.parser.json.animations?.[i]?.name || 'Clip '+(i+1)
      clip.evani = sceneSpec(gltf.parser.json.animations?.[i]?.extras?.evaniInteraction)
      clip.edits = gltf.parser.json.animations?.[i]?.extras?.evaniEdits
    })
    if (this.clips.length) {
      this.mixer = new THREE.AnimationMixer(root)
      this.skeletonHelper = new THREE.SkeletonHelper(root)
      this.skeletonHelper.visible = false
      this.scene.add(this.skeletonHelper)
    }
    this.setMode(previousMode)
    this.autoFit = true
    this.frame()
    const stats = { triangles: Math.round(tris), vertices: verts, textured, clips: this.clips.map((c) => c.name), size }
    this.onStats(stats)
    return stats
  }

  // A library animation fitted to this model (a GLB holding only its skeleton and one clip): its tracks name the
  // model's own bones, so the clip plays on the model already shown. Returns the clip's name in the list.
  async addClip(buffer, name) {
    if (!this.root) throw new Error('No model is shown')
    const gltf = await new Promise((resolve, reject) => new GLTFLoader().parse(buffer, '', resolve, reject))
    const clip = (gltf.animations || [])[0]
    if (!clip) throw new Error('That file holds no animation')
    clip.name = name || clip.name
    this.removeClip(clip.name)
    this.clips.push(clip)
    this.libraryClips.add(clip.name)
    if (!this.mixer) {
      const model = this.root.children[0]
      this.mixer = new THREE.AnimationMixer(model)
      this.skeletonHelper = new THREE.SkeletonHelper(model)
      this.skeletonHelper.visible = false
      this.scene.add(this.skeletonHelper)
    }
    return clip.name
  }

  removeClip(name) {
    const i = this.clips.findIndex((c) => c.name === name && this.libraryClips.has(name))
    if (i < 0) return
    const clip = this.clips[i]
    if (this.mixer) {
      const action = this.mixer.existingAction(clip)
      if (action) action.stop()
      if (this.action === action) this.action = null
      this.mixer.uncacheClip(clip)
    }
    this.clips.splice(i, 1)
    this.libraryClips.delete(name)
  }

  frame() {
    if (!this.root) return
    if(this.reference) {
      const {focus,eye,span}=this.reference.spec
      const model=this.root.children[0]
      const center=model.localToWorld(new THREE.Vector3(...focus))
      const scale=model.getWorldScale(new THREE.Vector3()).x
      const fill=this.editor?.active ? .8 : .71
      const dist=span*scale/(2*Math.tan(this.camera.fov*Math.PI/360)*fill*Math.min(1,this.camera.aspect/.95))
      center.y-=span*scale*(this.editor?0:.05)
      this.camera.position.copy(center).addScaledVector(new THREE.Vector3(...eye).normalize(),dist)
      this.controls.target.copy(center)
      this.controls.maxDistance=Math.max(20,dist*3)
      this.camera.near=dist/500;this.camera.far=dist*100
      this.camera.updateProjectionMatrix()
      this.controls.update()
      this.dirty=true
      return
    }
    const box = new THREE.Box3().setFromObject(this.root)
    const size = box.getSize(new THREE.Vector3())
    const center = box.getCenter(new THREE.Vector3())
    const height = this.container.clientHeight
    const narrow = this.container.clientWidth < 600
    const dir = new THREE.Vector3(0.43, 0.065, 1).normalize()
    const half = Math.tan(this.camera.fov * Math.PI / 360)
    const envelope = Math.max(size.y + size.z * .055, (size.x + size.z * .23) / this.camera.aspect)
    const overhead = this.clips.length ? 232 : narrow ? 145 : 129
    const fill = this.mixStage ? THREE.MathUtils.clamp(1-(height<410?99:120)/height,.48,.80) :
      this.mixFit || (this.editor ? (height<350 ? .73 : .84) : THREE.MathUtils.clamp(1 - overhead / height, this.clips.length ? .46 : .60, narrow ? .76 : .83))
    const dist = Math.max(.45, envelope / (2 * half * fill))
    center.y -= size.y * (this.mixStage ? .035 : this.mixFit ? 0 : this.editor ? -.024 : narrow ? .013 : .036)
    this.camera.position.copy(center).addScaledVector(dir, dist)
    this.controls.target.copy(center)
    this.key.position.set(center.x - 1.65, 5, center.z + 2.45)
    this.key.target.position.set(center.x, 0, center.z)
    this.key.target.updateMatrixWorld()
    this._hipsLast = null // the follow starts again from here
    this.camera.near = dist / 100
    this.camera.far = dist * 100
    this.camera.updateProjectionMatrix()
    this.controls.update()
    this.dirty = true
  }

  setMode(mode) {
    this.dirty = true
    this.mode = mode
    if (!this.root) return
    this.root.traverse((o) => {
      if (!o.isMesh || o.userData.reference) return
      if (mode === 'clay') o.material = this.clay
      else if (mode === 'wireframe') o.material = this.wire
      else o.material = o.userData.original
    })
  }

  setAutoRotate(on) {
    this.dirty = true
    this.autoRotate = on
    if (!on && this.root) this.root.rotation.y = 0
  }

  showSkeleton(on) {
    this.dirty = true
    if (this.skeletonHelper) this.skeletonHelper.visible = on
  }

  play(name) {
    this.dirty = true
    if (!this.mixer) return
    const clip = this.clips.find((c) => c.name === name) || this.clips[0]
    if (!clip) return
    this.setReference(clip.evani)
    const next = this.mixer.clipAction(clip)
    const paused = this.mixer.timeScale === 0
    if (paused) {
      // paused: show the new clip at once, at full strength
      this.mixer.stopAllAction()
      next.reset().setEffectiveWeight(1).play()
      this.mixer.update(0)
    } else {
      if (this.action && this.action !== next) this.action.fadeOut(0.25)
      next.reset().fadeIn(0.25).play()
    }
    this.action = next
  }

  setReference(spec) {
    const data=sceneSpec(spec)
    if ((this.reference?.spec||null)===data)return
    this.reference?.clear()
    this.reference=data?buildProps(this.root.children[0],data):null
    this.grid.visible=document.getElementById('grid').getAttribute('aria-pressed')!=='false'
    this._hipsLast=null
    this.shade.visible=!data
    this.frame()
  }

  pause(paused) {
    this.dirty = true
    if (this.mixer) this.mixer.timeScale = paused ? 0 : 1
  }

  // Jump to a time in the current clip at full strength (no half-finished cross-fade while paused).
  setTime(seconds) {
    this.dirty = true
    if (!this.mixer || !this.action) return
    const action = this.action
    this.mixer.stopAllAction()
    action.reset().setEffectiveWeight(1).play()
    action.time = seconds
    this.mixer.update(0)
  }

  snapshot() {
    this.renderer.render(this.scene, this.camera)
    return this.renderer.domElement.toDataURL('image/png')
  }

  clearHighlights() {
    for (const o of this.highlights || []) {
      this.scene.remove(o)
      o.geometry.dispose()
      o.material.dispose()
    }
    this.highlights = []
    this.dirty = true
  }

  inspect(groups, underside, elbow) {
    this.clearHighlights()
    if (!this.root) return
    this.root.updateMatrixWorld(true)
    const points=[]
    for (const group of groups) {
      const part=this.parts.find(p => p.index===group.mesh && p.primitive===group.primitive)
      if (!part) continue
      const mesh=part.mesh
      const a=mesh.geometry.attributes.position
      for (const id of group.vertices) {
        if (id<0 || id>=a.count) continue
        const v=new THREE.Vector3().fromBufferAttribute(a,id)
        if (mesh.isSkinnedMesh) mesh.applyBoneTransform(id,v)
        points.push(...mesh.localToWorld(v).toArray())
      }
    }
    if (points.length) {
      const g=new THREE.BufferGeometry()
      g.setAttribute('position',new THREE.Float32BufferAttribute(points,3))
      const dots=new THREE.Points(g,new THREE.PointsMaterial({color:0xff3469,size:4,sizeAttenuation:false,
        depthTest:false,depthWrite:false,transparent:true,opacity:.85,toneMapped:false}))
      dots.renderOrder=10
      this.highlights.push(dots)
      this.scene.add(dots)
      if(elbow){
        const bounds=new THREE.Box3().setFromArray(points)
        const center=bounds.getCenter(new THREE.Vector3())
        const dir=new THREE.Vector3(elbow==='Right'?-.63:.63,.07,-.82).normalize()
        const size=Math.max(.22,bounds.getSize(new THREE.Vector3()).length()*3.4)
        this.controls.target.copy(center)
        this.camera.position.copy(center).addScaledVector(dir,size/(2*Math.tan(this.camera.fov*Math.PI/360)))
        this.controls.update()
      }
    }
    if (underside) {
      const box = new THREE.Box3().setFromObject(this.root,true)
      const center=box.getCenter(new THREE.Vector3())
      center.y=box.min.y+.10
      this.controls.target.copy(center)
      this.camera.position.copy(center).add(new THREE.Vector3(.26,-1.06,.53))
      this.controls.update()
      this.grid.visible=false
      this.ground.visible=false
      this.shade.visible=false
    }
    this.dirty=true
  }
}
