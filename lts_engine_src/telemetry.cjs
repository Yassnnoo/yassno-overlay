'use strict'
const avg=a=>a.length?a.reduce((s,x)=>s+x,0)/a.length:null
const median=a=>{a=a.filter(Number.isFinite).sort((a,b)=>a-b);return a.length?(a[(a.length-1)>>1]+a[a.length>>1])/2:null}
const wheels=['FL','FR','RL','RR']
function extract({starts,hz,o,v,i,end,t}){
 const sample=(n,j)=>o[n]?v(n,j):null
 const wear=j=>wheels.map(w=>sample('Tyre Wear '+w,j))
 let laps=[]
 for(let k=0;k<starts.length-1;k++){
 const l=starts[k],r=starts[k+1],time=(r-l)/hz
 if(time<t-.5||time>t*1.08)continue
 const fuel=v('Fuel Level',l),burn=fuel-v('Fuel Level',r)
 const a=wear(l),b=wear(r)
 if(burn<=0||burn>12)continue
 const loss=a.map((x,j)=>x!=null&&b[j]!=null?b[j]-x:null)
 if(loss.some(x=>x!=null&&x<-.2))continue
 laps.push({time:l===i?t:time,burn,fuel,loss,lap:k+1})
 }
 const step=Math.max(1,Math.round(hz/10))
 let corrections=0,overlap=0,braking=0,turns=0,onPower=0,samples=0
 const corner=wheels.map(()=>({height:[],pressure:[],travel:[],rate:[]}))
 for(let j=i+step;j<end;j+=step){
 let speed=v('Ground Speed',j)
 if(speed<55)continue
 samples++
 const steer=Math.abs(sample('Steering Wheel Position',j)??0)
 const throttle=sample('Throttle Pos',j),brake=sample('Brake Pos',j)
 if(brake>10){braking++;if(steer>15)overlap++}
 if(steer>20){
 turns++;if(throttle>60)onPower++
 if(throttle!=null&&v('Throttle Pos',j-step)-throttle>25&&brake<5)corrections++
 }
 for(let [k,w] of wheels.entries()){
 let c=corner[k],h=sample('Ride Height '+w,j),p=sample('Tyre Pressure '+w,j),x=sample('Susp Pos '+w,j)
 if(h!=null)c.height.push(h)
 if(p!=null)c.pressure.push(p)
 if(x!=null){c.travel.push(x);c.rate.push((x-v('Susp Pos '+w,j-step))*hz/step)}
 }
 }
 const percentile=(a,q)=>a.length?a.sort((x,y)=>x-y)[Math.floor((a.length-1)*q)]:null
 return {laps,wear:wear(i),trackC:sample('Track Temperature',i),weather:sample('Ambient Temperature',i),
 driver:{corrections:turns?corrections:null,trail:braking&&turns?overlap/braking:null,power:turns?onPower/turns:null},
 wheels:corner.map(c=>({low:percentile(c.height,.02),pressure:median(c.pressure),travel:percentile(c.travel,.98),rate:percentile(c.rate.map(Math.abs),.9)}))}
}
module.exports={extract,avg,median}
