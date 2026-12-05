// E.Mesh 3D viewer: three.js scene with orbit controls, PBR lighting, view modes and animation playback.
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'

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
    renderer.toneMappingExposure = 1.0
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFShadowMap
    container.prepend(renderer.domElement) // under the toolbars and overlays
    renderer.domElement.className = 'viewer-canvas'
    this.renderer = renderer

    const scene = new THREE.Scene()
    const pmrem = new THREE.PMREMGenerator(renderer)
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
    scene.environmentIntensity = 0.75
    this.scene = scene

    const camera = new THREE.PerspectiveCamera(40, 1, 0.01, 100)
    camera.position.set(1.6, 1.1, 2.2)
    this.camera = camera

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.target.set(0, 0.5, 0)
    controls.minDistance = 0.2
    controls.maxDistance = 20
    this.controls = controls

    const key = new THREE.DirectionalLight(0xffffff, 1.1)
    key.position.set(2, 4, 3)
    key.castShadow = true
    key.shadow.mapSize.set(1024, 1024)
    key.shadow.camera.near = 0.1
    key.shadow.camera.far = 20
    key.shadow.bias = -0.0005
    scene.add(key)
    this.key = key
    scene.add(new THREE.HemisphereLight(0xdde6ff, 0x30281f, 0.25))

    const ground = new THREE.Mesh(new THREE.CircleGeometry(3, 64), new THREE.ShadowMaterial({ opacity: 0.22 }))
    ground.rotation.x = -Math.PI / 2
    ground.receiveShadow = true
    scene.add(ground)
    this.ground = ground
    const grid = new THREE.GridHelper(4, 20, 0x888888, 0x888888)
    grid.material.transparent = true
    grid.material.opacity = 0.12
    scene.add(grid)
    this.grid = grid

    this.clay = new THREE.MeshStandardMaterial({ color: 0xbfb8ad, roughness: 0.75, metalness: 0 })
    this.wire = new THREE.MeshBasicMaterial({ color: 0x7fd4ff, wireframe: true, transparent: true, opacity: 0.35 })

    this._resize = this._resize.bind(this)
    new ResizeObserver(this._resize).observe(container)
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
    if (this.mixer) {
      this.mixer.update(dt)
      this._follow()
    }
    if (this.autoRotate && this.root) this.root.rotation.y += dt * 0.5
    this.controls.update()
    this.renderer.render(this.scene, this.camera)
  }

  clear() {
    if (this.root) {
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
    if (this.skeletonHelper) this.scene.remove(this.skeletonHelper)
    this.skeletonHelper = null
    this.root = null
    this.mixer = null
    this.clips = []
    this.libraryClips = new Set()
    this.action = null
    this.hips = undefined // found again on the next model (see _follow)
    this._hipsLast = null
  }

  async loadArrayBuffer(buffer) {
    const failed = []
    const manager = new THREE.LoadingManager()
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
    if (failed.length) console.warn(`E.Mesh: ${failed.length} texture(s) could not be decoded`)
    this.clear()
    const root = gltf.scene
    let tris = 0
    let verts = 0
    let textured = false
    root.traverse((o) => {
      if (o.isMesh) {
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
    this.clips = gltf.animations || []
    if (this.clips.length) {
      this.mixer = new THREE.AnimationMixer(root)
      this.skeletonHelper = new THREE.SkeletonHelper(root)
      this.skeletonHelper.visible = false
      this.scene.add(this.skeletonHelper)
    }
    this.setMode(this.mode)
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
    const box = new THREE.Box3().setFromObject(this.root)
    const size = box.getSize(new THREE.Vector3())
    const center = box.getCenter(new THREE.Vector3())
    const radius = Math.max(size.length() / 2, 0.1)
    const dist = radius / Math.sin((this.camera.fov * Math.PI) / 360) * 1.05
    const dir = new THREE.Vector3(0.55, 0.32, 0.77).normalize()
    this.camera.position.copy(center).addScaledVector(dir, dist)
    this.controls.target.copy(center)
    this.key.position.set(center.x + 2, 4, center.z + 3) // the light follows too (see _follow)
    this.key.target.position.set(center.x, 0, center.z)
    this.key.target.updateMatrixWorld()
    this._hipsLast = null // the follow starts again from here
    this.camera.near = dist / 100
    this.camera.far = dist * 100
    this.camera.updateProjectionMatrix()
    this.controls.update()
  }

  setMode(mode) {
    this.mode = mode
    if (!this.root) return
    this.root.traverse((o) => {
      if (!o.isMesh) return
      if (mode === 'clay') o.material = this.clay
      else if (mode === 'wireframe') o.material = this.wire
      else o.material = o.userData.original
    })
  }

  setAutoRotate(on) {
    this.autoRotate = on
    if (!on && this.root) this.root.rotation.y = 0
  }

  showSkeleton(on) {
    if (this.skeletonHelper) this.skeletonHelper.visible = on
  }

  play(name) {
    if (!this.mixer) return
    const clip = this.clips.find((c) => c.name === name) || this.clips[0]
    if (!clip) return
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

  pause(paused) {
    if (this.mixer) this.mixer.timeScale = paused ? 0 : 1
  }

  // Jump to a time in the current clip at full strength (no half-finished cross-fade while paused).
  setTime(seconds) {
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
}
