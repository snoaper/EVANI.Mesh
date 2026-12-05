//! Test probe (not part of the pasted pipeline): how much meshopt's simplify() reduces a model with the
//! converter's settings (near 20%/0.004, mid 6%/0.015, far 1.5%/0.04), with SimplifyOptions::LockBorder vs None,
//! on (a) the mesh as the converter feeds it (one vertex per triangle corner when the source has no tangents)
//! and (b) the original welded index buffer. Also counts open (border) edges of the welded mesh.
use meshopt::{simplify, SimplifyOptions, VertexDataAdapter};
use std::collections::HashMap;

fn main() {
    let path = std::env::args().nth(1).expect("usage: lodprobe <model.glb>");
    let (doc, buffers, _) = gltf::import(&path).expect("read glb");
    let cfgs = [("near", 0.20f32, 0.004f32), ("mid", 0.06, 0.015), ("far", 0.015, 0.04)];
    for mesh in doc.meshes() {
        for prim in mesh.primitives() {
            let r = prim.reader(|b| Some(&buffers[b.index()]));
            let pos: Vec<[f32; 3]> = r.read_positions().unwrap().collect();
            let idx: Vec<u32> = r
                .read_indices()
                .map(|i| i.into_u32().collect())
                .unwrap_or((0..pos.len() as u32).collect());
            // open edges of the welded mesh (by vertex index, and by position, which ignores UV seams)
            let mut by_index: HashMap<(u32, u32), u32> = HashMap::new();
            let mut by_pos: HashMap<([u32; 3], [u32; 3]), u32> = HashMap::new();
            let bits = |i: u32| {
                let p = pos[i as usize];
                [p[0].to_bits(), p[1].to_bits(), p[2].to_bits()]
            };
            for t in idx.chunks_exact(3) {
                for e in [(t[0], t[1]), (t[1], t[2]), (t[2], t[0])] {
                    *by_index.entry((e.0.min(e.1), e.0.max(e.1))).or_default() += 1;
                    let (a, b) = (bits(e.0), bits(e.1));
                    *by_pos.entry(if a < b { (a, b) } else { (b, a) }).or_default() += 1;
                }
            }
            let open_idx = by_index.values().filter(|&&c| c == 1).count();
            let open_pos = by_pos.values().filter(|&&c| c == 1).count();
            println!(
                "mesh {} prim {}: {} verts, {} tris, open edges by index {} (of {}), by position {} (of {})",
                mesh.index(), prim.index(), pos.len(), idx.len() / 3, open_idx, by_index.len(), open_pos, by_pos.len()
            );
            let welded = VertexDataAdapter::new(bytes_of(&pos), 12, 0).unwrap();
            let soup: Vec<[f32; 3]> = idx.iter().map(|&i| pos[i as usize]).collect();
            let soup_idx: Vec<u32> = (0..soup.len() as u32).collect();
            let soup_ad = VertexDataAdapter::new(bytes_of(&soup), 12, 0).unwrap();
            for (label, ind, ad) in [
                ("converter input (split corners)", &soup_idx, &soup_ad),
                ("original welded mesh", &idx, &welded),
            ] {
                for opt in [("LockBorder", SimplifyOptions::LockBorder), ("None", SimplifyOptions::None)] {
                    let mut row = String::new();
                    for (name, ratio, err) in cfgs {
                        let target = ((ind.len() as f32 * ratio) as usize / 3) * 3;
                        let mut e = 0f32;
                        let out = simplify(ind, ad, target.max(3), err, opt.1, Some(&mut e));
                        row += &format!(
                            "  {name}: {} tris ({:.1}%, err {:.4})",
                            out.len() / 3,
                            100.0 * out.len() as f32 / ind.len() as f32,
                            e
                        );
                    }
                    println!("  {label:34} {:10}{row}", opt.0);
                }
            }
        }
    }
}

fn bytes_of(v: &[[f32; 3]]) -> &[u8] {
    unsafe { std::slice::from_raw_parts(v.as_ptr() as *const u8, v.len() * 12) }
}
