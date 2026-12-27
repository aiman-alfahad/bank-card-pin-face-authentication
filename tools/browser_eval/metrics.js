const fs=require("fs");const cache=JSON.parse(fs.readFileSync(process.env.OUT||"data/browser_lfw_desc.json"));
const L=process.env.LFW_HOME||"data/lfw_home";
const lines=fs.readFileSync(L+"/pairs.txt","utf8").trim().split("\n").slice(1).map(l=>l.trim().split(/\s+/));
const f=(n,i)=>`${n}/${n}_${String(i).padStart(4,"0")}.jpg`;
const pairs=lines.map((p,k)=>p.length===3?{a:f(p[0],+p[1]),b:f(p[0],+p[2]),same:1,fold:Math.floor(k/600)}:{a:f(p[0],+p[1]),b:f(p[2],+p[3]),same:0,fold:Math.floor(k/600)});
const d=(x,y)=>Math.sqrt(x.reduce((s,v,i)=>s+(v-y[i])**2,0));
const out={};
for(const [name,ka,kb] of [["tiny_tiny","tiny","tiny"],["ssd_ssd","ssd","ssd"],["ssd_enrol_tiny_live","ssd","tiny"]]){
 const G=[],I=[];let miss=0,used=0;
 for(const p of pairs){if(p.fold>=5)continue;const A=cache[p.a],B=cache[p.b];if(!A||!B)continue;used++; if(!A[ka]||!B[kb]){miss++;continue;} (p.same?G:I).push(d(A[ka],B[kb]));}
 const rate=(arr,fn)=>arr.filter(fn).length/arr.length;
 let eer=null;for(let t=0.3;t<=0.8;t+=0.001){const far=rate(I,x=>x<=t),frr=rate(G,x=>x>t);if(far>=frr){eer={t:+t.toFixed(3),eer:+((far+frr)/2*100).toFixed(2)};break;}}
 const at={};for(const t of [0.45,0.5,0.55,0.6,0.65]){at[t]={FAR:+(rate(I,x=>x<=t)*100).toFixed(2),FRR:+(rate(G,x=>x>t)*100).toFixed(2),acc:+(((G.filter(x=>x<=t).length+I.filter(x=>x>t).length)/(G.length+I.length))*100).toFixed(2)};}
 const med=a=>a.slice().sort((x,y)=>x-y)[a.length>>1];
 // tolerance giving FAR <= 0.1% and <=1%
 const tAt=(target)=>{let best=null;for(let t=0.3;t<=0.8;t+=0.001){if(rate(I,x=>x<=t)<=target)best=t;}return best&&{t:+best.toFixed(3),FRR:+(rate(G,x=>x>best)*100).toFixed(2)};};
 out[name]={pairs_used:used,pairs_missing_face:miss,genuine:G.length,impostor:I.length,genuine_median:+med(G).toFixed(3),impostor_median:+med(I).toFixed(3),EER:eer,at,far_0_1pct:tAt(0.001),far_1pct:tAt(0.01)};
}
console.log(JSON.stringify(out,null,1));fs.writeFileSync("results/browser_lfw_metrics_raw.json",JSON.stringify(out,null,1));
// curve for the page (tiny_tiny = live ATM pipeline on both sides)
{const G=[],I=[];for(const p of pairs){if(p.fold>=5)continue;const A=cache[p.a],B=cache[p.b];if(!A||!B||!A.tiny||!B.tiny)continue;(p.same?G:I).push(d(A.tiny,B.tiny));}
 const tol=[];const far=[],frr=[];for(let k=0;k<=30;k++){const t=+(0.40+k*0.01).toFixed(2);tol.push(t);far.push(+(I.filter(x=>x<=t).length/I.length).toFixed(5));frr.push(+(G.filter(x=>x>t).length/G.length).toFixed(5));}
 fs.writeFileSync("results/browser_lfw_curve.json",JSON.stringify({tolerances:tol,far,frr,genuine:G.length,impostor:I.length}));}
