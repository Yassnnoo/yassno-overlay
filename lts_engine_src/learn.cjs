'use strict'
const {avg,median}=require('./telemetry.cjs'),model=require('./model.cjs')
const clip=(x,l,h)=>Math.max(l,Math.min(x,h))
const loss=s=>median(s.wear)??1
function profile(line,a,r){
 let error=[]
 for(let i=0;i<line.length;i++){
 const v=a.profile[Math.round(line[i].d/10)]
 if(v>0)error.push(Math.abs(v-r.v[i]))
 }
 if(!error.length)throw Error('Нет пригодного профиля скорости')
 return {err:r.t-a.t,mae:avg(error)}
}
function evaluate(line,s,cal){
 model.configure(line,s.fuel,cal.scale,loss(s),cal,1)
 return model.trial(s.z)[0]
}
function fit(line,train){
 let cal={scale:1,drag:0,brake:1,power:1}
 const run=c=>train.map(s=>profile(line,s,evaluate(line,s,c)))
 const score=rows=>avg(rows.map(p=>p.mae+.9*Math.abs(p.err)))
 for(let i=0;i<3;i++)cal.scale=clip(cal.scale*median(run(cal).map((p,j)=>1+p.err/train[j].t))**1.55,.82,1.18)
 let best=score(run(cal))
 for(const [key,step] of [['drag',.035],['power',.05],['brake',.04],['scale',.009],['drag',.015],['scale',.004]]){
 const seed=cal
 for(let dir of [-1,1]){
 let c={...seed,[key]:seed[key]+dir*step}
 let err=score(run(c))
 if(err<best){best=err;cal=c}
 }
 }
 return cal
}
function conditions(a,b){
 return Math.abs(a.fuel-b.fuel)<=5&&(a.trackC==null||b.trackC==null||Math.abs(a.trackC-b.trackC)<=4)&&
 ['[GENERAL]FrontTireCompoundSetting','[GENERAL]RearTireCompoundSetting','[ENGINE]EngineMixtureSetting'].every(k=>a.settings[k]===b.settings[k])
}
// Pairs from different outings only. A single observed difference cannot establish an effect.
function learn(pool,a,controls,line,cal){
 const clean=pool.filter(x=>x!==a&&x.t<=pool[0].t*1.04)
 const rows=clean.map(s=>({...s,res:s.t-evaluate(line,s,cal).t})).sort((a,b)=>a.stamp-b.stamp)
 const weights=controls.map(()=>[]),used=controls.map(()=>new Set())
 let hit=0,total=0
 const predict=(i,step)=>weights[i].length<2?0:clip(median(weights[i])*weights[i].length/(weights[i].length+5),-.12,.12)*step
 const ignore=/FuelSetting|Pitstop|NumPit|SteerLockSetting/
 for(let j=1;j<rows.length;j++){
 const y=rows[j]
 for(let k=j-1;k>=0;k--){
 const x=rows[k]
 if(Math.abs(x.fuel-y.fuel)>3||Math.abs(loss(x)-loss(y))>4||!conditions(x,y))continue
 const diff=controls.map((c,i)=>(y.z[i]-x.z[i])/c[3])
 let ds=diff.flatMap((v,i)=>Math.abs(v)>.001?[i]:[])
 if(ds.length!==1)continue
 const i=ds[0],step=diff[i]
 if(Math.abs(step)>4||used[i].has(k)||used[i].has(j))continue
 const changed=Object.keys(x.settings).filter(key=>x.settings[key]!==y.settings[key]&&!ignore.test(key))
 if(!changed.length||changed.some(key=>!key.endsWith(']'+controls[i][1]+'Setting')))continue
 let observed=y.t-x.t,physics=observed-(y.res-x.res)
 if(weights[i].length>=2&&Math.abs(observed)>.03){total++;if((physics+predict(i,step))*observed>0)hit++}
 weights[i].push((y.res-x.res)/step);used[i].add(j);used[i].add(k)
 }
 }
 let effects=weights.map((w,i)=>({name:controls[i][0],pairs:w.length,value:predict(i,1)})).filter(w=>w.pairs)
 return {effects,weights,total,hit,predict}
}
module.exports={fit,profile,evaluate,conditions,learn,clip,loss}
