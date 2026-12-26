'use strict'
const fs=require('node:fs'),http=require('node:http'),path=require('node:path')
const {request,running}=require('./queue.cjs')
if(process.argv.includes('--json')){process.stdout.write(JSON.stringify(request("auto")));process.exitCode=0}
else {
let last=Date.now(),host='',token=require('node:crypto').randomUUID(),base='/'+token+'/'
const server=http.createServer((req,res)=>{
 if(req.headers.host!==host||req.method!=='GET'||!req.url.startsWith(base)){res.writeHead(404);res.end();return}
 let name=req.url.slice(base.length)
 res.setHeader('Cache-Control','no-store');res.setHeader('X-Content-Type-Options','nosniff')
 res.setHeader('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
 try{
 if(name==='pit'){
  last=Date.now();res.setHeader('Content-Type','application/json')
  require('./pit.cjs')().then(r=>res.end(JSON.stringify(r)),e=>res.end(JSON.stringify({error:e.message})))
  return
 }
 if(/^scan(?:\?((?:TEL_|DAM_)?(?:auto|Jerez|Suzuka|AOS_[A-Za-z0-9_]+))(?:~[A-Z]+_RP94_\d{2})?(?:&refresh(?:=[a-f0-9]{16})?)?)?$/.test(name)){last=Date.now();res.setHeader('Content-Type','application/json');let result=request(name.split('?')[1]?.split('&')[0]||'auto',name.includes('&refresh'),name.split('=')[1]);if(result.data&&String(result.data.date)===req.headers['x-version'])result.data=undefined;res.end(JSON.stringify(result));return}
 const command=name.match(/^task\/((?:TEL_|DAM_)?(?:auto|AOS_[A-Za-z0-9_]+)(?:~[A-Z]+_RP94_\d{2})?)\/(night|stop|saved)\/(0|75|80|85|90)(?:\/([a-f0-9]{16}))?$/)
 if(command){
  last=Date.now()
  const [,k,mode,limit,id]=command
  res.setHeader('Content-Type','application/json')
  res.end(JSON.stringify(request(k,mode==='night',id,mode,+limit)));return
 }
 if(!['','ui.js','profiles.js'].includes(name)){res.writeHead(404);res.end();return}
 res.setHeader('Content-Type',(name?'application/javascript':'text/html')+'; charset=utf-8')
 res.end(fs.readFileSync(path.join(__dirname,name||'index.html')))
 }catch(e){res.writeHead(500);res.end(e.message)}
})
server.listen(0,'127.0.0.1',()=>{
 host='127.0.0.1:'+server.address().port
 console.log('http://'+host+base)
})
setInterval(()=>{if(!running()&&Date.now()-last>600000)server.close(()=>process.exit(0))},15000).unref()
}
