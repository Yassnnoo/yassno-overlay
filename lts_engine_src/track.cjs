'use strict'
const fs=require('fs'),read=n=>fs.readFileSync(n,'latin1'),arr=s=>s.split(',').map(Number),cl=(v,a,b)=>Math.max(a,Math.min(v,b))
module.exports=function build(file){
let P=read(file).split('wp_pos=(').slice(1).map(s=>{
let a=k=>arr(s.split('wp_'+k+'=(')[1]?.split(')')[0]||'');let [x,y,z]=arr(s.split(')')[0]),[u,v,w]=a('perp'),[l,r]=a('width'),[sector,d]=a('score');return {x,y,z,u,v,w,l,r,d,sector,branch:a('branchID')[0],off:a('pathinfo2')[1]}}).filter(p=>p.branch===0).sort((a,b)=>a.d-b.d)
let N=P.length,at=i=>(i+N)%N,dist=(a,b)=>Math.hypot(a.x-b.x,a.z-b.z,a.y-b.y)
let margin=1.05;let bound=(i,t)=>cl(t,margin-P[i].l,P[i].r-margin)
function path(iter,seed=0){
let a=P.map((p,i)=>bound(i,Array.isArray(seed)?seed[i]:p.off*seed)),points=()=>P.map(({x,y,z,u,v,w},i)=>({x:x+a[i]*u,y:y+a[i]*v,z:z+a[i]*w}))
for(let j=0;j<iter;j++){let q=points();a=a.map((t,i)=>{let p=P[i],g=k=>{let b=q[at(i+k)];return (b.x-q[i].x)*p.u+(b.z-q[i].z)*p.w};return bound(i,t+.059*(4.04*(g(1)+g(-1))-g(2)-g(-2)))})}
let q=points();return q.map((p,i)=>{let prev=q[at(i-2)],next=q[at(i+2)],dx=p.x-prev.x,dz=p.z-prev.z,ex=next.x-p.x,ez=next.z-p.z,ds=dist(p,q[at(i+1)]),k=2*(dx*ez-dz*ex)/(Math.hypot(dx,dz)*Math.hypot(ex,ez)*Math.hypot(dx+ex,dz+ez));return {...p,ds,k,grade:(next.y-prev.y)/dist(prev,next),bank:Math.sign(k)*P[i].v,d:P[i].d,off:a[i]}})}

if(N<100||N>5000||dist(P[0],P[N-1])>25)throw Error('AIW: контур не замкнут')
let q=path(120,1);if(!q.every(p=>[p.d,p.ds,p.k,p.bank,p.grade].every(Number.isFinite)&&p.ds>0))throw Error('AIW: неверные точки');return q}
