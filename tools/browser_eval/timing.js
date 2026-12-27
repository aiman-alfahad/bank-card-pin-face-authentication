const {load,tensor,D}=require("./fa");   // node tools/browser_eval/timing.js
(async()=>{for(const b of ["cpu","wasm"]){const {fa,ok,backend}=await load(b);console.log("backend",b,"->",backend,ok);
 const t=tensor(fa,D("img/obama_2012.jpg")); const vid=fa.tf.image.resizeBilinear(t,[480,640]).toInt();
 const T={};const tm=async(k,f)=>{const s=performance.now();const r=await f();T[k]=(T[k]||[]);T[k].push(performance.now()-s);return r;};
 for(let i=0;i<4;i++){
  for(const s of [320,224]) await tm("tiny"+s,()=>fa.detectSingleFace(vid,new fa.TinyFaceDetectorOptions({inputSize:s,scoreThreshold:0.45})));
  const det=await fa.detectSingleFace(vid,new fa.TinyFaceDetectorOptions({inputSize:320,scoreThreshold:0.45}));
  await tm("tiny320+lm",()=>fa.detectSingleFace(vid,new fa.TinyFaceDetectorOptions({inputSize:320})).withFaceLandmarks());
  await tm("tiny320+lm+desc",()=>fa.detectSingleFace(vid,new fa.TinyFaceDetectorOptions({inputSize:320})).withFaceLandmarks().withFaceDescriptor());
  await tm("tiny224+lm+desc",()=>fa.detectSingleFace(vid,new fa.TinyFaceDetectorOptions({inputSize:224})).withFaceLandmarks().withFaceDescriptor());
 }
 for(const k in T){const a=T[k].slice(1);console.log(" ",k,(a.reduce((x,y)=>x+y)/a.length).toFixed(0),"ms");}
}})().catch(e=>{console.error(e);process.exit(1)});
