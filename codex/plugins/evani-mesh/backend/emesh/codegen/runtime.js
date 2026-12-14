// E.Mesh code runtime: rebuilds a fitted model in the browser and varies it by seed.
//
// One source for three users: the emitted single-file program (minified into it by
// tools/build-codegen.mjs), the E.Mesh tab's live preview (bundled into web/dist/emesh.js)
// and the measuring tool (which also draws the original GLB through the same shader).
//
// REFERENCE is set by the build: true keeps the original-GLB drawing path used for scoring.

const ILLEGAL=[0,10,13,60];

// Bytes travel as 7-bit characters. A value the page could not hold as plain text (NUL, a line
// break, "<") is folded with the next 7 bits into one two-byte character.
export function unpack(text) {
  const out=new Uint8Array(text.length*7>>2);
  let acc=0, bits=0, n=0;
  const push=v=>{
    acc=acc<<7|v; bits+=7;
    if (bits>=8) { bits-=8; out[n++]=acc>>bits; acc&=(1<<bits)-1; }
  };
  for (let i=0;i<text.length;i++) {
    const c=text.charCodeAt(i);
    if (c===10||c===13) continue;
    if (c<128) push(c);
    else if (c<640) { push(ILLEGAL[(c>>7)-1]); push(c&127); }
    else push(ILLEGAL[c&127]);
  }
  return out.subarray(0,n);
}

