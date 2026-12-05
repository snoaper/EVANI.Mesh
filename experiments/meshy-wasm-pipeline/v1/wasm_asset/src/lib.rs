use glam::{Mat4, Quat, Vec3};
use std::cell::RefCell;

#[allow(dead_code, clippy::excessive_precision)]
mod generated {
    include!("generated/model_asset.rs");
}

use generated::*;

const MAX_NODES: usize = 256;
const MAX_JOINTS: usize = 128;

struct RuntimeState {
    local_t: [Vec3; MAX_NODES],
    local_r: [Quat; MAX_NODES],
    local_s: [Vec3; MAX_NODES],
    world_matrices: [Mat4; MAX_NODES],
    joint_matrices: [Mat4; MAX_JOINTS],
}

impl RuntimeState {
    const fn new() -> Self {
        Self {
            local_t: [Vec3::ZERO; MAX_NODES],
            local_r: [Quat::IDENTITY; MAX_NODES],
            local_s: [Vec3::ONE; MAX_NODES],
            world_matrices: [Mat4::IDENTITY; MAX_NODES],
            joint_matrices: [Mat4::IDENTITY; MAX_JOINTS],
        }
    }
}

thread_local! {
    static STATE: RefCell<RuntimeState> = const { RefCell::new(RuntimeState::new()) };
}

#[no_mangle]
pub extern "C" fn update_scene(anim_idx: usize, time_sec: f32, skin_idx: usize) {
    STATE.with(|cell| {
        let mut st = cell.borrow_mut();
        let node_count = NODES.len().min(MAX_NODES);

        for i in 0..node_count {
            st.local_t[i] = Vec3::from_array(NODES[i].translation);
            st.local_r[i] = Quat::from_xyzw(
                NODES[i].rotation[0],
                NODES[i].rotation[1],
                NODES[i].rotation[2],
                NODES[i].rotation[3],
            );
            st.local_s[i] = Vec3::from_array(NODES[i].scale);
        }

        if let Some(anim) = ANIMATIONS.get(anim_idx) {
            for ch in anim.channels {
                if ch.target_node >= node_count || ch.timestamps.is_empty() {
                    continue;
                }
                let duration = *ch.timestamps.last().unwrap_or(&0.0);
                let t = if duration > 0.0 { time_sec % duration } else { 0.0 };
                sample_channel(ch, t, &mut st);
            }
        }

        for i in 0..node_count {
            if NODES[i].parent.is_none() {
                update_hierarchy(i, Mat4::IDENTITY, &mut st);
            }
        }

        if let Some(skin) = SKINS.get(skin_idx) {
            let mesh_world_inv = NODES
                .iter()
                .position(|n| n.skin_index == Some(skin_idx))
                .map(|idx| st.world_matrices[idx].inverse())
                .unwrap_or(Mat4::IDENTITY);

            for (j_slot, &joint_node) in skin.joints.iter().enumerate().take(MAX_JOINTS) {
                let ibm = Mat4::from_cols_array_2d(&skin.inverse_bind_matrices[j_slot]);
                st.joint_matrices[j_slot] = mesh_world_inv * st.world_matrices[joint_node] * ibm;
            }
        }
    });
}

fn update_hierarchy(node_idx: usize, parent_world: Mat4, st: &mut RuntimeState) {
    let local = Mat4::from_scale_rotation_translation(
        st.local_s[node_idx],
        st.local_r[node_idx],
        st.local_t[node_idx],
    );
    let world = parent_world * local;
    st.world_matrices[node_idx] = world;

    for &child in NODES[node_idx].children {
        if child < MAX_NODES {
            update_hierarchy(child, world, st);
        }
    }
}

