use glam::{Mat4, Quat, Vec3};
use meshopt::{decode_index_buffer, decode_vertex_buffer};
use std::cell::RefCell;

#[allow(dead_code, clippy::excessive_precision)]
mod generated {
    include!("generated/model_asset.rs");
}

use generated::*;

// FIX(audit): node and joint state is sized from the asset (Vec), not fixed MAX_NODES / MAX_JOINTS arrays.
struct PoseBuffer {
    t: Vec<Vec3>,
    r: Vec<Quat>,
    s: Vec<Vec3>,
}

impl PoseBuffer {
    const fn new() -> Self {
        Self { t: Vec::new(), r: Vec::new(), s: Vec::new() }
    }
}

struct RuntimeState {
    pose_a: PoseBuffer,
    pose_b: PoseBuffer,
    world_matrices: Vec<Mat4>,
    // FIX(audit): one joint-matrix buffer per skin, all filled by a single update per frame.
    joint_matrices: Vec<Vec<Mat4>>,
    scratch_verts: Vec<u8>,
    scratch_indices: Vec<u8>,
}

impl RuntimeState {
    const fn new() -> Self {
        Self {
            pose_a: PoseBuffer::new(),
            pose_b: PoseBuffer::new(),
            world_matrices: Vec::new(),
            joint_matrices: Vec::new(),
            scratch_verts: Vec::new(),
            scratch_indices: Vec::new(),
        }
    }
}

thread_local! {
    static STATE: RefCell<RuntimeState> = const { RefCell::new(RuntimeState::new()) };
}

fn eval_clip_into(anim_idx: usize, time_sec: f32, pose: &mut PoseBuffer) {
    let n = NODES.len();
    pose.t.clear();
    pose.r.clear();
    pose.s.clear();
    for node in NODES {
        pose.t.push(Vec3::from_array(node.translation));
        pose.r.push(Quat::from_xyzw(node.rotation[0], node.rotation[1], node.rotation[2], node.rotation[3]));
        pose.s.push(Vec3::from_array(node.scale));
    }

    if let Some(anim) = ANIMATIONS.get(anim_idx) {
        // FIX(bug B1): loop the whole clip on its full length. The pasted code looped every channel on its own
        // last timestamp, so a channel that ends early restarted early and drifted out of step.
        // A channel past its own last key now holds that key (sample_channel clamps), as glTF specifies.
        let t = if anim.duration > 0.0 { time_sec.rem_euclid(anim.duration) } else { 0.0 };
        for ch in anim.channels {
            if ch.target_node >= n || ch.timestamps.is_empty() {
                continue;
            }
            sample_channel(ch, t, pose);
        }
    }
}

/// Evaluates `anim_a` and `anim_b`, crossfades by `blend` [0.0..1.0], then updates world matrices and the
/// joint matrices of every skin. Call it once per frame.
#[no_mangle]
pub extern "C" fn update_scene_blended(anim_a: usize, time_a: f32, anim_b: usize, time_b: f32, blend: f32) {
    STATE.with(|cell| {
        let st = &mut *cell.borrow_mut();
        let alpha = blend.clamp(0.0, 1.0);

        eval_clip_into(anim_a, time_a, &mut st.pose_a);
        if alpha > 0.001 && anim_a != anim_b {
            eval_clip_into(anim_b, time_b, &mut st.pose_b);
            for i in 0..NODES.len() {
                st.pose_a.t[i] = st.pose_a.t[i].lerp(st.pose_b.t[i], alpha);
                st.pose_a.r[i] = st.pose_a.r[i].slerp(st.pose_b.r[i], alpha);
                st.pose_a.s[i] = st.pose_a.s[i].lerp(st.pose_b.s[i], alpha);
            }
        }

        st.world_matrices.clear();
        st.world_matrices.resize(NODES.len(), Mat4::IDENTITY);
        // FIX(audit): walk only the default scene's roots.
        for &root in SCENE_ROOTS {
            update_hierarchy(root, Mat4::IDENTITY, &st.pose_a, &mut st.world_matrices);
        }

        st.joint_matrices.resize(SKINS.len(), Vec::new());
        for (skin_idx, skin) in SKINS.iter().enumerate() {
            let mesh_world_inv = NODES
                .iter()
                .position(|n| n.skin_index == Some(skin_idx))
                .map(|idx| st.world_matrices[idx].inverse())
                .unwrap_or(Mat4::IDENTITY);
            let out = &mut st.joint_matrices[skin_idx];
            out.clear();
            for (j_slot, &joint_node) in skin.joints.iter().enumerate() {
                let ibm = Mat4::from_cols_array_2d(&skin.inverse_bind_matrices[j_slot]);
                out.push(mesh_world_inv * st.world_matrices[joint_node] * ibm);
            }
        }
    });
}