async function inflate(bytes) {
  const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

// The data block holds the compressed streams one after another; fit.z lists their lengths.
export async function streams(fit, data) {
  const packed=typeof data==='string' ? unpack(data) : data;
  let at=0;
  return Promise.all(fit.z.map(length=>inflate(packed.subarray(at,at+=length))));
}

function detailField(spec, bytes) {
  const [width,height]=spec.size, area=width*height, depthSize=area/4;
  const coeff=new Int8Array(bytes.buffer,bytes.byteOffset+depthSize);
  if (coeff.length!==10*area) throw Error('Invalid front detail field');
  const pixels=Array.from({length:3},()=>new Uint8Array(4*area));
  const line=new Float32Array(Math.max(width,height));
  const steps=[1,1,1,2,2,2,2,2,2,2];
  const plane=new Float32Array(area);
  function restore(start,stride,half) {
    const high=start+half*stride;
    for (let k=0;k<half;k++) line[2*k]=plane[start+k*stride]-.25*(
      plane[high+Math.max(0,k-1)*stride]+plane[high+k*stride]);
    for (let k=0;k<half;k++) line[2*k+1]=plane[high+k*stride]+.5*(line[2*k]+line[2*Math.min(k+1,half-1)]);
    for (let k=0;k<2*half;k++) plane[start+k*stride]=line[k];
  }
  for (let c=0;c<10;c++) {
    for (let y=0;y<height;y++) for (let x=0;x<width;x++) {
      const i=y*width+x;
      plane[i]=coeff[c*area+i]*(x<width/8 && y<height/8 ? 1 : steps[c]);
    }
    for (let level=2;level>=0;level--) {
      const h=height>>level, w=width>>level;
      for (let x=0;x<w;x++) restore(x,width,h/2);
      for (let y=0;y<h;y++) restore(y*width,1,w/2);
    }
    for (let i=0;i<area;i++) pixels[c>>2][4*i+(c&3)]=Math.max(0,Math.min(255,Math.round(128+plane[i])));
  }
  if (spec.chroma) {
    const colour=pixels[0];
    for (let i=0;i<colour.length;i+=4) {
      const red=colour[i+1]-128, blue=colour[i+2]-128;
      const green=colour[i]-.5*(red+blue);
      colour[i]=Math.max(0,Math.min(255,Math.round(green+2*red)));
      colour[i+1]=Math.max(0,Math.min(255,Math.round(green)));
      colour[i+2]=Math.max(0,Math.min(255,Math.round(green+2*blue)));
    }
  }
  for (let y=0;y<height/2;y++) for (let x=1;x<width/2;x++) {
    const i=y*(width/2)+x;
    bytes[i]+=bytes[i-1];
  }
  for (let y=0;y<height;y++) for (let x=0;x<width;x++) {
    pixels[2][4*(y*width+x)+2]=bytes[(y>>1)*(width>>1)+(x>>1)];
  }
  return {maps:pixels.map(data=>({width,height,data})),
          box:[...spec.origin,spec.resolution/width,spec.resolution/height]};
}

function crossingField(shape,nx,ny,nz) {
  const field=new Int8Array(nx*ny*nz);
  const rows=nx*ny, sx=ny*nz;
  for (let row=0;row<rows;row++) for (let z=0;z<nz;z++) {
    field[row*nz+z]=shape[(z>>3)*rows+row]&(128>>(z&7)) ? -1 : 1;
  }
  let at=rows*Math.ceil(nz/8);
  for (let x=0;x<nx;x++) for (let y=0;y<ny;y++) for (let z=0;z<nz;z++) {
    const i=(x*ny+y)*nz+z, inside=field[i]<0;
    if ((x>0 && (field[i-sx]<0)!==inside) || (x+1<nx && (field[i+sx]<0)!==inside) ||
        (y>0 && (field[i-nz]<0)!==inside) || (y+1<ny && (field[i+nz]<0)!==inside) ||
        (z>0 && (field[i-1]<0)!==inside) || (z+1<nz && (field[i+1]<0)!==inside)) {
      field[i]*=shape[at++];
    }
  }
  if (at!==shape.length) throw Error('Invalid shape field');
  return field;
}

function mirroredField(data, size, axis, repeats, distanceStep=1) {
  const order=[axis,...[0,1,2].filter(i=>i!==axis)];
  const [nx,ny,nz]=order.map(i=>size[i]);
  const half=Math.ceil(nx/2), tail=nx-half, sx=ny*nz;
  const block=24, by=Math.ceil(ny/block), bz=Math.ceil(nz/block);
  const shifts=repeats ? 4*Math.ceil(tail/block)*by*bz : 0;
  const baseRows=half*ny, tailRows=tail*ny, levels=Math.ceil(nz/8);
  const tailStart=shifts+baseRows*levels;
  const grid=new Int8Array(nx*sx);
  function source(x,y,z) {
    let a=x-half, b=y, c=z;
    if (repeats) {
      const start=Math.floor(a/block)*block;
      const patch=4*((start/block*by+Math.floor(y/block))*bz+Math.floor(z/block));
      if (data[patch+3]) a=start+Math.min(start+block,tail)-1-a;
      a+=data[patch]<<24>>24;
      b+=data[patch+1]<<24>>24;
      c+=data[patch+2]<<24>>24;
    }
    return a>=0 && a<tail && b>=0 && b<ny && c>=0 && c<nz
      ? ((tail-1-a)*ny+b)*nz+c : -1;
  }
  for (let x=0;x<nx;x++) for (let y=0;y<ny;y++) for (let z=0;z<nz;z++) {
    const mask=128>>(z&7), i=(x*ny+y)*nz+z;
    const tailBit=tailStart+(z>>3)*tailRows+(x-half)*ny+y;
    const inside=x<half ? data[shifts+(z>>3)*baseRows+x*ny+y]&mask
      : Boolean(data[tailBit]&mask)!==(grid[source(x,y,z)]<0);
    grid[i]=inside ? -1 : 1;
  }
  let at=tailStart+tailRows*levels;
  for (let x=0;x<nx;x++) for (let y=0;y<ny;y++) for (let z=0;z<nz;z++) {
    const i=(x*ny+y)*nz+z, inside=grid[i]<0;
    if ((x>0 && (grid[i-sx]<0)!==inside) || (x+1<nx && (grid[i+sx]<0)!==inside) ||
        (y>0 && (grid[i-nz]<0)!==inside) || (y+1<ny && (grid[i+nz]<0)!==inside) ||
        (z>0 && (grid[i-1]<0)!==inside) || (z+1<nz && (grid[i+1]<0)!==inside)) {
      const distance=x<half ? data[at++] : Math.max(1,
        (Math.abs(grid[source(x,y,z)])||1)+(data[at++]<<24>>24)*distanceStep);
      grid[i]*=distance;
    }
  }
  if (at!==data.length) throw Error('Invalid mirrored shape field');
  if (axis===0) return grid;
  const layout=[size[1]*size[2],size[2],1];
  const [dx,dy,dz]=order.map(i=>layout[i]);
  const field=new Int8Array(grid.length);
  for (let x=0;x<nx;x++) for (let y=0;y<ny;y++) for (let z=0;z<nz;z++) {
    field[x*dx+y*dy+z*dz]=grid[(x*ny+y)*nz+z];
  }
  return field;
}

function expandMaterial(materials, occupied, dims, axis, paletteBytes) {
  const stride=[dims[1]*dims[2],dims[2],1];
  const offset=[];
  for (let x=-2;x<=2;x++) for (let y=-2;y<=2;y++) for (let z=-2;z<=2;z++) {
    if (x*x+y*y+z*z<=6) offset.push([x*x+y*y+z*z,x,y,z]);
  }
  offset.sort((a,b)=>a[0]-b[0]);
  const left=new Set(occupied.filter(key=>2*(Math.floor(key/stride[axis])%dims[axis])<=dims[axis]-1));
  const keys=occupied.map(key=>{
    if (left.has(key)) return key;
    const p=stride.map((step,i)=>Math.floor(key/step)%dims[i]);
    p[axis]=dims[axis]-1-p[axis];
    for (const [,x,y,z] of offset) {
      const a=p[0]+x, b=p[1]+y, c=p[2]+z;
      if (a<0||a>=dims[0]||b<0||b>=dims[1]||c<0||c>=dims[2]) continue;
      const candidate=a*stride[0]+b*stride[1]+c;
      if (left.has(candidate)) return candidate;
    }
    return key;
  });
  const shared=[...new Set(keys)].sort((a,b)=>a-b);
  const ids=new Map(shared.map((key,i)=>[key,i]));
  const first=new Map(occupied.map((key,i)=>[key,i]));
  const secondary=keys.map((key,i)=>first.get(key)!==i);
  const count=paletteBytes?1:8, patch=paletteBytes+count*shared.length;
  let at=patch+Math.ceil(secondary.filter(Boolean).length/8);
  const expanded=new Uint8Array(paletteBytes+count*keys.length);
  expanded.set(materials.subarray(0,paletteBytes));
  let correction=0;
  for (let i=0;i<keys.length;i++) {
    const id=ids.get(keys[i]);
    const corrected=secondary[i] && (materials[patch+(correction>>3)]&(128>>(correction&7)));
    if (secondary[i]) correction++;
    for (let c=0;c<count;c++) {
      expanded[paletteBytes+c*keys.length+i]=corrected ? materials[at++] : materials[paletteBytes+c*shared.length+id];
    }
  }
  if (at!==materials.length) throw Error('Invalid mirrored material field');
  return expanded;
}

function vertexNormals(positions, indices, smooth) {
  const normals=new Float32Array(positions.length);
  for (let i=0; i<indices.length; i+=3) {
    const a=3*indices[i], b=3*indices[i+1], c=3*indices[i+2];
    const ux=positions[b]-positions[a], uy=positions[b+1]-positions[a+1], uz=positions[b+2]-positions[a+2];
    const vx=positions[c]-positions[a], vy=positions[c+1]-positions[a+1], vz=positions[c+2]-positions[a+2];
    const x=uy*vz-uz*vy, y=uz*vx-ux*vz, z=ux*vy-uy*vx;
    for (const v of [a,b,c]) {
      normals[v]+=x;
      normals[v+1]+=y;
      normals[v+2]+=z;
    }
  }
  for (let i=0; i<normals.length; i+=3) {
    const len=Math.hypot(normals[i],normals[i+1],normals[i+2])||1;
    for (let j=0; j<3; j++) normals[i+j]/=len;
  }
  if (smooth) {
    // Suppress quantization noise in smooth areas while keeping hard edges.
    const smoothed=normals.slice();
    for (let t=0;t<indices.length;t+=3) for (let k=0;k<3;k++) {
      const a=3*indices[t+k], b=3*indices[t+(k+1)%3];
      const similarity=normals[a]*normals[b]+normals[a+1]*normals[b+1]+normals[a+2]*normals[b+2];
      const weight=.9*Math.max(0,similarity-.72);
      for (let j=0;j<3;j++) {
        smoothed[a+j]+=weight*normals[b+j];
        smoothed[b+j]+=weight*normals[a+j];
      }
    }
    for (let i=0;i<normals.length;i+=3) {
      const len=Math.hypot(smoothed[i],smoothed[i+1],smoothed[i+2])||1;
      for (let j=0;j<3;j++) normals[i+j]=smoothed[i+j]/len;
    }
  }
  return normals;
}

// The fitted model: its surface in the fit's own frame, the material table and the lookups a
// seed needs. Nothing here depends on the seed.
export async function buildModel(fit, data) {
  const blobs=await streams(fit,data);
  const [nx,ny,nz] = fit.size, sx = ny*nz, sy = nz;
  const shape=blobs[0], materialData=blobs[1];
  const field = fit.shapeMirror!==undefined ? mirroredField(shape,fit.size,fit.shapeMirror,fit.repeatShape,fit.distanceStep)
    : fit.shapeBand ? crossingField(shape,nx,ny,nz) : new Int8Array(shape.buffer,shape.byteOffset,shape.length);
  if (fit.predicted) {
    for (let i=0; i<field.length; i+=nz) {
      for (let j=i+1; j<i+nz; j++) field[j] += field[j-1];
    }
  }
  const cellIds = new Uint32Array(field.length);
  const positions=[], indices=[], keys=[];
  const step = fit.materialStep, my = Math.floor((ny-2)/step)+1, mz = Math.floor((nz-2)/step)+1;
  const offsets = [0,1,sy,sy+1,sx,sx+1,sx+sy,sx+sy+1];
  const d = [sx,sy,1], bits = [4,2,1], values = new Int8Array(8);
  for (let x=0; x<nx-1; x++) {
    for (let y=0; y<ny-1; y++) {
      for (let z=0; z<nz-1; z++) {
        const index = x*sx+y*sy+z;
        const inside = field[index]<0;
        let active = false;
        for (let i=1; i<8; i++) {
          if ((field[index+offsets[i]]<0)!==inside) { active=true; break; }
        }
        if (!active) continue;

        for (let i=0; i<8; i++) values[i] = field[index+offsets[i]];
        let count=0, ox=0, oy=0, oz=0;
        for (const bit of bits) {
          for (let i=0; i<8; i++) {
            if (i&bit) continue;
            const a=values[i], b=values[i|bit];
            if ((a<0)===(b<0)) continue;
            const t=a/(a-b);
            ox+=(i>>2)+(bit===4?t:0);
            oy+=(i>>1&1)+(bit===2?t:0);
            oz+=(i&1)+(bit===1?t:0);
            count++;
          }
        }
        const id = positions.length/3;
        cellIds[index] = id+1;
        positions.push((x+ox/count)/fit.resolution+fit.origin[0],
                       (y+oy/count)/fit.resolution+fit.origin[1],
                       (z+oz/count)/fit.resolution+fit.origin[2]);
        keys.push((Math.floor(x/step)*my+Math.floor(y/step))*mz+Math.floor(z/step));
        for (let axis=0; axis<3; axis++) {
          if ((field[index+d[axis]]<0)===inside) continue;
          const du=d[(axis+1)%3], dv=d[(axis+2)%3];
          const a=cellIds[index-du]-1, b=cellIds[index-du-dv]-1, c=cellIds[index-dv]-1;
          if (!(a>=0&&b>=0&&c>=0)) continue;
          if (inside) indices.push(id,a,b,id,b,c);
          else indices.push(id,b,a,id,c,b);
        }
      }
    }
  }
  const occupied = [...new Set(keys)].sort((a,b)=>a-b);
  const regionIds = new Map(occupied.map((key,i)=>[key,i]));
  const stride=occupied.length, paletteBytes=fit.paletteSize*8;
  const dims=fit.size.map(n=>Math.floor((n-2)/step)+1);
  const materials=fit.materialMirror===undefined ? materialData
    : expandMaterial(materialData,occupied,dims,fit.materialMirror,paletteBytes);
  if (materials.length !== paletteBytes+stride*(paletteBytes?1:8)) throw Error('Invalid material field');
  if (fit.materialPrediction) {
    for (let c=0; c<8; c++) {
      for (let i=c*stride+1; i<(c+1)*stride; i++) materials[i]+=materials[i-1];
    }
  }
  // One row of eight channels per palette entry, or per region when the fit has no palette.
  const rows=paletteBytes ? fit.paletteSize : stride;
  const table=new Uint8Array(8*rows);
  if (paletteBytes) table.set(materials.subarray(0,paletteBytes));
  else for (let i=0;i<stride;i++) for (let c=0;c<8;c++) table[8*i+c]=materials[c*stride+i];
  const rowOf=new Uint32Array(keys.length);
  for (let i=0;i<keys.length;i++) {
    const id=regionIds.get(keys[i]);
    rowOf[i]=paletteBytes ? materials[paletteBytes+id] : id;
  }
  const detail=fit.detail && detailField(fit.detail,blobs[fit.detail.blob]);
  const vary=fit.vary && variation(fit.vary,blobs[fit.vary.blob]);
  return {fit, positions, indices:new Uint32Array(indices), table, rowOf, detail, vary,
          smooth:fit.shapeMirror!==undefined};
}

function turn(frame, data) {
  for (let i=0;i<data.length;i+=3) {
    const x=data[i], y=data[i+1], z=data[i+2];
    for (let j=0;j<3;j++) data[i+j]=frame[3*j]*x+frame[3*j+1]*y+frame[3*j+2]*z;
  }
}

function colourise(table, rowOf) {
  const channels=new Uint8Array(8*rowOf.length);
  for (let i=0;i<rowOf.length;i++) channels.set(table.subarray(8*rowOf[i],8*rowOf[i]+8),8*i);
  return channels;
}

// The drawable surface for a seed. Seed 0 is the fit itself: nothing is moved or recoloured.
export function surfaceFor(model, seed=0) {
  const {fit, indices, detail}=model;
  const frame=fit.frame;
  if (!model.rest) {
    const normals=vertexNormals(model.positions,indices,model.smooth);
    const turned=Float64Array.from(model.positions);
    if (frame) { turn(frame,turned); turn(frame,normals); }
    model.rest={positions:new Float32Array(turned), normals, indices, channels:colourise(model.table,model.rowOf), detail};
  }
  seed=model.vary ? seed>>>0 : 0;
  if (!seed) return model.rest;
  const {moved, table}=model.vary.apply(seed,model.positions,model.table);
  const normals=vertexNormals(moved,indices,model.smooth);
  if (frame) { turn(frame,moved); turn(frame,normals); }
  return {positions:moved, normals, indices, channels:colourise(table,model.rowOf), detail,
          rest:model.rest.positions, restNormals:model.rest.normals};
}

// ---------------------------------------------------------------- seeded variation
// A seed gives every part a scale along its own axes and a small offset. Parts hang on a tree,
// so a child follows the point where it meets its parent, and a mirrored pair shares its numbers.
// The surface is moved by a smooth field built from those part moves, so it cannot tear.

function chance(seed, id, channel) {
  // A hash of (seed, part, channel) to a number from -1 to 1: every part keeps its own stream.
  let h=Math.imul(seed^0x9E3779B9,0x85EBCA6B)^Math.imul(id+1,0xC2B2AE35)^Math.imul(channel+1,0x27D4EB2F);
  h=Math.imul(h^h>>>15,0x2C1B3C6D);
  h=Math.imul(h^h>>>12,0x297A2D39);
  h^=h>>>15;
  return (h>>>0)/2147483648-1;
}

const clamp1=v=>Math.max(-1,Math.min(1,v));

function toLab(r,g,b) {
  const lin=v=>(v/=255)<=.04045 ? v/12.92 : ((v+.055)/1.055)**2.4;
  const f=v=>v>216/24389 ? Math.cbrt(v) : v*841/108+4/29;
  r=lin(r); g=lin(g); b=lin(b);
  const x=f((.4124564*r+.3575761*g+.1804375*b)/.95047), y=f(.2126729*r+.7151522*g+.072175*b),
        z=f((.0193339*r+.119192*g+.9503041*b)/1.08883);
  return [116*y-16,500*(x-y),200*(y-z)];
}

function fromLab(L,a,b) {
  const f=v=>v>6/29 ? v*v*v : (v-4/29)*108/841;
  const y=(L+16)/116, X=.95047*f(y+a/500), Y=f(y), Z=1.08883*f(y-b/200);
  const out=v=>Math.round(255*Math.max(0,Math.min(1,v<=.0031308 ? 12.92*v : 1.055*v**(1/2.4)-.055)));
  return [out(3.2404542*X-1.5371385*Y-.4985314*Z), out(-.969266*X+1.8760108*Y+.041556*Z),
          out(.0556434*X-.2040259*Y+1.0572252*Z)];
}

function variation(spec, bytes) {
  // Layout of the stream: the part table (16-bit numbers), the colour roles, then the label grid.
  const count=spec.parts, words=new Int16Array(bytes.slice(0,2*13*count).buffer);
  const parts=[];
  for (let i=0;i<count;i++) {
    const w=words.subarray(13*i,13*i+13), unit=k=>w[k]/32767;
    const x=[unit(5),unit(6),unit(7)], y=[unit(8),unit(9),unit(10)];
    parts.push({parent:w[0], twin:w[1], attach:[w[2]/16384,w[3]/16384,w[4]/16384], x, y,
                z:[x[1]*y[2]-x[2]*y[1],x[2]*y[0]-x[0]*y[2],x[0]*y[1]-x[1]*y[0]],
                length:(w[11]&255)/255, girth:(w[11]>>8&255)/255, slide:w[12]/32767});
  }
  let at=2*13*count;
  const roles=[];
  for (let i=0;i<spec.roles;i++,at+=3) roles.push([bytes[at],(bytes[at+1]<<24>>24),(bytes[at+2]<<24>>24)]);
  const labels=bytes.subarray(at);
  const [gx,gy,gz]=spec.size, axis=spec.mirror, flip=spec.flip, sy=gz, sx=gy*gz, total=gx*gy*gz;
  const strides=[sx,sy,1];
  const stored=spec.size.slice();
  if (axis!==undefined) stored[axis]=Math.ceil(stored[axis]/2);
  if (labels.length!==stored[0]*stored[1]*stored[2]) throw Error('Invalid part field');
  const labelAt=(x,y,z)=>{
    const p=[x,y,z];
    let flip=false;
    if (axis!==undefined && p[axis]>=stored[axis]) { p[axis]=spec.size[axis]-1-p[axis]; flip=true; }
    const label=labels[(p[0]*stored[1]+p[1])*stored[2]+p[2]];
    return flip ? parts[label].twin : label;
  };
  const range=Math.log(spec.range||1.25), limit=spec.colour||0;

  function apply(seed, source, table) {
    // Two shared leanings (longer or shorter, thicker or thinner) keep a variant coherent.
    const long=chance(seed,999,0), thick=chance(seed,999,1);
    const moves=parts.map((part,i)=>{
      const id=Math.min(i,part.twin), mirrored=i!==id;
      const s=[range*part.length*clamp1(.45*long+.8*chance(seed,id,0))];
      const girth=.45*thick+.8*chance(seed,id,1), skew=.25*chance(seed,id,2);
      s.push(range*part.girth*clamp1(girth+skew), range*part.girth*clamp1(girth-skew));
      const slide=[0,1,2].map(k=>part.slide*chance(seed,id,3+k));
      if (flip!==undefined) slide[flip]=part.twin===i ? 0 : mirrored ? -slide[flip] : slide[flip];
      // S = sum over the part's axes of scale * axis * axis'
      const S=new Float64Array(9), axes=[part.x,part.y,part.z];
      for (let k=0;k<3;k++) {
        const e=Math.exp(s[k]);
        for (let r=0;r<3;r++) for (let c=0;c<3;c++) S[3*r+c]+=e*axes[k][r]*axes[k][c];
      }
      return {part, S, slide, at:null};
    });
    const place=(move,p)=>{
      const a=move.part.attach, d=[p[0]-a[0],p[1]-a[1],p[2]-a[2]], S=move.S;
      return [0,1,2].map(r=>move.at[r]+S[3*r]*d[0]+S[3*r+1]*d[1]+S[3*r+2]*d[2]);
    };
    const settle=move=>{
      if (move.at) return;
      const parent=moves[move.part.parent];
      move.at=move.part.attach.slice();   // guards against a looped table
      if (parent) {
        settle(parent);
        const base=place(parent,move.part.attach);
        move.at=base.map((v,k)=>v+move.slide[k]);
      }
    };
    moves.forEach(settle);

    // How far each grid point moves, then smoothed so neighbouring parts blend into each other.
    let field=new Float32Array(3*total), next=new Float32Array(3*total);
    const res=spec.resolution, origin=spec.origin;
    for (let x=0,i=0;x<gx;x++) for (let y=0;y<gy;y++) for (let z=0;z<gz;z++,i+=3) {
      const p=[origin[0]+x/res,origin[1]+y/res,origin[2]+z/res];
      const q=place(moves[labelAt(x,y,z)],p);
      field[i]=q[0]-p[0]; field[i+1]=q[1]-p[1]; field[i+2]=q[2]-p[2];
    }
    for (let pass=0;pass<(spec.blur||2);pass++) for (let a=0;a<3;a++) {
      const step=3*strides[a], n=spec.size[a];
      for (let x=0,i=0;x<gx;x++) for (let y=0;y<gy;y++) for (let z=0;z<gz;z++,i+=3) {
        const k=[x,y,z][a], lo=k>0 ? i-step : i, hi=k<n-1 ? i+step : i;
        for (let c=0;c<3;c++) next[i+c]=.25*field[lo+c]+.5*field[i+c]+.25*field[hi+c];
      }
      [field,next]=[next,field];
    }
    const moved=new Float32Array(source.length);
    for (let i=0;i<source.length;i+=3) {
      const g=[0,1,2].map(k=>Math.max(0,Math.min(spec.size[k]-1.001,(source[i+k]-origin[k])*res)));
      const x=Math.floor(g[0]), y=Math.floor(g[1]), z=Math.floor(g[2]);
      const fx=g[0]-x, fy=g[1]-y, fz=g[2]-z, base=3*((x*gy+y)*gz+z);
      for (let c=0;c<3;c++) {
        let value=0;
        for (let corner=0;corner<8;corner++) {
          const cx=corner>>2, cy=corner>>1&1, cz=corner&1;
          value+=(cx?fx:1-fx)*(cy?fy:1-fy)*(cz?fz:1-fz)*field[base+3*(cx*sx+cy*sy+cz)+c];
        }
        moved[i+c]=source[i+c]+value;
      }
    }

    // Colour roles: each role turns its hue and lightness a little; a colour follows the roles
    // it is close to, so neighbouring shades never split. The change stays within the limit.
    let shifted=table;
    if (limit && roles.length) {
      shifted=table.slice();
      const turns=roles.map((_,k)=>[chance(seed,500+k,0),chance(seed,500+k,1),chance(seed,500+k,2)]);
      const blend=lab=>{
        let sum=0; const mix=[0,0,0];
        roles.forEach((role,k)=>{
          const d2=(lab[0]-role[0])**2+(lab[1]-role[1])**2+(lab[2]-role[2])**2;
          const w=Math.exp(-d2/288)+1e-9;
          sum+=w;
          for (let c=0;c<3;c++) mix[c]+=w*turns[k][c];
        });
        return mix.map(v=>v/sum);
      };
      const change=(at,light)=>{
        const lab=toLab(table[at],table[at+1],table[at+2]);
        const [dl,dh,dc]=blend(lab);
        const angle=.5*dh, cos=Math.cos(angle), sin=Math.sin(angle), gain=1+.2*dc;
        const room=Math.min(1,lab[0]/25,(100-lab[0])/25);
        let delta=[light*limit*.8*dl*room,
                   gain*(lab[1]*cos-lab[2]*sin)-lab[1], gain*(lab[1]*sin+lab[2]*cos)-lab[2]];
        const size=Math.hypot(...delta);
        if (size>limit) delta=delta.map(v=>v*limit/size);
        shifted.set(fromLab(lab[0]+delta[0],lab[1]+delta[1],lab[2]+delta[2]),at);
      };
      for (let row=0;row<table.length;row+=8) {
        change(row,1);
        if (table[row+3]|table[row+4]|table[row+5]) change(row+3,0);
      }
    }
    return {moved, table:shifted};
  }
  return {apply, parts, roles};
}

// ---------------------------------------------------------------- drawing
function cameraMatrix(yaw,pitch,distance,aspect) {
  const cy=Math.cos(yaw), sy=Math.sin(yaw), cp=Math.cos(pitch), sp=Math.sin(pitch);
  const x=[cy,0,-sy], y=[-sy*sp,cp,-cy*sp], z=[sy*cp,sp,cy*cp];
  const f=1/Math.tan(Math.PI/10), a=-1.005, b=-.1;
  return [
    x[0]*f/aspect,y[0]*f,z[0]*a,-z[0],
    x[1]*f/aspect,y[1]*f,z[1]*a,-z[1],
    x[2]*f/aspect,y[2]*f,z[2]*a,-z[2],
    0,0,b-a*distance,distance
  ];
}

export const background=[27/255,34/255,45/255];

// The shaders are written as plain template strings marked /*glsl*/ so the build can pack them.
const VERTEX=/*glsl*/`#version 300 es
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec4 colorA;
layout(location=3) in vec4 colorB;
layout(location=4) in vec2 uv;
layout(location=5) in vec3 rest;
layout(location=6) in vec3 restNormal;
uniform mat4 camera;
out vec3 world,n,world0,n0;
out vec4 m0,m1;
out vec2 texcoord;
void main() {
  world=position; n=normal; world0=rest; n0=restNormal; m0=colorA; m1=colorB; texcoord=uv;
  gl_Position=camera*vec4(position,1);
}`;

const FRAGMENT=/*glsl*/`#version 300 es
precision highp float;
in vec3 world,n,world0,n0;
in vec4 m0,m1;
in vec2 texcoord;
uniform bool original;
uniform bool unlit;
uniform vec4 baseFactor;
uniform vec3 emissionFactor;
uniform vec2 mrFactor;
uniform sampler2D baseMap,emissionMap,mrMap;
uniform sampler2D detailA,detailB,detailN;
uniform vec4 detailBox;
uniform vec3 eye;
out vec4 pixel;
vec3 linearRGB(vec3 x) {
  return mix(x/12.92,pow((x+0.055)/1.055,vec3(2.4)),step(vec3(0.04045),x));
}
vec3 srgb(vec3 x) {
  return mix(12.92*x,1.055*pow(x,vec3(1./2.4))-0.055,step(vec3(0.0031308),x));
}
void main() {
  vec3 base=linearRGB(m0.rgb);
  vec3 emission=linearRGB(vec3(m0.a,m1.rg));
  vec2 mr=m1.ba;
`+(REFERENCE ? /*glsl*/`
  if (original) {
    vec4 texel=texture(baseMap,texcoord)*baseFactor;
    if (texel.a<.5 && baseFactor.a>=0.) discard;
    base=texel.rgb*m0.rgb;
    emission=texture(emissionMap,texcoord).rgb*emissionFactor;
    mr=texture(mrMap,texcoord).gb*mrFactor;
  }
` : '')+/*glsl*/`
  vec3 normal=normalize(n), flat0=normalize(n0);
  if (!gl_FrontFacing) { normal=-normal; flat0=-flat0; }
  // The front detail is read where the surface was before any seed moved it, so it
  // travels with the surface instead of smearing across it.
  if (detailBox.z>0. && flat0.z>.10) {
    vec2 uv=(world0.xy-detailBox.xy)*detailBox.zw;
    if (all(greaterThan(uv,vec2(0.))) && all(lessThan(uv,vec2(1.)))) {
      float depth=texelFetch(detailN,ivec2(uv*vec2(textureSize(detailN,0))),0).b*255.;
      if (depth>.5) {
        float dz=abs(world0.z-((depth-1.)/250.-.5));
        float weight=(1.-smoothstep(.006,.021,dz))*smoothstep(.10,.42,flat0.z);
        vec4 a=(texture(detailA,uv)*255.-128.)/127., b=(texture(detailB,uv)*255.-128.)/127.;
        vec2 xy=normal.xy+2.*weight*(texture(detailN,uv).rg*255.-128.)/127.;
        base=linearRGB(clamp(m0.rgb+weight*a.rgb,0.,1.));
        emission=linearRGB(clamp(vec3(m0.a,m1.rg)+weight*vec3(a.a,b.rg),0.,1.));
        mr=clamp(mr+weight*b.ba,0.,1.);
        normal=normalize(vec3(xy,sqrt(max(0.,1.-dot(xy,xy)))));
      }
    }
  }
  vec3 light=normalize(vec3(.44,.8,.42)), view=normalize(eye-world);
  float diffuse=max(0.,dot(normal,light));
  float spec=pow(max(0.,dot(normal,normalize(light+view))),8.+(1.-mr.x)*40.);
  vec3 tint=mix(vec3(.04),base,mr.y);
  vec3 color=base*(.53+.47*diffuse)*(1.-.19*mr.y)+tint*spec*.42+emission;
  if (unlit) color=base+emission;
  pixel=vec4(srgb(clamp(color,0.,1.)),1);
}`;

export function createView(canvas, parts, antialias=true) {
  const gl=canvas.getContext('webgl2',{alpha:true,antialias,preserveDrawingBuffer:true});
  if (!gl) throw Error('WebGL 2 is required');
  const program=gl.createProgram();
  for (const [type,code] of [[gl.VERTEX_SHADER,VERTEX],[gl.FRAGMENT_SHADER,FRAGMENT]]) {
    const shader=gl.createShader(type);
    gl.shaderSource(shader,code);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program,shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program,gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  const loc=Object.fromEntries(['camera','eye','original','unlit','baseFactor','emissionFactor','mrFactor',
                                'baseMap','emissionMap','mrMap','detailA','detailB','detailN','detailBox']
                                .map(name=>[name,gl.getUniformLocation(program,name)]));
  for (const [i,name] of ['baseMap','emissionMap','mrMap','detailA','detailB','detailN'].entries()) gl.uniform1i(loc[name],i);

  function texture(spec,srgb) {
    const tex=gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D,tex);
    const format=srgb?gl.SRGB8_ALPHA8:gl.RGBA8;
    if (spec?.image) {
      gl.texImage2D(gl.TEXTURE_2D,0,format,gl.RGBA,gl.UNSIGNED_BYTE,spec.image);
    } else if (spec?.data) {
      gl.texImage2D(gl.TEXTURE_2D,0,format,spec.width,spec.height,0,gl.RGBA,gl.UNSIGNED_BYTE,spec.data);
    } else {
      gl.texImage2D(gl.TEXTURE_2D,0,format,1,1,0,gl.RGBA,gl.UNSIGNED_BYTE,new Uint8Array([255,255,255,255]));
    }
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,spec?.wrapS||gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,spec?.wrapT||gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,spec?.magFilter||gl.LINEAR);
    return tex;
  }

  const white=texture(null,false);
  const textures=new Map();   // a model's detail maps are uploaded once and kept across seeds
  function load(part) {
    const vao=gl.createVertexArray();
    const buffers=[];
    gl.bindVertexArray(vao);
    function upload(target,data) {
      const buffer=gl.createBuffer();
      buffers.push(buffer);
      gl.bindBuffer(target,buffer);
      gl.bufferData(target,data,gl.STATIC_DRAW);
    }
    function attribute(id,n,type,normalized=false,stride=0,offset=0) {
      gl.enableVertexAttribArray(id);
      gl.vertexAttribPointer(id,n,type,normalized,stride,offset);
    }
    upload(gl.ARRAY_BUFFER,part.positions);
    attribute(0,3,gl.FLOAT);
    if (!part.rest) attribute(5,3,gl.FLOAT);
    upload(gl.ARRAY_BUFFER,part.normals);
    attribute(1,3,gl.FLOAT);
    if (!part.rest) attribute(6,3,gl.FLOAT);
    if (part.rest) {
      upload(gl.ARRAY_BUFFER,part.rest);
      attribute(5,3,gl.FLOAT);
      upload(gl.ARRAY_BUFFER,part.restNormals);
      attribute(6,3,gl.FLOAT);
    }
    if (part.channels) {
      upload(gl.ARRAY_BUFFER,part.channels);
      attribute(2,4,gl.UNSIGNED_BYTE,true,8,0);
      attribute(3,4,gl.UNSIGNED_BYTE,true,8,4);
    } else if (part.colours) {
      upload(gl.ARRAY_BUFFER,part.colours);
      attribute(2,3,gl.FLOAT);
    }
    if (part.uv) {
      upload(gl.ARRAY_BUFFER,part.uv);
      attribute(4,2,gl.FLOAT);
    }
    upload(gl.ELEMENT_ARRAY_BUFFER,part.indices);
    const maps=REFERENCE && part.reference ? [texture(part.baseMap,true),texture(part.emissionMap,true),texture(part.mrMap,false)] : [white,white,white];
    if (part.detail && !textures.has(part.detail)) textures.set(part.detail,part.detail.maps.map(map=>texture(map,false)));
    maps.push(...(part.detail ? textures.get(part.detail) : [white,white,white]));
    return {vao,buffers,count:part.indices.length,maps,part};
  }
  let drawables=parts.map(load);

  // Swap in another surface (a new seed) without rebuilding the view.
  function show(next) {
    for (const {vao,buffers} of drawables) {
      buffers.forEach(buffer=>gl.deleteBuffer(buffer));
      gl.deleteVertexArray(vao);
    }
    drawables=next.map(load);
  }

  // `at` is the point the camera looks at (the model's middle unless the viewer has flown off).
  function draw(yaw,pitch,distance=1.98,clear=background,unlit=false,alpha=1,at=[0,0,0]) {
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.clearColor(...clear,alpha);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    const camera=cameraMatrix(yaw,pitch,distance,canvas.width/canvas.height);
    for (let r=0;r<4;r++) camera[12+r]-=camera[r]*at[0]+camera[4+r]*at[1]+camera[8+r]*at[2];
    gl.uniformMatrix4fv(loc.camera,false,camera);
    gl.uniform3f(loc.eye,at[0]+Math.sin(yaw)*Math.cos(pitch)*distance,at[1]+Math.sin(pitch)*distance,
                 at[2]+Math.cos(yaw)*Math.cos(pitch)*distance);
    gl.uniform1i(loc.unlit,unlit);
    for (const {vao,count,maps,part} of drawables) {
      gl.bindVertexArray(vao);
      gl.vertexAttrib4f(2,1,1,1,1);
      gl.uniform1i(loc.original,!!part.reference);
      gl.uniform4fv(loc.baseFactor,part.baseFactor||[1,1,1,1]);
      gl.uniform3fv(loc.emissionFactor,part.emissionFactor||[0,0,0]);
      gl.uniform2fv(loc.mrFactor,part.mrFactor||[1,1]);
      gl.uniform4fv(loc.detailBox,part.detail?.box||[0,0,0,0]);
      if (part.doubleSided) gl.disable(gl.CULL_FACE);
      else gl.enable(gl.CULL_FACE);
      for (let i=0;i<maps.length;i++) {
        gl.activeTexture(gl.TEXTURE0+i);
        gl.bindTexture(gl.TEXTURE_2D,maps[i]);
      }
      gl.drawElements(gl.TRIANGLES,count,gl.UNSIGNED_INT,0);
    }
  }
  return {draw,show,gl};
}

