// Khronos glTF-Validator on one or more GLB files: prints a short JSON summary per file, exits 1 on any error.
//   node tests/validate_glb.mjs outputs/jobs/<id>/model.glb [more.glb ...]
import fs from 'node:fs'
import validator from 'gltf-validator'

let failed = false
const results = []
for (const file of process.argv.slice(2)) {
  const data = new Uint8Array(fs.readFileSync(file))
  const r = await validator.validateBytes(data, { maxIssues: 10000 })
  const i = r.issues
  results.push({
    file,
    errors: i.numErrors,
    warnings: i.numWarnings,
    info: r.info && {
      version: r.info.version, generator: r.info.generator, meshes: r.info.meshCount, materials: r.info.materialCount,
      textures: r.info.textureCount, images: r.info.imageCount, skins: r.info.skinCount, animations: r.info.animationCount,
      triangles: r.info.totalTriangleCount, vertices: r.info.totalVertexCount,
    },
    firstErrors: i.messages.filter((m) => m.severity === 0).slice(0, 5).map((m) => `${m.code}: ${m.message} (${m.pointer || ''})`),
  })
  if (i.numErrors > 0) failed = true
}
console.log(JSON.stringify(results, null, 1))
process.exit(failed ? 1 : 0)
