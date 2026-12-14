"""Download variants and estimates. All transformations target separate GLBs."""
from __future__ import annotations

import io
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image

from . import export
from .colour_match import _read_glb, _view, _write_glb
from .codegen.glbread import Glb


def estimate(path: Path, blender: bool):
    import json,struct
    with path.open("rb") as f:
        header=f.read(20)
        doc=json.loads(f.read(struct.unpack_from("<I",header,12)[0]))
    byte_count=path.stat().st_size
    images=sum(doc["bufferViews"][img["bufferView"]]["byteLength"] for img in doc.get("images",[]) if "bufferView" in img)
    base=byte_count-images
    return {"web":int(base*.91+images*.30),
            "mobile":int(base*(.43 if blender else .90)+images*.13), "decimation":blender}


def optimize(src:Path,dest:Path,side:int,quality:int):
    doc,binary=_read_glb(src)
    changes={}
    for img in doc.get("images",[]):
        if "bufferView" not in img:
            continue
        i=img["bufferView"]
        original=_view(doc,binary,i)
        with Image.open(io.BytesIO(original)) as decoded:
            if decoded.width*decoded.height>40_000_000:
                raise ValueError("This texture is too large to optimize.")
            decoded.thumbnail((side,side),Image.Resampling.LANCZOS)
            rgba=decoded.convert("RGBA")
            stream=io.BytesIO()
            if rgba.getchannel("A").getextrema()[0]<255:
                rgba.save(stream,"PNG",optimize=True)
                mime="image/png"
            else:
                rgba.convert("RGB").save(stream,"JPEG",quality=quality,subsampling=0,optimize=True)
                mime="image/jpeg"
        if len(stream.getvalue())<len(original):
            changes[i]=stream.getvalue()
            img["mimeType"]=mime

    glb=Glb(src)
    # glTF vertex attributes must keep four-byte alignment. Compact unshared
    # float UV pairs, preserving seam positions and animation data.
    accessors=doc["accessors"]
    seen=set()
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            for semantic,idx in primitive["attributes"].items():
                a=accessors[idx]
                if idx in seen or not semantic.startswith("TEXCOORD_") or a.get("componentType")!=5126:
                    continue
                seen.add(idx)
                if a.get("byteOffset",0) or "sparse" in a or "bufferView" not in a:
                    continue
                k=a["bufferView"]
                view=doc["bufferViews"][k]
                if ("byteStride" in view or view["byteLength"]!=a["count"]*8 or
                        sum(other.get("bufferView")==k for other in accessors)!=1):
                    continue
                uv=glb.accessor(idx)
                if uv.min()<0 or uv.max()>1:
                    continue
                coords=np.rint(uv*65535).astype("<u2")
                changes[k]=coords.tobytes()
                a.update(componentType=5123,normalized=True)
                for key in ["min","max"]:
                    if key in a:
                        a[key]=getattr(coords,key)(axis=0).tolist()
    buf=bytearray()
    for k,v in enumerate(doc["bufferViews"]):
        data=changes.get(k)
        if data is None: data=_view(doc,binary,k)
        buf.extend(b"\0"*((-len(buf))%4))
        v.update(byteOffset=len(buf),byteLength=len(data))
        buf.extend(data)
    doc["buffers"][0]["byteLength"]=len(buf)
    _write_glb(dest,doc,bytes(buf))


def build(s,model,source,kind,progress):
    out=model.path / (kind+".glb")
    original=export.glb_info(source)
    compact=kind=="mobile"
    note=""
    with tempfile.TemporaryDirectory(dir=model.path) as temp:
        temp=Path(temp)
        candidate=source
        if compact and s.blender.is_file() and original["triangles"]>=1000:
            progress(.15,"Reducing triangle count in Blender")
            reduced=temp/"reduced.glb"
            try:
                export.run_blender(s.blender,"reduce.py",["--source",source,"--target",reduced,"--ratio","0.35"],
                                   s.job_log/"blender.log",timeout=600)
                info=export.normalize_rig(reduced)
                if (set(info["animations"])!=set(original["animations"]) or info["joints"]!=original["joints"]
                        or info["triangles"]>=original["triangles"] or info["textures"]<original["textures"]):
                    raise ValueError("The reduced mesh did not preserve the source attributes.")
                candidate=reduced
            except (OSError,ValueError,RuntimeError) as exc:
                note="Kept the geometry and optimized textures only. "+str(exc)[:180]
        progress(.74,"Packing textures and UVs")
        final=temp/"optimized.glb"
        optimize(candidate,final,512 if compact else 1024,73 if compact else 88)
        result=export.glb_info(final)
        if result["bytes"]>original["bytes"]:
            # Do not call a larger file an optimization.
            optimize(source,final,512 if compact else 1024,73 if compact else 88)
            result=export.glb_info(final)
        final.replace(out)
    model.files[kind]=out.name
    return {"format":kind,"bytes":result["bytes"],"triangles":result["triangles"],
            "has_animation":bool(result["animations"]),"source_bytes":original["bytes"],"note":note}