// A free view of one model on a canvas, and a seed to set. Drag or the arrow keys look around, the
// wheel zooms, and W A S D with Q and E fly (forward, left, back, right, down, up); Home flies back.
export async function display(canvas, fit, data, seed=0) {
  const model=await buildModel(fit,data);
  const viewer=createView(canvas,[surfaceFor(model,seed)]);
  let yaw=.3,pitch=.12,distance=1.98,drag=null,queued=false,last=0;
  const at=[0,0,0], held=new Set();
  const FLY={w:[0,0,-1],s:[0,0,1],a:[-1,0,0],d:[1,0,0],q:[0,-1,0],e:[0,1,0]};
  const draw=now=>{
    queued=false;
    if (held.size) {
      // Fly along the view: right and forward lie flat, up is up.
      const step=Math.min(.05,(now-last)/1000||.016)*.7, move=[0,0,0];
      for (const key of held) for (let k=0;k<3;k++) move[k]+=FLY[key][k];
      const cy=Math.cos(yaw), sy=Math.sin(yaw);
      at[0]=Math.max(-2,Math.min(2,at[0]+step*(move[0]*cy+move[2]*sy)));
      at[1]=Math.max(-2,Math.min(2,at[1]+step*move[1]));
      at[2]=Math.max(-2,Math.min(2,at[2]+step*(move[2]*cy-move[0]*sy)));
      schedule();
    }
    last=now;
    const dpr=Math.min(devicePixelRatio,1.5);
    canvas.width=Math.max(1,Math.round(canvas.clientWidth*dpr));
    canvas.height=Math.max(1,Math.round(canvas.clientHeight*dpr));
    viewer.draw(yaw,pitch,distance,undefined,false,1,at);
  };
  const schedule=()=>{ if (!queued) { queued=true; requestAnimationFrame(draw); } };
  const rotate=(dx,dy)=>{
    yaw+=dx;
    pitch=Math.max(-1.5,Math.min(1.5,pitch+dy));
    schedule();
  };
  canvas.onpointerdown=e=>{ drag=[e.clientX,e.clientY]; canvas.setPointerCapture(e.pointerId); };
  canvas.onpointermove=e=>{
    if (!drag) return;
    rotate((drag[0]-e.clientX)*.009,(e.clientY-drag[1])*.009);
    drag=[e.clientX,e.clientY];
  };
  canvas.onlostpointercapture=()=>{ drag=null; };
  canvas.onwheel=e=>{
    e.preventDefault();
    distance=Math.max(.85,Math.min(5,distance*Math.exp(e.deltaY*.001)));
    schedule();
  };
  canvas.onkeydown=e=>{
    const key=e.key.toLowerCase();
    if (FLY[key] && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      if (!held.size) last=performance.now();
      held.add(key);
      schedule();
      return;
    }
    if (e.key==='Home') { at.fill(0); schedule(); return; }
    if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    rotate((Number(e.key==='ArrowRight')-Number(e.key==='ArrowLeft'))*.12,
           (Number(e.key==='ArrowUp')-Number(e.key==='ArrowDown'))*.12);
  };
  canvas.onkeyup=e=>{ held.delete(e.key.toLowerCase()); };
  canvas.onblur=()=>held.clear();
  const observer=new ResizeObserver(schedule);
  observer.observe(canvas);
  draw(0);
  viewer.model=model;
  viewer.seed=seed;
  viewer.setSeed=value=>{
    viewer.seed=model.vary ? value>>>0 : 0;
    viewer.show([surfaceFor(model,viewer.seed)]);
    schedule();
  };
  viewer.redraw=schedule;
  viewer.close=()=>observer.disconnect();
  return viewer;
}
