'use strict'
const fs=require('fs'),path=require('path'),cp=require('child_process')
const root=process.env.RF2_ROOT||path.join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Steam/steamapps/common/rFactor 2')
const dir=path.join(root,'Installed/Locations'),mgr=path.join(root,'Bin64/ModMgr.exe')
const local=path.join(__dirname,'data','tracks')
function list(){
 const tracks={}
 if(!fs.existsSync(dir))return tracks
 for(let n of fs.readdirSync(dir).filter(n=>/^AOS_[A-Za-z0-9_]+$/i.test(n))){
 let base=path.join(dir,n)
 if(!fs.statSync(base).isDirectory())continue
 let version=fs.readdirSync(base).filter(v=>/^\d+(\.\d+)*$/.test(v)).sort((a,b)=>a.localeCompare(b,'en',{numeric:true})).pop()
 if(!version)continue
 let mas=path.join(base,version,n+'.mas')
 if(fs.existsSync(mas))tracks[n]={mas,version}
 }
 return tracks
}
function importOne(n,{mas,version}){
 const target=path.join(local,n,version),stamp=String(fs.statSync(mas).mtimeMs)
 const gdb=path.join(target,n+'.gdb'),file=path.join(target,n+'.aiw'),key=path.join(target,'stamp')
 if(!fs.existsSync(key)||fs.readFileSync(key,'utf8')!==stamp||!fs.existsSync(file)||!fs.existsSync(gdb)){
 fs.mkdirSync(target,{recursive:true})
 cp.execFileSync(mgr,['-x'+mas,n+'.AIW',n+'.gdb','-o'+target],{cwd:target,windowsHide:true,timeout:5000,stdio:'pipe'})
 if(!fs.existsSync(file)||!fs.existsSync(gdb))throw Error('Не извлечена трасса '+n)
 fs.writeFileSync(key,stamp)
 }
 const s=fs.readFileSync(gdb,'latin1'),val=k=>s.match(new RegExp('^\\s*'+k+'\\s*=\\s*([^\\r\\n/]+)','im'))?.[1].trim()
 const folder=val('SettingsFolder')
 return {title:val('TrackName'),folder:/^[a-z0-9_ -]+$/i.test(folder||'')?folder:n,file}
}
module.exports={list,importOne}
