/* Browser regression: message events arrive before final; all services mocked. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),origin='http://work.example.test';
(async()=>{
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
   window.testSources=[];
   class Source extends EventTarget{
    static OPEN=1;constructor(url){super();this.url=url;this.readyState=1;window.testSources.push(this);setTimeout(()=>this.onopen?.(),0);}
    close(){this.readyState=2;}
    emit(payload,seq,type='message'){this.dispatchEvent(new MessageEvent(type,{data:JSON.stringify(payload),lastEventId:String(seq)}));}
   }
   window.EventSource=Source;
  });
  let releaseSend,releaseHistory,holdHistory=false;
  const old={id:'old',sender:'bot',type:'text',text:'已有消息'};
  const user={id:'user',sender:'user',type:'text',text:'测试立即显示'};
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   assert.equal(url.origin,origin);
   const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   if(p==='/api/agents')return json({agents:[{id:'bailong',name:'白龙'}]});
   if(p.endsWith('/state'))return json({available:true,sessions:[],memory:{name:'小鱼'},pet:{ready:true}});
   if(p==='/api/fish/history')return json({messages:[]});
   if(p.endsWith('/messages')){if(holdHistory)await new Promise(r=>releaseHistory=r);return json({messages:[old],cursor:0});}
   if(p.endsWith('/send')){await new Promise(r=>releaseSend=r);return json({sent:true,message:user});}
   const file=path.join(root,p==='/'?'index.html':p.slice(1));
   if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
   const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png'};
   return route.fulfill({contentType:types[path.extname(file)]||'text/plain',body:fs.readFileSync(file).toString().replaceAll('{{TOKEN}}','fixture')});
  });
  await page.goto(origin+'/?view=bailong');await page.locator('[data-message-id=old]').waitFor();
  await page.evaluate(()=>window.oldNode=document.querySelector('[data-message-id=old]'));
  await page.locator('#agent-input-bailong').fill(user.text);await page.locator('#bailong [data-send]').click();
  await page.locator('.agent-msg').filter({hasText:'发送中…'}).waitFor();
  assert.equal(await page.locator('#agent-input-bailong').inputValue(),'');
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('dafeiyu.agent.bailong.draft')),'');
  assert.equal(await page.locator('.agent-text').filter({hasText:user.text}).count(),1);
  while(!releaseSend)await new Promise(r=>setTimeout(r,10));releaseSend();
  await page.waitForFunction(()=>document.querySelector('#bailong [data-send]').getAttribute('aria-busy')==='false');
  assert.equal(await page.locator('#agent-input-bailong').inputValue(),'');
  assert.equal(await page.locator('.agent-text').filter({hasText:user.text}).count(),1);
  // Hold a stale history request open while process and final events arrive.
  holdHistory=true;
  await page.evaluate(()=>window.testSources.at(-1).emit({messages:[]},0,'reset'));
  while(!releaseHistory)await new Promise(r=>setTimeout(r,10));
  const emit=async(payload,seq)=>page.evaluate(([p,s])=>window.testSources.at(-1).emit(p,s),[payload,seq]);
  await emit({message:{id:'process',sender:'bot',type:'text',text:'第一条过程回复'}},1);
  await page.locator('[data-message-id=process]').waitFor();
  assert.equal(await page.locator('[data-message-id=final]').count(),0);
  assert(await page.evaluate(()=>window.oldNode===document.querySelector('[data-message-id=old]')));
  await emit({message:{id:'card',sender:'bot',type:'card',card:{title:'处理中',markdown:'过程',buttons:[]}}},2);
  await emit({message:{id:'card',sender:'bot',type:'card',card:{title:'已完成',markdown:'处理完成',buttons:[]}}},3);
  await page.locator('[data-message-id=card]').filter({hasText:'已完成'}).waitFor();
  assert.equal(await page.locator('[data-message-id=card]').count(),1);
  await emit({message:{id:'final',sender:'bot',type:'text',text:'完整的最终回答'}},4);
  await page.locator('[data-message-id=final]').waitFor();releaseHistory();
  await page.waitForTimeout(150);
  assert.equal(await page.locator('[data-message-id=process]').count(),1);
  assert.equal(await page.locator('[data-message-id=final]').count(),1);
  // Duplicate delivery must not duplicate a bubble.
  await emit({message:{id:'final',sender:'bot',type:'text',text:'完整的最终回答'}},4);
  assert.equal(await page.locator('[data-message-id=final]').count(),1);
  await emit({deleted:'process'},5);await page.locator('[data-message-id=process]').waitFor({state:'detached'});
  await page.locator('.section-link[data-view=fish]').click();
  assert(await page.evaluate(()=>window.testSources.every(s=>s.readyState===2)));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({optimisticSend:true,composerClearedBeforeSendCompletes:true,processBeforeFinal:true,inPlaceCards:true,stableExistingNodes:true,staleHistoryProtected:true,deduplicated:true,hiddenStreamClosed:true,pageErrors:errors}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
