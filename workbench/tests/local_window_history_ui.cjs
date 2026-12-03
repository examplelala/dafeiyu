/* Isolated browser fixtures: pagination, delta merging and duplicate suppression. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),origin='https://history.example.test',id='a'.repeat(32);
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||undefined});
 try{for(const width of [1440,390]){
  const page=await browser.newPage({viewport:{width,height:900}}),requests=[],errors=[];let cursor=24;
  const w={id,number:1,title:'历史加载测试',status:'ready',push_mode:'off',latest_turn:{id:'t24',status:'completed'},cursor};
  const turns=Array.from({length:24},(_,i)=>({id:'t'+(i+1),position:i+1,status:'completed',text:'问题 '+(i+1),final_text:'回复 '+(i+1)}));
  const messages=rows=>rows.flatMap(t=>[{id:'user:'+t.id,turn_id:t.id,sender:'user',type:'text',text:t.text},{id:'result:'+t.id,turn_id:t.id,sender:'bot',type:'text',text:t.final_text+'\n\n'+('这是用于验证历史分页和阅读位置的示例内容。').repeat(8)}]);
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
   window.__streams=[];
   window.EventSource=class extends EventTarget{
    static OPEN=1;static CONNECTING=0;static CLOSED=2;
    constructor(url){super();this.url=url;this.readyState=1;window.__streams.push(this);setTimeout(()=>this.onopen?.(new Event('open')),0);}
    close(){this.readyState=2;}
   };
  });
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   const json=value=>route.fulfill({contentType:'application/json',body:JSON.stringify(value)});
   if(p.startsWith('/api/')&&req.method()!=='GET')throw Error('Unexpected mutation');
   if(p==='/api/agents')return json({features:{local_windows:true},agents:[{id:'daxiaojie',name:'大小姐'}]});
   if(p==='/api/local-windows')return json({enabled:true,connected:true,windows:[w]});
   if(p==='/api/local-windows/'+id+'/messages'){
    requests.push(Object.fromEntries(url.searchParams));
    await new Promise(resolve=>setTimeout(resolve,100));
    const delta=url.searchParams.has('after'),before=Number(url.searchParams.get('before'))||Infinity,start=Number(url.searchParams.get('start'))||0;
    const rows=delta?turns.filter(t=>t.position>=start):turns.filter(t=>t.position<before).slice(-20);
    const meta={window:w,connected:true,pushes:[],cursor,revision:String(cursor).padStart(64,'0'),delta,before:rows[0]?.position,has_older:rows[0]?.position>1};
    if(delta&&url.searchParams.get('revision')===meta.revision)return json({...meta,unchanged:true});
    const changed=delta?rows.filter(t=>t.position===24):rows;
    return json({...meta,turns:changed,messages:messages(changed),permission:null,permission_submitted:null});
   }
   if(p.endsWith('/state')&&p.startsWith('/api/agents/'))return json({available:true,sessions:[]});
   if(p.endsWith('/messages')&&p.startsWith('/api/agents/'))return json({messages:[]});
   if(p==='/api/state')return json({settings:{},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}});
   if(p.startsWith('/api/'))return json({});
   const file=path.join(root,p==='/'?'index.html':p.slice(1));if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
   const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};
   let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
   return route.fulfill({contentType:types[path.extname(file)]||'application/octet-stream',body});
  });
  await page.goto(origin+'/?view=daxiaojie&window='+id);
  const log=page.locator('.lw-messages');await page.locator('[data-message-id="result:t24"]').waitFor();
  assert.equal(await log.locator('[data-message-id]').count(),40);
  const count=requests.length;await page.waitForTimeout(4500);assert.equal(requests.length,count,'completed history was fetched repeatedly');
  await log.evaluate(n=>n.scrollTop=90);
  const anchor=page.locator('[data-message-id="user:t5"]'),top=await anchor.evaluate(n=>n.getBoundingClientRect().top);
  await page.locator('.lw-load-older').evaluate(n=>n.click());
  await page.locator('[data-message-id="user:t1"]').waitFor();
  await page.waitForFunction(()=>!document.querySelector('.lw-load-older'));
  assert(Math.abs(await anchor.evaluate(n=>n.getBoundingClientRect().top)-top)<3,'loading older messages moved the reading anchor');
  assert.equal(await log.locator('[data-message-id]').count(),48);
  turns[23].final_text='增量更新成功';cursor++;w.cursor=cursor;
  await page.evaluate(id=>{const source=window.__streams.find(s=>s.url==='/api/local-windows/events');for(let i=0;i<8;i++)source.dispatchEvent(new MessageEvent('changed',{data:JSON.stringify({window_id:id})}));},id);
  await page.waitForFunction(()=>document.querySelector('[data-message-id="result:t24"]')?.textContent.includes('增量更新成功'));
  assert.equal(await log.locator('[data-message-id]').count(),48,'incremental update discarded older pages or duplicated rows');
  assert(requests.some(r=>r.after==='24'&&r.start==='1'));
  const after=requests.length;await page.waitForTimeout(1000);assert(requests.length<=after+1,'coalesced invalidations caused repeated full loads');
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(errors,[]);
  console.log(JSON.stringify({width,pagination:true,scrollAnchor:true,incrementalMerge:true,idleFetchesSuppressed:true}));await page.close();
 }}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
