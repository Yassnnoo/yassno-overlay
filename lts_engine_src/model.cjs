'use strict'
const {read}=require('./physics.cjs'),arr=s=>s.split(',').map(Number),cl=(v,a,b)=>Math.max(a,Math.min(v,b))
let N=0,at=i=>(i+N)%N
const engine=read('F1_1994_ENGINE.INI')
let curve=[...engine.matchAll(/RPMBase=\((\d+),[^,]+,([\d.-]+)/g)].map(m=>[+m[1],+m[2]])
function tq(n){let j=curve.findIndex(a=>a[0]>=n);if(j<1)return 0;let [x,y]=curve[j-1],[X,Y]=curve[j];return y+(Y-y)*(n-x)/(X-x)}
// SI, effective axle-independent point mass, dry flying lap
function run(q,L,mu=1.9,down=2,drag=.76,radius=.315){
const m=mass+.75*L,g=9.81,rat=extra||referenceGears,top=(rpmLimit-10)*radius*Math.PI/30/(5*rat[5])
function power(v){let best=0,G=0;rat.forEach((r,j)=>{let n=v*r*5/radius*30/Math.PI;if(n>rpmLimit-1)return;let force=tq(Math.max(n,7000))*r*5*.94/radius;if(force>best){best=force;G=j+1}});return [best,G]}
let grip=v=>g*(mu+down*v*v/(m*g+.6*v*v))
let cap=q.map((p,i)=>{let lo=0,hi=top;for(let j=0;j<20;j++){let v=(lo+hi)/2;if(v*v*Math.abs(p.k)>grip(v)*(adjust?.[i]?.lat||1)+p.bank*g)hi=v;else lo=v}return lo})
let V=cap.slice()
for(let loop=0;loop<3;loop++){
for(let dir of [-1,1]){let shift=0,gear=0
for(let j=0;j<N;j++){
let i=dir<0?N-1-j:j,p=q[i],v=V[i],to=at(i+dir),ds=dir>0?p.ds:q[to].ds
let h=grip(v)*(adjust?.[i]?.lat||1),lat=Math.max(0,v*v*Math.abs(p.k)-p.bank*g),remaining=Math.sqrt(Math.max(0,h*h-lat*lat))
let resist=drag*v*v/m+.015*g+p.grade*g
let acc=remaining*braking*(adjust?.[i]?.br||1)+resist
if(dir>0){let [force,G]=power(v);if(G>gear&&gear)shift=.058;if(G<gear&&v>0.97*(rpmLimit-10)*radius*Math.PI/30/(5*rat[G-1])){G=gear;let r=rat[G-1];force=tq(v*r*5/radius*30/Math.PI)*r*5*.94/radius}gear=G;let fraction=Math.max(0,1-shift*v/ds);shift=Math.max(0,shift-ds/v);acc=Math.min(force*fraction/m,remaining*drive*(adjust?.[i]?.ac||1))-resist}
V[to]=Math.min(V[to],Math.sqrt(Math.max(1,v*v+2*acc*ds)))}}}
let dt=V.map((v,i)=>2*q[i].ds/(v+V[at(i+1)]))
return {t:dt.reduce((s,v)=>s+v,0),V,dt,gears:V.map(v=>power(v)[1])}}

// Generic starting assumptions. The fit in learn.cjs derives corrections from the local driver's outings.
let calibration={drag:0,brake:1,power:1},extra=null,braking=.95,drive=.75
const base=[2.0,3.0],best=[1.0,.75,.95,.75,.001],wear=0
const avg=a=>a.reduce((s,x)=>s+x,0)/a.length
const hdv=read('vehicle'),gears=[...read('F1_1994_GEARS.INI').split('[FINAL_DRIVE]')[0].matchAll(/Ratio=\((\d+),(\d+)\)/g)].map(m=>m[2]/m[1])
const finalBlock=read('F1_1994_GEARS.INI').split('[FINAL_DRIVE]')[1]
const bevel=finalBlock.match(/Bevel=\((\d+),(\d+)\)/)
const finals=[...finalBlock.matchAll(/Ratio=\((\d+),(\d+)\)/g)].map(m=>(bevel?bevel[2]/bevel[1]:1)*m[2]/m[1])
function ratio(g,i){if(g>=5)return gears[i];let m=hdv.match(new RegExp('Gear'+g+'Special=\\('+i+',.*?"(\\d+),(\\d+)"'));return m[2]/m[1]}
function params(n){let m=hdv.match(new RegExp(n+'=\\(([^)]+)'));return arr(m[1])}
function poly(n,x){let [a,b,c]=params(n);return a+b*x+c*x*x}
const mass=Number(hdv.match(/^Mass=([\d.]+)/m)?.[1])
const rpmRange=arr(engine.match(/RevLimitRange=\(([^)]+)\)/)[1])
const rpmLimit=rpmRange[0]+rpmRange[1]*(rpmRange[2]-1)
if(!(mass>0&&rpmLimit>0&&curve.length>10))throw Error('Некорректная локальная физика AOS')
const track=[1.6,1.6],wb=2.9,cgh=params('CGHeightRange')[0]
let referenceZ,referenceGears,stock
function tune(z){
let [kf,kr,bf,br,p,c,h]=z
let a=(kf+2*bf),b=(kr+2*br)
let rf=a*193/(a+193)*track[0]**2,rr=b*220/(b+220)*track[1]**2
return {pressure:(20+(z[19]??40))/60,rear:z[15]??.583,bias:z[16]??.44,kf,kr,bf,br,rf:rf/(rf+rr),p:p/100,c:c/100,h}}
function setReference(z){referenceZ=z.slice();stock=tune(z);referenceGears=gearset(z)}
function gearset(z){return [ratio(1,0),...z.slice(7,12).map((v,i)=>ratio(i+2,v))].map(r=>r*finals[z[18]??0]/5)}
function loads(o,m,v,ay,ax,az=0,roll=1){
let F=(m*(1-o.rear)-48)*9.81+.70*v*v+460*(m/652)*ax+1930*az
let R=(m*o.rear-60)*9.81+1.14*v*v-470*(m/652)*ax+2480*az
let split=.614+roll*(o.rf-stock.rf)
let moment=m*cgh*9.81*ay
let df=moment*split/1.69,dr=moment*(1-split)/1.605
return [F/2-df,F/2+df,R/2-dr,R/2+dr]}
let adjust=null
// Local sensitivity around the V2.1 baseline at each track point. Positive ax = braking in DAM.
function wheel(o,s){
let {m,v,ay,ax,turn,roll,exp,locking,scrub}=s
let forces=loads(o,m,v,ay,ax,0,roll)
if(o.aero){let {df,dr,h,eff,rake}=o.aero
let rel=h+(o.kr-stock.kr)*(1.14*v*v-470*ax)/(2*stock.kr*o.kr)-(o.kf-stock.kf)*(.7*v*v+460*ax)/(2*stock.kf*o.kf)
let wingF=eff*(df*(1+.695/wb)-dr*.345/wb)+.33*rel*rake,wingR=eff*(dr*(1+.345/wb)-df*.695/wb)+.67*rel*rake
for(let j=0;j<4;j++)forces[j]+=.5*v*v*(j<2?wingF:wingR)}
let f=forces[0]+forces[1]+48*9.81,r=forces[2]+forces[3]+60*9.81
let dF=Math.min(f/2,Math.abs(forces[0]-forces[1])/2),dR=Math.min(r/2,Math.abs(forces[2]-forces[3])/2)
let F=f/2-dF,R=r/2-dR
function tire(z){return z*(Math.pow((z+400)/2400,-exp))}
let fo=tire(f-F),fi=tire(F),ro=tire(r-R),ri=tire(R)
let lateral=Math.min((fo+fi)/(1-o.rear),(ro+ri)/o.rear)
let torqueDiff=2*o.h/.318*locking,mu=2.15
function available(lock){return Math.min(ro+ri,(2*ri+torqueDiff/mu)/(1-lock*locking))}
let tr=available(o.p),co=available(o.c),front=2*fi
let brake=Math.min(4*3400*o.pressure/(.318*mu),(.7*front+.3*(fo+fi))/(1-o.bias),co/o.bias)
let lockYaw=turn*1.605*(o.h/.318+Math.abs(ax)*9.81*m*(ax>0?o.c*o.bias:o.p)*.5)*scrub
let head=(o.kf-stock.kf)*(.7*v*v+460*ax)/(2*stock.kf*o.kf),tail=(o.kr-stock.kr)*(1.14*v*v-470*ax)/(2*stock.kr*o.kr)
let ride=1
return {lat:lateral*ride,br:brake-lockYaw,ac:tr-lockYaw,F,R,head,tail}}
function scenario(line,L,w,drag,roll,exp,locking,scrub,pitch,scale=1){
N=line.length;extra=referenceGears;adjust=null
let k=(best[0]-best[4]*w)*scale;braking=best[2]*calibration.brake;drive=best[3]*calibration.power;drag+=calibration.drag
function lap(){return run(line,L,base[0]*k,base[1]*k,drag,.318)}
let ref=lap(),m=mass+.75*L
let pts=line.map((p,i)=>{let v=ref.V[i],u=ref.V[at(i+1)],ax=(v*v-u*u)/(2*p.ds*9.81),ay=Math.max(0,v*v*Math.abs(p.k)/9.81-p.bank);let s={m,v,ax,ay,roll,exp,locking,scrub,pitch,turn:Math.abs(p.k)};s.b=wheel(stock,s);return s})
return {pts,ref,lap,L,line,k,drag}}
let S=[]
function aero(z){
let df=poly('FWLiftParams',referenceZ[12])-poly('FWLiftParams',z[12]),dr=poly('RWLiftParams',referenceZ[13])-poly('RWLiftParams',z[13])
let h=z[14]-referenceZ[14]-((z[17]??referenceZ[17])-referenceZ[17]),dd=poly('FWDragParams',z[12])-poly('FWDragParams',referenceZ[12])+poly('RWDragParams',z[13])-poly('RWDragParams',referenceZ[13])+.000325*h
return {df,dr,h,dd}}
const effs=[1,.5,.75,1.15,.85],rakes=[0,-.006,.006,-.003,.003]
function lap(z,j,eff=effs[j],rake=rakes[j],detail=false){
let s=S[j];N=s.line.length;let o=tune(z),a=aero(z);o.aero={...a,eff,rake};extra=gearset(z)
let minR=Infinity,minF=Infinity,ex=0
adjust=s.pts.map((p,i)=>{let l=wheel(o,p),b=p.b
let ac=(l.ac+500)/(b.ac+500)
if(p.ay>1){minR=Math.min(minR,l.R);minF=Math.min(minF,l.F)}
if(p.ax<-.15&&p.ay>.7)ex+=(ac-1)*s.ref.dt[i]
return {lat:l.lat/b.lat,br:(l.br+500)/(b.br+500),ac}})
let r=run(s.line,s.L,base[0]*s.k,base[1]*s.k,s.drag+a.dd,.318),max=Math.max(...r.V)*3.6
// Compare capacities on the same reference points, weighted by time in each phase.
function meanRatio(key,inside){
 let sum=0,seconds=0
 for(let i=0;i<adjust.length;i++){
  const p=s.pts[i],w=s.ref.dt[i],r=adjust[i][key]
  if(inside(p)&&Number.isFinite(r)&&w>0){seconds+=w;sum+=r*w}
 }
 return seconds>0?sum/seconds:null
}
return {dt:r.t-s.ref.t,t:r.t,max,ex,minF,minR,...(detail?{times:r.dt,capacity:{entry:meanRatio('lat',p=>p.ax>.15&&p.ay>.7),corner:meanRatio('lat',p=>p.ay>1),brake:meanRatio('br',p=>p.ax>.35),exit:meanRatio('ac',p=>p.ax<-.15&&p.ay>.7)},v:r.V.map(x=>x*3.6)}:{})}}

module.exports={setReference}

module.exports.configure=(line,L,scale=1,loss=wear,cal={drag:0,brake:1,power:1},n=5)=>{calibration=cal;S=effs.slice(0,n).map((_,i)=>scenario(line,L,loss,best[1]+[0,.025,-.025,0,0][i],[1,1,.8,1.1,1][i],[.14,.14,.10,.16,.14][i],[1,1,.65,1.1,.8][i],1,0,scale))}
module.exports.trial=z=>S.map((s,i)=>lap(z,i,effs[i],rakes[i],i===0))
module.exports.ratio=ratio

module.exports.finals=finals

module.exports.plan=(line,scale,cal,specs)=>{
 calibration=cal
 S=specs.map(({fuel,wear=0,mode=0})=>scenario(line,fuel,wear,best[1]+[0,.025,-.025,0,0][mode],[1,1,.8,1.1,1][mode],[.14,.14,.10,.16,.14][mode],[1,1,.65,1.1,.8][mode],1,0,scale))
 return (z,j,detail=false)=>lap(z,j,effs[specs[j].mode||0],rakes[specs[j].mode||0],detail)
}
