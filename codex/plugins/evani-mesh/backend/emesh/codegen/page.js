// The emitted program's own page: shows the model and, when the fit can vary, a seed control.
// FIT is written into the page just before this code. ?seed=7 (or #seed=7) opens that variant.
import { display } from './runtime.js'

const $=id=>document.getElementById(id);
const status=$('status');
const asked=new URLSearchParams(location.search.slice(1)||location.hash.slice(1)).get('seed');
const first=asked===null ? FIT.seed||0 : Number(asked)>>>0;

window.modelReady=display(document.querySelector('canvas'),FIT,$('d').textContent,first).then(view=>{
  if (view.model.vary) {
    const seed=$('seed');
    const set=value=>{
      view.setSeed(value);
      seed.value=view.seed;
    };
    seed.value=view.seed;
    seed.onchange=()=>set(Number(seed.value));
    $('roll').onclick=()=>set(1+Math.floor(Math.random()*999999));
    $('zero').onclick=()=>set(0);
    $('bar').hidden=false;
  }
  status.textContent='Drag or arrow keys to look · W A S D, Q, E to fly · Scroll to zoom';
  return view;
},error=>{
  status.textContent=error.message;
  throw error;
});
