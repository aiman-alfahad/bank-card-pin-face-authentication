const fs=require("fs"),path=require("path");const {load,tensor}=require("./fa");
const L=process.env.LFW_HOME||"data/lfw_home";   // folder with pairs.txt and lfw_funneled/
const lines=fs.readFileSync(L+"/pairs.txt","utf8").trim().split("\n").slice(1).map(l=>l.trim().split(/\s+/));
const f=(n,i)=>`${n}/${n}_${String(i).padStart(4,"0")}.jpg`;
const pairs=lines.map((p,k)=>p.length===3?{a:f(p[0],+p[1]),b:f(p[0],+p[2]),same:1,fold:Math.floor(k/600)}:{a:f(p[0],+p[1]),b:f(p[2],+p[3]),same:0,fold:Math.floor(k/600)});
const NF=+(process.env.FOLDS||5);const imgs=[...new Set(pairs.filter(p=>p.fold<NF).flatMap(p=>[p.a,p.b]))];
const OUT=(process.env.OUT||"data/browser_lfw_desc.json");let cache=fs.existsSync(OUT)?JSON.parse(fs.readFileSync(OUT)):{};
(async()=>{const {fa}=await load("wasm");console.log("images",imgs.length,"cached",Object.keys(cache).length);let n=0;
 const big=(r)=>r.length?r.sort((x,y)=>y.detection.box.area-x.detection.box.area)[0]:null;
 for(const im of imgs){ if(cache[im]){continue;} const t=tensor(fa,L+"/lfw_funneled/"+im); const e={};
  for(const [k,opt] of [["tiny",new fa.TinyFaceDetectorOptions({inputSize:320,scoreThreshold:0.45})],["ssd",new fa.SsdMobilenetv1Options({minConfidence:0.5})]]){
   const r=big(await fa.detectAllFaces(t,opt).withFaceLandmarks().withFaceDescriptors()); e[k]=r?Array.from(r.descriptor).map(x=>+x.toFixed(5)):null;}
  t.dispose(); cache[im]=e; if(++n%250===0){fs.writeFileSync(OUT,JSON.stringify(cache));console.log(n,new Date().toISOString());}}
 fs.writeFileSync(OUT,JSON.stringify(cache)); console.log("done");
})().catch(e=>{console.error(e);process.exit(1)});
