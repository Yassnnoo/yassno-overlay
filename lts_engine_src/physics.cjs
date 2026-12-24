'use strict'
// Import private vehicle physics from the user's installed mod. No MAS files
// or extracted data are shipped with the launcher.
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process')
const root=process.env.RF2_ROOT||path.join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Steam/steamapps/common/rFactor 2')
// The two car numbers follow the HDV slot order of the installed RP94 grid.
const teams={Williams:['00','02'],Tyrrell:['03','04'],Benetton:['05','06'],McLaren:['07','08'],
 Footwork:['09','10'],Lotus:['11','12'],Jordan:['14','15'],Larousse:['19','20'],
 Minardi:['23','24'],Ligier:['25','26'],Ferrari:['27','28'],Sauber:['29','30'],Pacific:['33','34']}
const grid=new Map()
for(const [team,numbers] of Object.entries(teams))numbers.forEach((number,i)=>{
 const car=team.toUpperCase()+'_RP94_'+number
 grid.set(car,{name:team+' №'+number,hdv:'F1_1994_'+team.toUpperCase()+(i+1)+'.HDV'})
})
let cache
function prepare(car){
 const vehicle=grid.get(car)
 if(!vehicle)throw Error('Неизвестная машина AOS RP 94')
 const names=[vehicle.hdv,'F1_1994_ENGINE.INI','F1_1994_GEARS.INI']
 const installed=path.join(root,'Installed','Vehicles','AOS_RP_94')
 if(!fs.existsSync(installed))throw Error('Не установлен мод AOS RP 94')
 const version=fs.readdirSync(installed,{withFileTypes:true}).filter(x=>x.isDirectory()&&/^\d+(\.\d+)*$/.test(x.name)).map(x=>x.name).sort((a,b)=>a.localeCompare(b,'en',{numeric:true})).pop()
 if(!version)throw Error('Не найдена версия AOS RP 94')
 const source=path.join(installed,version)
 const archives=['F1_1994_Car.mas',car.split('_')[0].toLowerCase()+'_rp94.mas'].map(n=>path.join(source,n)).filter(n=>fs.existsSync(n))
 if(!archives.length)throw Error('Не найдены архивы '+vehicle.name)
 const dest=path.join(__dirname,'data','physics',version,car),stamp=archives.map(n=>`${path.basename(n)}:${fs.statSync(n).mtimeMs}:${fs.statSync(n).size}`).join('|')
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
   if(!names.every(n=>fs.existsSync(path.join(stage,n))))throw Error('Не удалось извлечь физику '+vehicle.name+' из локального мода')
   for(const n of names)fs.copyFileSync(path.join(stage,n),path.join(dest,n))
   fs.writeFileSync(marker,stamp)
  }finally{fs.rmSync(stage,{recursive:true,force:true})}
 }
 cache={dest,names}
}
function read(name){
 if(!cache)throw Error('Сначала выбери машину AOS RP 94')
 if(name==='vehicle')name=cache.names[0]
 if(!cache.names.includes(name))throw Error('Неизвестный файл физики')
 return fs.readFileSync(path.join(cache.dest,name),'latin1')
}
module.exports={read,prepare,grid}