fn update_hierarchy(node_idx: usize, parent_world: Mat4, pose: &PoseBuffer, world_matrices: &mut [Mat4]) {
    let local = Mat4::from_scale_rotation_translation(pose.s[node_idx], pose.r[node_idx], pose.t[node_idx]);
    let world = parent_world * local;
    world_matrices[node_idx] = world;
    for &child in NODES[node_idx].children {
        update_hierarchy(child, world, pose, world_matrices);
    }
}

fn sample_channel(ch: &AnimChannelDef, t: f32, pose: &mut PoseBuffer) {
    let times = ch.timestamps;
    let stride = match ch.property {
        TargetProperty::Rotation => 4,
        TargetProperty::Translation | TargetProperty::Scale => 3,
        TargetProperty::Weights => 1,
    };

    if times.len() == 1 || t <= times[0] {
        apply_value(ch.target_node, ch.property, &ch.values[0..stride], pose);
        return;
    }

    let k = match times.binary_search_by(|probe| probe.partial_cmp(&t).unwrap()) {
        Ok(idx) => idx.min(times.len().saturating_sub(2)),
        Err(idx) => idx.saturating_sub(1).min(times.len().saturating_sub(2)),
    };

    let t0 = times[k];
    let t1 = times[k + 1];
    let dt = (t1 - t0).max(1e-6);
    let u = ((t - t0) / dt).clamp(0.0, 1.0);

    match ch.interpolation {
        Interpolation::Step => {
            let start = k * stride;
            apply_value(ch.target_node, ch.property, &ch.values[start..start + stride], pose);
        }
        Interpolation::Linear => {
            let v0 = &ch.values[k * stride..(k + 1) * stride];
            let v1 = &ch.values[(k + 1) * stride..(k + 2) * stride];
            if ch.property == TargetProperty::Rotation {
                let q0 = Quat::from_xyzw(v0[0], v0[1], v0[2], v0[3]).normalize();
                let q1 = Quat::from_xyzw(v1[0], v1[1], v1[2], v1[3]).normalize();
                pose.r[ch.target_node] = q0.slerp(q1, u);
            } else {
                let out = [
                    v0[0] + (v1[0] - v0[0]) * u,
                    v0[1] + (v1[1] - v0[1]) * u,
                    v0[2] + (v1[2] - v0[2]) * u,
                ];
                apply_value(ch.target_node, ch.property, &out, pose);
            }
        }
        Interpolation::CubicSpline => {
            let block = stride * 3;
            let vk = &ch.values[k * block + stride..k * block + 2 * stride];
            let bk = &ch.values[k * block + 2 * stride..k * block + 3 * stride];
            let ak1 = &ch.values[(k + 1) * block..(k + 1) * block + stride];
            let vk1 = &ch.values[(k + 1) * block + stride..(k + 1) * block + 2 * stride];

            let u2 = u * u;
            let u3 = u2 * u;
            let h00 = 2.0 * u3 - 3.0 * u2 + 1.0;
            let h10 = dt * (u3 - 2.0 * u2 + u);
            let h01 = -2.0 * u3 + 3.0 * u2;
            let h11 = dt * (u3 - u2);

            let mut out = [0.0f32; 4];
            for c in 0..stride {
                out[c] = h00 * vk[c] + h10 * bk[c] + h01 * vk1[c] + h11 * ak1[c];
            }
            if ch.property == TargetProperty::Rotation {
                pose.r[ch.target_node] = Quat::from_xyzw(out[0], out[1], out[2], out[3]).normalize();
            } else {
                apply_value(ch.target_node, ch.property, &out[..stride], pose);
            }
        }
    }
}

fn apply_value(node: usize, prop: TargetProperty, v: &[f32], pose: &mut PoseBuffer) {
    match prop {
        TargetProperty::Translation => pose.t[node] = Vec3::new(v[0], v[1], v[2]),
        TargetProperty::Scale => pose.s[node] = Vec3::new(v[0], v[1], v[2]),
        TargetProperty::Rotation => {
            pose.r[node] = Quat::from_xyzw(v[0], v[1], v[2], v[3]).normalize()
        }
        TargetProperty::Weights => {}
    }
}

// --- On-Demand Fast meshopt Decompression Into Scratch Buffer ---

fn get_lod_ref(mesh: usize, prim: usize, lod: usize) -> &'static CompressedMesh {
    let p = &MESHES[mesh].primitives[prim];
    match lod {
        0 => &p.full,
        1 => &p.near,
        2 => &p.mid,
        _ => &p.far,
    }
}