fn sample_channel(ch: &AnimChannelDef, t: f32, st: &mut RuntimeState) {
    let times = ch.timestamps;
    let stride = match ch.property {
        TargetProperty::Rotation => 4,
        TargetProperty::Translation | TargetProperty::Scale => 3,
        TargetProperty::Weights => 1,
    };

    if times.len() == 1 || t <= times[0] {
        apply_value(ch.target_node, ch.property, &ch.values[0..stride], st);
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
            apply_value(ch.target_node, ch.property, &ch.values[start..start + stride], st);
        }
        Interpolation::Linear => {
            let v0 = &ch.values[k * stride..(k + 1) * stride];
            let v1 = &ch.values[(k + 1) * stride..(k + 2) * stride];
            if ch.property == TargetProperty::Rotation {
                let q0 = Quat::from_xyzw(v0[0], v0[1], v0[2], v0[3]).normalize();
                let q1 = Quat::from_xyzw(v1[0], v1[1], v1[2], v1[3]).normalize();
                st.local_r[ch.target_node] = q0.slerp(q1, u);
            } else {
                let out = [
                    v0[0] + (v1[0] - v0[0]) * u,
                    v0[1] + (v1[1] - v0[1]) * u,
                    v0[2] + (v1[2] - v0[2]) * u,
                ];
                apply_value(ch.target_node, ch.property, &out, st);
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
                st.local_r[ch.target_node] = Quat::from_xyzw(out[0], out[1], out[2], out[3]).normalize();
            } else {
                apply_value(ch.target_node, ch.property, &out[..stride], st);
            }
        }
    }
}

fn apply_value(node: usize, prop: TargetProperty, v: &[f32], st: &mut RuntimeState) {
    match prop {
        TargetProperty::Translation => st.local_t[node] = Vec3::new(v[0], v[1], v[2]),
        TargetProperty::Scale => st.local_s[node] = Vec3::new(v[0], v[1], v[2]),
        TargetProperty::Rotation => {
            st.local_r[node] = Quat::from_xyzw(v[0], v[1], v[2], v[3]).normalize()
        }
        TargetProperty::Weights => {}
    }
}

// --- Zero-Copy Scene, Mesh, Material & Texture Exports ---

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
pub extern "C" fn get_joint_matrices_ptr() -> *const f32 {
    STATE.with(|c| c.borrow().joint_matrices.as_ptr() as *const f32)
}
#[no_mangle]
pub extern "C" fn get_anim_count() -> usize { ANIMATIONS.len() }

#[no_mangle]
pub extern "C" fn get_primitive_count(mesh: usize) -> usize {
    MESHES[mesh].primitives.len()
}
#[no_mangle]
pub extern "C" fn get_primitive_material(mesh: usize, prim: usize) -> usize {
    MESHES[mesh].primitives[prim].material_index
}
#[no_mangle]
pub extern "C" fn get_vertices_ptr(mesh: usize, prim: usize, lod: usize) -> *const u8 {
    let p = &MESHES[mesh].primitives[prim];
    match lod {
        0 => p.full.vertices.as_ptr(),
        1 => p.near.vertices.as_ptr(),
        2 => p.mid.vertices.as_ptr(),
        _ => p.far.vertices.as_ptr(),
    }
}
#[no_mangle]
pub extern "C" fn get_vertices_len(mesh: usize, prim: usize, lod: usize) -> usize {
    let p = &MESHES[mesh].primitives[prim];
    match lod {
        0 => p.full.vertices.len(),
        1 => p.near.vertices.len(),
        2 => p.mid.vertices.len(),
        _ => p.far.vertices.len(),
    }
}
#[no_mangle]
pub extern "C" fn get_indices_ptr(mesh: usize, prim: usize, lod: usize) -> *const u8 {
    let p = &MESHES[mesh].primitives[prim];
    match lod {
        0 => p.full.indices.as_ptr(),
        1 => p.near.indices.as_ptr(),
        2 => p.mid.indices.as_ptr(),
        _ => p.far.indices.as_ptr(),
    }
}
#[no_mangle]
pub extern "C" fn get_indices_len(mesh: usize, prim: usize, lod: usize) -> usize {
    let p = &MESHES[mesh].primitives[prim];
    match lod {
        0 => p.full.indices.len(),
        1 => p.near.indices.len(),
        2 => p.mid.indices.len(),
        _ => p.far.indices.len(),
    }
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
