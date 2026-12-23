'use strict'
// Import private vehicle physics from the user's installed mod. No MAS files
// or extracted data are shipped with the launcher.
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process')
const root=process.env.RF2_ROOT||path.join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Steam/steamapps/common/rFactor 2')
const names=['F1_1994_FERRARI1.HDV','F1_1994_ENGINE.INI','F1_1994_GEARS.INI']
let cache
function prepare(){
 if(cache)return cache
 const installed=path.join(root,'Installed','Vehicles','AOS_RP_94')
 if(!fs.existsSync(installed))throw Error('Не установлен мод AOS RP 94')
 const version=fs.readdirSync(installed,{withFileTypes:true}).filter(x=>x.isDirectory()&&/^\d+(\.\d+)*$/.test(x.name)).map(x=>x.name).sort((a,b)=>a.localeCompare(b,'en',{numeric:true})).pop()
 if(!version)throw Error('Не найдена версия AOS RP 94')
 const source=path.join(installed,version)
 const archives=['F1_1994_Car.mas','ferrari_rp94.mas'].map(n=>path.join(source,n)).filter(n=>fs.existsSync(n))
 if(!archives.length)throw Error('Не найдены архивы Ferrari AOS RP 94')
 const dest=path.join(__dirname,'data','physics',version),stamp=archives.map(n=>`${path.basename(n)}:${fs.statSync(n).mtimeMs}:${fs.statSync(n).size}`).join('|')
 fs.mkdirSync(dest,{recursive:true})
 const marker=path.join(dest,'stamp')
 if(!fs.existsSync(marker)||fs.readFileSync(marker,'utf8')!==stamp||!names.every(n=>fs.existsSync(path.join(dest,n)))){
  // Use a fresh staging directory so old cached physics cannot mix with a mod update.
  const stage=fs.mkdtempSync(path.join(dest,'extract-'))
  try{
   const mgr=path.join(root,'Bin64','ModMgr.exe')
   for(const archive of archives){
    const needed=names.filter(n=>!fs.existsSync(path.join(stage,n)))
    if(!needed.length)break
    cp.execFileSync(mgr,['-x'+archive,...needed,'-o'+stage],{cwd:stage,windowsHide:true,timeout:15000,stdio:'pipe'})
   }
   if(!names.every(n=>fs.existsSync(path.join(stage,n))))throw Error('Не удалось извлечь физику Ferrari из локального мода')
   for(const n of names)fs.copyFileSync(path.join(stage,n),path.join(dest,n))
   fs.writeFileSync(marker,stamp)
  }finally{fs.rmSync(stage,{recursive:true,force:true})}
 }
 cache=dest;return cache
}
function read(name){if(!names.includes(name))throw Error('Неизвестный файл физики');return fs.readFileSync(path.join(prepare(),name),'latin1')}
module.exports={read}
