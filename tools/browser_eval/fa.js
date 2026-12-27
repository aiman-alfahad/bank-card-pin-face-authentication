// load vendored face-api into a vm context; backend = process.env.BACKEND (cpu|wasm)
const fs=require("fs"),path=require("path"),vm=require("vm");
const REPO=path.join(__dirname,"..","..");
const D=p=>path.join(REPO,"docs",p);
async function load(backend){
  const myFetch=async(u,o)=>{u=String(u); if(u.endsWith(".wasm")){const b=fs.readFileSync(path.join(REPO,"docs","vendor",path.basename(u)));return new Response(b,{headers:{"content-type":"application/wasm"}});} return fetch(u,o);};
  const ctx={console,setTimeout,clearTimeout,setInterval,clearInterval,TextEncoder,TextDecoder,URL,performance,fetch:myFetch,Response,WebAssembly,Uint8Array,Float32Array,Int32Array,ArrayBuffer,DataView,Promise,Math,Date,JSON,Object,Array,Error,Symbol,Map,Set,WeakMap,Number,String,Boolean,RegExp,isFinite,parseFloat,parseInt,Function,navigator:{userAgent:"node"},document:{createElement:()=>({getContext:()=>null})},location:{href:"http://localhost/"}};
  ctx.self=ctx;ctx.window=ctx;ctx.globalThis=ctx;vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(D("vendor/face-api.js"),"utf8")+"\nglobalThis.faceapi=faceapi;",ctx);
  const fa=ctx.faceapi;
  if(backend==="wasm"){ fa.tf.setWasmPaths("http://localhost/vendor/"); }
  const ok=await fa.tf.setBackend(backend); await fa.tf.ready();
  class Dm{} fa.env.setEnv({Canvas:Dm,CanvasRenderingContext2D:Dm,Image:Dm,ImageData:Dm,Video:Dm,createCanvasElement:()=>({}),createImageElement:()=>({}),createVideoElement:()=>({}),fetch:myFetch,readFile:()=>{throw 0}});
  for(const [net,name] of [["ssdMobilenetv1","ssd_mobilenetv1_model"],["tinyFaceDetector","tiny_face_detector_model"],["faceLandmark68Net","face_landmark_68_model"],["faceRecognitionNet","face_recognition_model"]]){
    const man=JSON.parse(fs.readFileSync(D(`models/${name}-weights_manifest.json`)));const buf=fs.readFileSync(D("models/"+man[0].paths[0]));
    fa.nets[net].loadFromWeightMap(fa.tf.io.decodeWeights(buf.buffer.slice(buf.byteOffset,buf.byteOffset+buf.length),man.flatMap(g=>g.weights)));}
  return {fa,ok,backend:fa.tf.getBackend()};
}
const jpeg=require("jpeg-js");
function tensor(fa,file){const img=jpeg.decode(fs.readFileSync(file),{useTArray:true});const rgb=new Uint8Array(img.width*img.height*3);for(let i=0,j=0;i<img.data.length;i+=4){rgb[j++]=img.data[i];rgb[j++]=img.data[i+1];rgb[j++]=img.data[i+2];}return fa.tf.tensor3d(rgb,[img.height,img.width,3]);}
module.exports={load,tensor,D,REPO};