#[no_mangle]
pub extern "C" fn decode_lod(mesh: usize, prim: usize, lod: usize) -> u32 {
    let cm = get_lod_ref(mesh, prim, lod);
    let stride = std::mem::size_of::<Vertex>();
    // FIX(bug B6): report decode failures (bit 1 = vertices ok, bit 2 = indices ok) instead of ignoring them.
    STATE.with(|cell| {
        let mut ok = 0u32;
        let mut st = cell.borrow_mut();
        // FIX(compile): meshopt 0.7 has decode_vertex_buffer::<T>(encoded, count) -> Result<Vec<T>> and
        // decode_index_buffer::<T>(encoded, count) -> Result<Vec<T>>, not the in-place 4-arg/2-arg forms pasted.
        // Kept the pasted behaviour of ignoring decode errors (buffers then stay zero-filled).
        st.scratch_verts.clear();
        st.scratch_verts.resize(cm.vertex_count * stride, 0);
        if let Ok(v) = decode_vertex_buffer::<Vertex>(cm.v_compressed, cm.vertex_count) {
            let bytes = unsafe { std::slice::from_raw_parts(v.as_ptr() as *const u8, v.len() * stride) };
            st.scratch_verts.copy_from_slice(bytes);
            ok |= 1;
        }

        st.scratch_indices.clear();
        st.scratch_indices.resize(cm.index_count * 4, 0);
        if let Ok(ix) = decode_index_buffer::<u32>(cm.i_compressed, cm.index_count) {
            let bytes = unsafe { std::slice::from_raw_parts(ix.as_ptr() as *const u8, ix.len() * 4) };
            st.scratch_indices.copy_from_slice(bytes);
            ok |= 2;
        }
        ok
    })
}

#[no_mangle]
pub extern "C" fn get_decoded_verts_ptr() -> *const u8 {
    STATE.with(|c| c.borrow().scratch_verts.as_ptr())
}
#[no_mangle]
pub extern "C" fn get_decoded_verts_len() -> usize {
    STATE.with(|c| c.borrow().scratch_verts.len())
}
#[no_mangle]
pub extern "C" fn get_decoded_indices_ptr() -> *const u8 {
    STATE.with(|c| c.borrow().scratch_indices.as_ptr())
}
#[no_mangle]
pub extern "C" fn get_decoded_indices_len() -> usize {
    STATE.with(|c| c.borrow().scratch_indices.len())
}

// --- Scene, AABB, Material, Animation & Texture Exports ---

#[no_mangle]
pub extern "C" fn get_scene_aabb_ptr() -> *const f32 { SCENE_AABB.as_ptr() }
#[no_mangle]
pub extern "C" fn get_node_count() -> usize { NODES.len() }
#[no_mangle]
pub extern "C" fn get_node_mesh(node: usize) -> i32 {
    NODES[node].mesh_index.map(|m| m as i32).unwrap_or(-1)
}
#[no_mangle]
pub extern "C" fn get_node_skin(node: usize) -> i32 {
    NODES[node].skin_index.map(|s| s as i32).unwrap_or(-1)
}
#[no_mangle]
pub extern "C" fn get_node_world_matrix_ptr(node: usize) -> *const f32 {
    STATE.with(|c| c.borrow().world_matrices[node].as_ref().as_ptr())
}
#[no_mangle]
pub extern "C" fn is_node_winding_inverted(node: usize) -> u32 {
    STATE.with(|c| if c.borrow().world_matrices[node].determinant() < 0.0 { 1 } else { 0 })
}
#[no_mangle]
pub extern "C" fn get_joint_matrices_ptr(skin: usize) -> *const f32 {
    STATE.with(|c| c.borrow().joint_matrices.get(skin).map(|v| v.as_ptr() as *const f32).unwrap_or(std::ptr::null()))
}
#[no_mangle]
pub extern "C" fn get_joint_count(skin: usize) -> usize {
    SKINS.get(skin).map(|s| s.joints.len()).unwrap_or(0)
}
#[no_mangle]
pub extern "C" fn get_anim_count() -> usize { ANIMATIONS.len() }
#[no_mangle]
pub extern "C" fn get_anim_name_ptr(idx: usize) -> *const u8 { ANIMATIONS[idx].name.as_ptr() }
#[no_mangle]
pub extern "C" fn get_anim_name_len(idx: usize) -> usize { ANIMATIONS[idx].name.len() }
#[no_mangle]
pub extern "C" fn get_primitive_count(mesh: usize) -> usize { MESHES[mesh].primitives.len() }
#[no_mangle]
pub extern "C" fn get_primitive_material(mesh: usize, prim: usize) -> usize {
MESHES[mesh].primitives[prim].material_index
}
#[no_mangle]
pub extern "C" fn get_texture_count() -> usize { TEXTURES.len() }
#[no_mangle]
pub extern "C" fn get_texture_ptr(idx: usize) -> *const u8 { TEXTURES[idx].bytes.as_ptr() }
#[no_mangle]
pub extern "C" fn get_texture_len(idx: usize) -> usize { TEXTURES[idx].bytes.len() }
#[no_mangle]
pub extern "C" fn get_material_count() -> usize { MATERIALS.len() }
#[no_mangle]
pub extern "C" fn get_material_ptr(idx: usize) -> *const MaterialDef {
MATERIALS.get(idx).map(|m| m as *const MaterialDef).unwrap_or(std::ptr::null())
}
