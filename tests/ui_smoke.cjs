/* Benign isolated UI logic test; does not start a browser, read source accounts or access the network. */
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(path.join(__dirname,'..','index.html'),'utf8');
const seedPath=path.join(__dirname,'..','examples','demo-report.json');
const demo=JSON.parse(fs.readFileSync(seedPath,'utf8'));
const js=[...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)].filter(x=>!x[1].includes('application/json')).map(x=>x[2]).join('\n');
const sampleSeed=(html.match(/<script[^>]*id="seed"[^>]*>([\s\S]*?)<\/script>/i)||[])[1];
const fixture=sampleSeed&&sampleSeed.includes('P02_SEED')?JSON.stringify(demo):sampleSeed;
let checks=0;
const ck=(label,cond)=>{assert.ok(cond,label);checks++;console.log('PASS',label)};
const node=(id='')=>({id,innerHTML:'',textContent:'',title:'',hidden:false,value:'',disabled:false,className:'',dataset:{},events:{},attrs:{},setAttribute(k,v){this.attrs[k]=v},removeAttribute(k){delete this.attrs[k]},addEventListener(k,v){this.events[k]=v},click(){this.onclick?.()},remove(){}});
function env(local){
 const elements=new Map(), domEvents={}, nav=['home','draft','hour'].map(s=>Object.assign(node(),{dataset:{view:s}}));
 const elem=id=>elements.get(id)||elements.set(id,node(id)).get(id);
 elem('seed').textContent=fixture;
 const requests=[],saved=[],urlMap=new Map(),timers=[],queue=[];
 const document={hidden:false,getElementById:elem,addEventListener:(k,f)=>domEvents[k]=f,
    querySelectorAll(s){return s==='nav [data-view]'?nav:[]},
    createElement(t){const n=node();if(t==='a')n.onclick=()=>saved.push({name:n.download,blob:urlMap.get(n.href)});return n;},
    body:{appendChild(){}}};
 const ctx=vm.createContext({document,console,location:local?{protocol:'http:',hostname:'127.0.0.1'}:{protocol:'file:',hostname:''},
   window:{scrollTo(){}},URL:{createObjectURL(b){let id='blob:'+urlMap.size;urlMap.set(id,b);return id;},revokeObjectURL(){}},
   URLSearchParams,Blob,AbortController,setTimeout:(f,ms)=>{const t=setTimeout(f,ms);t.unref();return t},clearTimeout,setInterval:f=>timers.push(f),
   fetch:async(u,opt)=>{requests.push(u);const k=queue.shift();if(!k)throw Error('no queued response');
     return {ok:k.ok??true,json:async()=>k.data,blob:async()=>new Blob(['simulated xlsx']),headers:{get:n=>k.headers?.[n]??''}}}});
 function run(s){return vm.runInContext(s,ctx)}
 const click=(dataset,id='')=>domEvents.click({target:{closest:()=>Object.assign(node(id),{dataset})}});
 const open=()=>run(js);
 const display=()=>elem('view').innerHTML;
 return {elem,run,display,click,open,timers,requests,saved,queue};
}
(async()=>{
const o=env(false);o.open();
ck('offline renders embedded synthetic mode',o.elem('mode').innerHTML.includes('模拟数据'));
ck('offline makes no API request',o.requests.length===0&&o.timers.length===0);
ck('home shows the four metrics or source context',/成交/.test(o.display())&&/增粉/.test(o.display())&&/消耗/.test(o.display()));
ck('same-name room selection isolates stores',(()=>{o.elem('room').value='1';o.elem('room').onchange();return o.run("context().rm.shop")==='另一个演示店'})());
o.elem('room').value='0';o.elem('room').onchange();
o.click({view:'draft'});
ck('fill preview shows separate draft and export',o.display().includes('整间房 Excel')&&o.display().includes('本场明细 CSV'));
o.click({show:'pending'});
ck('pending-only screen does not pretend to write to Feishu',o.run("show")==='pending'&&o.display().includes('待核'));
o.click({},'csv');
ck('CSV download generated locally',o.saved.length===1&&o.saved[0].name.endsWith('.csv')&&o.requests.length===0);
ck('CSV formula prefix escaped',o.run("csvCell('=7+8')").startsWith(`"'`));
o.click({view:'hour'});
ck('hour screen displays evidence gaps and not zero-fill',o.display().includes('整点快照')&&o.display().includes('缺报不补 0'));
const unsafe=JSON.parse(JSON.stringify(demo));unsafe.current[0].label='<img src=x onerror=alert(1)>';
await o.elem('file').events.change({target:{files:[{size:1024,text:async()=>JSON.stringify(unsafe)}],value:'source.json'}});
ck('imported label is escaped',!o.elem('room').innerHTML.includes('<img')&&o.elem('room').innerHTML.includes('&lt;img'));
ck('local import remains offline',o.run("origin")==='file'&&o.requests.length===0);
if(process.argv[2]){
 const hist=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
 const latest=hist.sessions.find(s=>s.session==='J10');
 const rendered=Number(latest.detail_gmv_yuan).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
 await o.elem('file').events.change({target:{files:[{size:1024,text:async()=>JSON.stringify(hist)}],value:'r02.json'}});
 o.click({view:'home'});
 ck('R02 came in as a historical archive',o.run("report.mode")==='historical'&&o.elem('mode').innerHTML.includes('历史回放'));
 ck('R02 selected latest archive without making a live claim',o.run("sid")==='J10'&&o.display().includes(rendered)&&o.display().includes('历史'));
 ck('R02 does not make a workbook available in file mode',o.run('canTrial()')===false&&o.requests.length===0);
}
const online=env(true); online.queue.push({data:{ok:true,status:'ready',report:demo,revision:'1234567890',trial_available:true,loaded_at:demo.asof}});
online.open();await new Promise(r=>setImmediate(r));
ck('service renders accepted revision and registers timer',online.run("revision")==='1234567890'&&online.timers.length===1);
online.click({view:'draft'});
ck('service opens Excel for qualified and ready source',online.run('canTrial()')===true);
online.queue.push({headers:{'content-type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
 'content-disposition':'attachment;filename=TCL-local-trial-1234567890.xlsx'}});
await online.run("excel()");
ck('XLSX request scoped and no Feishu write',online.requests.at(-1).startsWith('/api/trial.xlsx?')&&online.requests.at(-1).includes('shop=')&&online.saved.length===1);
const bumped=JSON.parse(JSON.stringify(demo));
const row=bumped.draft.find(r=>r.shop==='演示店'&&r.shift==='A2'&&r.metric==='gmv');
row.value='350.00';row.segments[1].value='200.00';
online.queue.push({data:{ok:true,status:'ready',report:bumped,revision:'updatedrev',trial_available:true,loaded_at:demo.asof}});
online.timers[0]();await new Promise(r=>setImmediate(r));
ck('poll renders file revision without a page reload',online.run('revision')==='updatedrev'&&online.run("report.draft.find(x=>x.shift==='A2'&&x.metric==='gmv').value")==='350.00');
online.queue.push({data:{ok:true,status:'cached',report:bumped,revision:'updatedrev',trial_available:false,message:'坏文件，保留缓存'}});
await online.run('poll(true)');
ck('cached revision shown and new workbook blocked',!online.run('canTrial()')&&online.elem('mode').innerHTML.includes('上次有效数据'));
console.log('UI JS 逻辑测试通过',checks,'项。不是完整浏览器渲染，也未测试 iPhone。');
})().catch(e=>{console.error(e);process.exitCode=1});
