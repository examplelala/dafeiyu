/* Loading checks use intercepted fixtures only, with no live task or model calls. */
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const fs=require('fs'),path=require('path'),assert=require('assert');
const origin='http://127.0.0.1:9876',staticRoot=path.resolve(__dirname,'../static');
const task={id:'demo',title:'检查按需加载',cwd:'F:\\demo',status:'paused',rounds:1,max_rounds:2,batch_start_round:0,
  budget_usd:3,model:'demo',last_result:'本轮进展：完成检查。下一步：整理结果。',prompt:'完整原始目标',continuation:'继续推进',interval_seconds:5};
const state={settings:{enabled:true,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3,notify_start_hour:9,notify_end_hour:21,daily_limit:5,min_lead_minutes:60},
  items:[{item_id:'demo',title:'演示事项',is_following:true,status:'open',notice_history:[]}],reminders:[],runs:[],work_tasks:[],notifications:[],sync_jobs:[],
  auto:{tasks:[task],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},
  model_policy:{options:[{id:'demo',label:'演示模型'}],cooldowns:[]},task_schedules:[{id:'nightly-scan',daily_times:'["09:00","14:00","20:00"]'}],
  tunnel:{status:'disabled'},database:'演示数据'};
state.inspection={enabled:true,times:['09:00','14:00','20:00'],runs:[],sources:[],issues:[],
  config:{lookback_hours:72,mail_lookback_days:7,horizon_hours:72,max_per_run:5}};
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});
  const errors=[],views=[],starts={};let stateDelay=0,detailCalls=0,settingsCalls=0,failSettings=false;
  try{
    const page=await browser.newPage();page.on('pageerror',error=>errors.push(error.message));
    await page.route(origin+'/**',async route=>{
      const url=new URL(route.request().url()),p=url.pathname;
      const json=value=>route.fulfill({contentType:'application/json',body:JSON.stringify(value)});
      if(p==='/api/inspection/sources')return json({sources:[],connections:[],connectors:[],parser_names:{}});
      if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/settings'){
        settingsCalls++;const body=route.request().postDataJSON();await sleep(350);
        if(failSettings){failSettings=false;return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'模拟保存失败'})});}
        state.settings={...state.settings,...body};return json({settings:state.settings});
      }
      if(p==='/api/state'){views.push(url.searchParams.get('view'));await sleep(stateDelay);return json(state);}
      if(p==='/api/location')return json({enabled:false,fix:{},computer:{enabled:false,fix:{}}});
      if(p==='/api/agents')return json({agents:[]});
      if(p==='/api/links')return json({checks:[]});
      if(p==='/api/fish/state'){starts.state=Date.now();await sleep(800);return json({memory:{name:'小鱼',user_name:'你'},events:[],preferences:{},pet:{ready:true}});}
      if(p==='/api/fish/history'){starts.history=Date.now();return json({messages:[{role:'user',content:'历史可以独立显示'}]});}
      if(p==='/api/auto/demo'){detailCalls++;return json({task,turns:[{id:'turn',round:1,status:'completed',started_at:'2026-11-07T10:00:00+08:00',result:'只有点开详情才下载的完整产物',model_attempts:[]}]});}
      if(p==='/api/timeline')return json({events:[],total:0});
      if(p==='/api/activity')return json({records:[],total:0});
      const file=path.join(staticRoot,p==='/'||p==='/fish'?'index.html':p.slice(1));
      if(fs.existsSync(file)&&fs.statSync(file).isFile()){
        let body=fs.readFileSync(file);if(file.endsWith('.html'))body=Buffer.from(body.toString().replaceAll('{{TOKEN}}','demo'));
        return route.fulfill({contentType:{'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'}[path.extname(file)]||'application/octet-stream',body});
      }
      throw Error('Unexpected request '+url.href);
    });
    await page.goto(origin+'/fish');
    await page.getByText('历史可以独立显示',{exact:true}).waitFor();
    assert(Math.abs(starts.history-starts.state)<300,'history should not wait for pet health');
    await page.waitForFunction(()=>document.querySelector('#connection').textContent==='已连接');
    const initial=views.length;await sleep(5300);
    assert.equal(views.length,initial,'fish view must not poll unrelated workbench state');
    await page.locator('.nav[data-section=items]').click();await page.locator('.section-link[data-view=inspection]').click();
    await page.waitForFunction(()=>document.querySelector('#scan-config-form [name=times]')?.value==='09:00, 14:00, 20:00');
    await page.locator('.nav[data-section=tasks]').click();await page.locator('.section-link[data-view=auto]').click();
    await page.locator('#auto-body [data-auto-detail]').first().waitFor();
    assert.equal(detailCalls,0);
    await page.locator('#auto-body [data-auto-detail]').first().click();
    await page.getByText('只有点开详情才下载的完整产物',{exact:true}).waitFor();
    assert.equal(detailCalls,1);await page.keyboard.press('Escape');
    stateDelay=300;
    const workRequest=page.waitForRequest(request=>new URL(request.url()).searchParams.get('view')==='work');
    await page.locator('.section-link[data-view=work]').click();
    await workRequest;
    const itemsResponse=page.waitForResponse(response=>new URL(response.url()).searchParams.get('view')==='items');
    await page.locator('.nav[data-section=items]').click();
    await page.locator('.section-link[data-view=items]').click();
    await itemsResponse;
    await page.locator('#items .record-title').filter({hasText:'演示事项'}).waitFor();
    assert(views.includes('work')&&views.at(-1)==='items');
    await page.evaluate(()=>window.Workbench.show('settings'));
    const budget=page.locator('#settings-form [name=budget_usd]'),save=page.locator('#save-settings');
    await budget.fill('4');await save.click();await page.waitForFunction(()=>document.querySelector('#save-settings').getAttribute('aria-busy')==='true');
    await budget.fill('5');await page.waitForFunction(()=>document.querySelector('#save-settings').getAttribute('aria-busy')==='false');
    await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname==='/api/state'),page.locator('#refresh').click()]);
    await page.waitForFunction(()=>!document.querySelector('#refresh').disabled);
    assert.equal(await budget.inputValue(),'5','editing during save must preserve the newer draft');
    assert((await page.locator('#settings-save-state').innerText()).includes('未保存'));
    await save.click();await page.waitForFunction(()=>document.querySelector('#settings-save-state').textContent==='设置已同步');
    assert.equal(state.settings.budget_usd,5);
    failSettings=true;await budget.fill('6');await save.click();await page.waitForFunction(()=>document.querySelector('#save-settings').getAttribute('aria-busy')==='false');
    assert.equal(await budget.inputValue(),'6');assert.equal(await save.isDisabled(),false);assert.equal(settingsCalls,3);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({settingsDraftDuringSave:true,saveFailureRecovery:true,parallelFishReads:true,noHiddenStatePolling:true,settingsTimes:true,lazyAutoDetails:true,rapidNavigation:true,pageErrors:errors,realRequests:0}));
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
