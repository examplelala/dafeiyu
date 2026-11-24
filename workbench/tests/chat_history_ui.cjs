/* Browser regression with intercepted data only. No real chat or task is sent. */
const {chromium}=require(process.argv[2] || process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const fs=require('fs'),path=require('path'),assert=require('assert');
const staticRoot=path.resolve(__dirname,'../static');
const output=path.resolve(__dirname,'../worker-state/history-ui');
fs.mkdirSync(output,{recursive:true});
const origin='http://127.0.0.1:9876';
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},
  items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],
  auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},
  model_policy:{options:[{id:'demo',label:'演示模型'}],cooldowns:[]},tunnel:{status:'disabled'},database:'演示数据'};
const ids={codex:'a'.repeat(64),fish:'c'.repeat(64),claude:'b'.repeat(64)};
const rows={codex:[
  {id:ids.codex,module:'codex',title:'一起核对面试安排',project:'dafeiyu',cwd:'/mnt/f/dafeiyu',actors:['白龙'],environments:['wsl'],model:'demo',provider:'demo',preview:'安排已经核对，接下来准备面试材料。',message_count:83,updated_at:'2026-11-06T20:00:00+08:00'},
  {id:ids.fish,module:'codex',title:'和小鱼的对话',project:'dafeiyu',cwd:'F:\\dafeiyu',actors:['小鱼'],environments:['windows'],message_count:2,updated_at:'2026-11-06T19:00:00+08:00'}],
  claude:[{id:ids.claude,module:'claude',title:'论文实验讨论',project:'paper',cwd:'F:\\paper',actors:['大小姐'],environments:['windows'],model:'demo',provider:'demo',message_count:3,updated_at:'2026-11-06T18:00:00+08:00'}]};
for(let i=0;i<22;i++) rows.codex.push({...rows.codex[0],id:String(i+10).padStart(64,'0'),
  title:'项目讨论 '+(i+1)+'：'+('核对材料和项目进展，确认下一步安排。'.repeat(8)),
  preview:'这段记录保留了讨论的进展和下一步安排。',updated_at:'2026-10-01T10:00:00+08:00'});
let extraRecords=0,rowLimit=100;
const status={indexing:false,updated_at:'2026-11-06T21:00:00+08:00',error:'',coverage_note:'演示：仅整理已接入的本机会话。',
  sources:[{label:'Codex',environment:'wsl',state:'ready',files:2,path:'/home/example/.codex/sessions'},
    {label:'Windows',environment:'windows',state:'ready',files:1,path:'C:\\Users\\example\\.codex\\sessions'}]};
(async()=>{
  const browser=await chromium.launch({executablePath:process.argv[3] || process.env.CHROME_PATH,headless:true,args:['--no-sandbox']});
  const errors=[],unexpected=[];let detailRequests=0;
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  await context.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());
    if(url.origin!==origin){unexpected.push(url.href);return route.abort();}
    if(request.method()!=='GET'){unexpected.push(request.method()+' '+url.pathname);return route.abort();}
    const send=value=>route.fulfill({contentType:'application/json',body:JSON.stringify(value)});
    if(url.pathname==='/api/inspection/sources')return send({sources:[],connections:[],connectors:[],parser_names:{}});
    if(url.pathname==='/api/state')return send(state);
    if(url.pathname==='/api/agents')return send({agents:[]});
    if(url.pathname==='/api/links')return send({checks:[]});
    if(url.pathname==='/api/timeline')return send({events:[],total:0});
    if(url.pathname==='/api/activity')return send({records:[],total:0});
    if(url.pathname==='/api/fish/state')return send({memory:{name:'小鱼',user_name:'你'},events:[],preferences:{},pet:{ready:true}});
    if(url.pathname==='/api/fish/history')return send({messages:[]});
    if(url.pathname.startsWith('/api/history/')){
      const parts=url.pathname.split('/'),module=parts[3],id=parts[5];
      if(id){
        detailRequests++;
        const row=rows[module].find(r=>r.id===id);
        const older=Number(url.searchParams.get('offset')||0)>0;
        const messages=older?[{event_id:'old',role:'user',kind:'text',text:'更早的讨论，先确认材料。',at:'2026-11-06T10:00:00+08:00'}]:[
          {event_id:'user',role:'user',kind:'text',text:'帮我核对下周的面试安排，并列出需要提前准备的材料。',at:'2026-11-06T20:00:00+08:00'},
          {event_id:'progress',role:'assistant',kind:'text',text:'我先核对通知中的时间和材料要求。',at:'2026-11-06T20:00:01+08:00'},
          {event_id:'call',role:'assistant',kind:'tool_call',name:'查看通知',text:'{}',at:'2026-11-06T20:00:01+08:00'},
          {event_id:'tool',role:'tool',kind:'tool_result',name:'工具结果',text:'已核对记录。',at:'2026-11-06T20:00:01+08:00'},
          {event_id:'assistant',role:'assistant',kind:'text',text:'**已经核对好了。**\n\n下周的面试安排已经整理好。建议提前确认以下几项：\n\n- 核对通知中的时间、地点和联系方式。\n- 准备个人简历、身份证件和项目介绍。\n- 如果是线上面试，提前测试麦克风和网络。\n\n### 准备材料\n\n'+('先把最熟悉的项目整理成一段清楚的介绍，再准备能说明个人贡献的细节。\n\n'.repeat(40))+'[危险链接](javascript:window.historyInjected=1)<script>window.historyInjected=1</script>',at:'2026-11-06T20:00:02+08:00'}];
        return send({...row,...status,messages,has_older:!older,older_offset:older?4:3,
          locations:[{environment:row.environments[0],label:row.actors[0],path:'/example/transcript.jsonl'}]});
      }
      const q=url.searchParams.get('q')||'',env=url.searchParams.get('environment')||'all',actor=url.searchParams.get('actor')||'all',project=url.searchParams.get('project')||'all';
      const matches=rows[module].slice(0,rowLimit).filter(r=>(!q||r.title.includes(q))&&(env==='all'||r.environments.includes(env))&&(actor==='all'||r.actors.includes(actor))&&(project==='all'||r.project===project));
      const offset=Number(url.searchParams.get('offset')||0),limit=Number(url.searchParams.get('limit')||50),page=matches.slice(offset,offset+limit);
      return send({...status,module,sessions:page.map(r=>({...r,message_count:r.message_count+extraRecords})),total:matches.length,has_more:offset+page.length<matches.length,
        actors:[...new Set(rows[module].flatMap(r=>r.actors))],projects:[...new Set(rows[module].map(r=>r.project))]});
    }
    const file=path.join(staticRoot,url.pathname==='/'?'index.html':url.pathname.slice(1));
    if(fs.existsSync(file)&&fs.statSync(file).isFile()){
      let body=fs.readFileSync(file);if(file.endsWith('.html'))body=Buffer.from(body.toString().replaceAll('{{TOKEN}}','demo-token'));
      const ext=path.extname(file),contentType={'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'}[ext]||'text/plain';
      return route.fulfill({contentType,body});
    }
    unexpected.push(url.pathname);return route.fulfill({status:404,body:'not found'});
  });
  try{
    const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
    const list=()=>page.locator('#codex .history-session-pane');
    const reader=()=>page.locator('#codex .history-reader');
    async function checkFit(module){
      await page.waitForTimeout(400);
      const fit=await page.locator('#'+module).evaluate(root=>{
        const list=root.querySelector('.history-session-list'),bounds=list.getBoundingClientRect();
        const rows=[...list.querySelectorAll('.history-session')];
        const pager=root.querySelector('.history-pagination').getBoundingClientRect();
        return {count:rows.length,capacity:Math.max(1,Math.floor(list.clientHeight/parseFloat(getComputedStyle(list).getPropertyValue('--history-row-height')))),
          fullRows:rows.every(row=>row.getBoundingClientRect().top>=bounds.top-1&&row.getBoundingClientRect().bottom<=bounds.bottom+1),
          pagerVisible:pager.top>=-1&&pager.bottom<=innerHeight+1,pagerTop:pager.top,pagerBottom:pager.bottom,viewport:innerHeight,scrollY,
          documentFits:document.documentElement.scrollWidth<=innerWidth};
      });
      assert(fit.count<=fit.capacity,JSON.stringify(fit));
      assert(fit.fullRows,JSON.stringify(fit));assert(fit.pagerVisible,JSON.stringify(fit));assert(fit.documentFits,JSON.stringify(fit));
      return fit.count;
    }
    await page.goto(origin+'/?view=codex');
    await page.locator('#codex .history-session').first().waitFor();
    assert((await page.locator('#page-title').innerText()).includes('Codex'));
    assert(await list().isVisible());assert(!(await reader().isVisible()));
    assert.equal(detailRequests,0,'list must not fetch a conversation automatically');
    assert((await page.locator('#codex .history-session').first().innerText()).includes('WSL'));
    const initialCount=await page.locator('#codex .history-session').count();
    assert(initialCount>1&&initialCount<rows.codex.length);
    assert(await page.locator('#codex .history-page-prev').isDisabled());
    const handle=page.locator('#nav-resize');
    const initialNavWidth=await page.locator('#navigation').evaluate(n=>n.getBoundingClientRect().width);
    assert.equal(initialNavWidth,224);
    const grip=await handle.boundingBox();
    await page.mouse.move(grip.x+grip.width/2,200);await page.mouse.down();
    await page.mouse.move(310,200,{steps:8});await page.mouse.up();
    assert.equal(await page.locator('#navigation').evaluate(n=>Math.round(n.getBoundingClientRect().width)),310);
    assert.equal(await page.locator('main').evaluate(n=>Math.round(n.getBoundingClientRect().left)),310);
    await page.reload();await page.locator('#codex .history-session').first().waitFor();
    assert.equal(await page.locator('#navigation').evaluate(n=>Math.round(n.getBoundingClientRect().width)),310);
    await handle.focus();await page.keyboard.press('ArrowLeft');assert.equal(await handle.getAttribute('aria-valuenow'),'294');
    await page.keyboard.press('Home');assert.equal(await handle.getAttribute('aria-valuenow'),'184');
    await page.keyboard.press('End');assert.equal(await handle.getAttribute('aria-valuenow'),'360');
    await handle.dblclick();assert.equal(await handle.getAttribute('aria-valuenow'),'224');
    await page.locator('#nav-close').click();
    assert(await page.locator('#navigation').evaluate(n=>n.inert));
    assert.equal(await page.locator('main').evaluate(n=>n.getBoundingClientRect().left),0);
    assert(!(await handle.isVisible()));
    await page.reload();await page.locator('#codex .history-session').first().waitFor();
    assert(await page.locator('#navigation').evaluate(n=>n.inert));
    await page.setViewportSize({width:390,height:844});
    await page.locator('#menu-toggle').click();
    assert(await page.locator('main').evaluate(n=>n.inert));
    await page.locator('#nav-close').click();
    assert(!(await page.locator('main').evaluate(n=>n.inert)));
    await page.setViewportSize({width:1440,height:1000});
    assert.equal(await page.locator('#menu-toggle').getAttribute('aria-expanded'),'false');
    await page.locator('#menu-toggle').click();
    assert.equal(await page.locator('#menu-toggle').getAttribute('aria-expanded'),'true');
    const search=page.locator('#codex .history-search input');
    await search.fill('8765');
    const focusStyle=await search.evaluate(n=>{
      const field=getComputedStyle(n),wrapper=getComputedStyle(n.parentElement),a=n.getBoundingClientRect(),b=n.parentElement.getBoundingClientRect();
      return {outline:field.outlineStyle,shadow:field.boxShadow,border:field.borderWidth,wrapperShadow:wrapper.boxShadow,inside:a.left>=b.left&&a.right<=b.right&&a.top>=b.top&&a.bottom<=b.bottom};
    });
    assert.equal(focusStyle.outline,'none');assert.equal(focusStyle.shadow,'none');assert.equal(focusStyle.border,'0px');assert.notEqual(focusStyle.wrapperShadow,'none');assert(focusStyle.inside);
    await page.screenshot({path:path.join(output,'codex-search-desktop.png'),fullPage:true,animations:'disabled'});
    await search.fill('');await checkFit('codex');await page.locator('#codex .history-session').first().waitFor();
    await page.waitForFunction(()=>!document.querySelector('#codex .history-refresh').disabled);
    await page.locator('#codex .history-page-next').click();
    await page.waitForFunction(id=>document.querySelector('#codex .history-session')?.dataset.session!==id,ids.codex);
    assert((await page.locator('#codex .history-page-number').innerText()).startsWith('2 /'));
    await page.locator('#codex .history-page-prev').click();
    await page.waitForFunction(id=>document.querySelector('#codex .history-session')?.dataset.session===id,ids.codex);
    await checkFit('codex');
    await page.screenshot({path:path.join(output,'codex-list-desktop.png'),fullPage:true,animations:'disabled'});
    await page.locator('#codex .history-session').first().click();
    await page.locator('#codex .history-reader-head').waitFor();
    assert(!(await list().isVisible()));assert(await reader().isVisible());
    assert(!(await page.locator('#codex .history-toolbar').isVisible()));
    assert(await page.locator('#codex .history-process').count()===1);
    assert(!(await page.locator('#codex .history-process').evaluate(n=>n.open)));
    assert(!(await page.locator('#codex [data-event=progress]').isVisible()));
    assert(await page.locator('#codex [data-event=assistant]').isVisible());
    await page.locator('#codex .history-process > summary').click();
    await page.locator('#codex .history-tool > summary').first().click();
    assert(await page.locator('#codex [data-event=progress]').isVisible());
    await page.locator('#codex [data-event=assistant] .history-expand').click();
    await page.locator('#codex .history-older').click();
    await page.waitForFunction(()=>document.querySelector('#codex .history-transcript').textContent.includes('更早的讨论'));
    assert(await page.locator('#codex .history-process').evaluate(n=>n.open));
    assert(await page.locator('#codex [data-event=assistant] .history-body-clip').evaluate(n=>n.classList.contains('expanded')));
    await page.locator('#codex .history-transcript').evaluate(n=>n.scrollTop=120);
    const readingTop=await page.locator('#codex .history-transcript').evaluate(n=>n.scrollTop);
    extraRecords=1;
    await page.evaluate(()=>document.dispatchEvent(new CustomEvent('workbench:view',{detail:{view:'codex'}})));
    await page.locator('#codex .history-new-messages').waitFor();
    assert(await page.locator('#codex .history-process').evaluate(n=>n.open));
    assert(await page.locator('#codex [data-event=assistant] .history-body-clip').evaluate(n=>n.classList.contains('expanded')));
    assert(Math.abs(await page.locator('#codex .history-transcript').evaluate(n=>n.scrollTop)-readingTop)<2);
    assert(await page.locator('#codex .history-message.assistant strong').count()===1);
    assert(await page.evaluate(()=>window.historyInjected)===undefined);
    assert(await page.locator('#codex .history-message.assistant [href^="javascript:"]').count()===0);
    await page.locator('#codex .history-process > summary').click();
    await page.locator('#codex [data-event=assistant] .history-expand').click();
    await page.locator('#codex .history-latest').click();
    await page.screenshot({path:path.join(output,'codex-desktop.png'),fullPage:true,animations:'disabled'});
    await page.locator('#codex .history-back').click();
    await page.waitForURL(origin+'/?view=codex');
    assert(await list().isVisible());assert(!(await reader().isVisible()));
    await page.goForward();
    await page.waitForFunction(()=>document.querySelector('#codex').classList.contains('history-reading'));
    assert(!(await list().isVisible()));
    await page.goBack();
    await page.waitForFunction(()=>!document.querySelector('#codex').classList.contains('history-reading'));
    await page.locator('#codex .history-filter-toggle').click();
    await page.locator('#codex [name="environment"]').selectOption('windows');
    await page.waitForFunction(()=>document.querySelectorAll('#codex .history-session').length===1&&document.querySelector('#codex .history-session').textContent.includes('小鱼'));
    await page.locator('#codex [name="environment"]').selectOption('all');
    await page.locator('#codex [name="q"]').fill('不存在的话题');
    await page.locator('#codex .history-list-empty').waitFor();
    await page.locator('#codex [name="q"]').fill('面试');
    await page.waitForFunction(()=>document.querySelector('#codex .history-session')?.textContent.includes('面试'));
    await page.locator('#history-source').selectOption('claude');
    await page.locator('#claude .history-session').first().waitFor();
    assert(!(await page.locator('#claude .history-reader').isVisible()));
    assert((await page.locator('#claude .history-session').innerText()).includes('Windows'));
    await page.locator('#claude .history-session').click();
    await page.locator('#claude .history-reader-head').waitFor();
    assert(!(await page.locator('#claude .history-session-pane').isVisible()));
    assert((await page.locator('#claude .history-reader-tags').innerText()).includes('paper'));
    await page.goto(origin+'/?view=codex&conversation='+ids.fish);
    await page.waitForFunction(()=>document.querySelector('#codex .history-reader-tags')?.textContent.includes('小鱼'));
    assert(!(await list().isVisible()));
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert(await page.locator('#codex .history-back').isVisible());
    await page.screenshot({path:path.join(output,'codex-mobile.png'),fullPage:true,animations:'disabled'});
    await page.locator('#codex .history-back').click();
    assert(await list().isVisible());assert(!(await reader().isVisible()));
    await checkFit('codex');
    await page.screenshot({path:path.join(output,'codex-list-mobile.png'),fullPage:true,animations:'disabled'});
    await page.locator('#codex .history-session').first().click();
    await page.locator('#codex .history-reader-head').waitFor();
    assert(!(await list().isVisible()));
    await page.goto(origin+'/?view=claude');
    await page.locator('#claude .history-session').first().waitFor();
    assert(!(await page.locator('#claude .history-reader').isVisible()));
    await page.goto(origin+'/?view=codex');
    await page.locator('#codex .history-session').first().waitFor();
    const mobileCount=await checkFit('codex');
    await page.setViewportSize({width:1440,height:1100});
    await page.waitForFunction(n=>document.querySelectorAll('#codex .history-session').length>n,mobileCount);
    const tallCount=await checkFit('codex');
    await page.setViewportSize({width:1440,height:600});
    await page.waitForFunction(n=>document.querySelectorAll('#codex .history-session').length<n,tallCount);
    await checkFit('codex');
    await page.locator('#codex .history-filter-toggle').click();
    await checkFit('codex');
    await page.setViewportSize({width:390,height:667});
    await checkFit('codex');
    await page.locator('#codex .history-filter-toggle').click();
    await page.setViewportSize({width:1440,height:1000});
    await checkFit('codex');
    await page.locator('#codex .history-page-next').click();
    await page.waitForFunction(()=>document.querySelector('#codex .history-page-number').textContent.startsWith('2 /'));
    const retainedId=await page.locator('#codex .history-session').first().getAttribute('data-session');
    await page.locator('#codex .history-session').first().click();
    await page.locator('#codex .history-reader-head').waitFor();
    await page.locator('#codex .history-back').click();
    await page.waitForURL(origin+'/?view=codex');
    await checkFit('codex');
    assert.equal(await page.locator('#codex .history-session').first().getAttribute('data-session'),retainedId);
    await page.locator('#codex .history-filter-toggle').click();
    await page.locator('#codex [name=environment]').selectOption('windows');
    await page.waitForFunction(()=>document.querySelector('#codex .history-page-number').textContent==='1 / 1');
    assert.equal(await page.locator('#codex .history-session').first().getAttribute('data-session'),ids.fish);
    await page.locator('#codex .history-clear').click();
    await page.waitForFunction(()=>document.querySelector('#codex .history-page-number').textContent.startsWith('1 /')&&!document.querySelector('#codex .history-page-next').disabled);
    await page.locator('#codex .history-filter-toggle').click();
    await checkFit('codex');
    while(!(await page.locator('#codex .history-page-next').isDisabled())){
      const prior=await page.locator('#codex .history-page-number').innerText();
      await page.locator('#codex .history-page-next').click();
      await page.waitForFunction(prior=>document.querySelector('#codex .history-page-number').textContent!==prior,prior);
      await page.waitForFunction(()=>!document.querySelector('#codex .history-refresh').disabled);
    }
    await checkFit('codex');
    rowLimit=1;
    await page.locator('#codex .history-refresh').click();
    await page.waitForFunction(()=>document.querySelector('#codex .history-page-number').textContent==='1 / 1');
    assert.equal(await page.locator('#codex .history-session').count(),1);
    assert(await page.locator('#codex .history-page-next').isDisabled());
    for(const viewport of [{width:1440,height:1000},{width:1024,height:768},{width:390,height:844}]){
      await page.setViewportSize(viewport);
      for(const view of ['overview','items','timeline','work','auto','activity','inspection','settings','codex','claude','fish']){
        await page.evaluate(view=>window.Workbench.show(view),view);
        await page.waitForTimeout(80);
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),view+' horizontal overflow at '+viewport.width);
        if(view!=='fish')assert.equal(await page.locator('#page-title').evaluate(n=>getComputedStyle(n).fontSize),viewport.width<=760?'22px':'24px');
        const sharedPanel=page.locator('#'+view+' .panel').first();
        if(await sharedPanel.count())assert.equal(await sharedPanel.evaluate(n=>getComputedStyle(n).borderRadius),'14px',view+' panel radius at '+viewport.width);
      }
    }
    assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
    console.log(JSON.stringify({sidebarDrag:true,sidebarKeyboardResize:true,sidebarPreferencesPersist:true,sidebarCollapseAndReopen:true,singleSearchFocusRing:true,allPagesConsistent:true,listFirst:true,noEagerDetailFetch:true,separateReader:true,browserBackForward:true,
      environmentAndProject:true,search:true,sessionPagination:true,responsivePageSize:true,completeRows:true,fixedPager:true,pagePreservedOnReturn:true,shrinkingResults:true,transcriptPagination:true,markdown:true,
      contentSafety:true,deepLink:true,mobileLayout:true,turnGrouping:true,expandableBodies:true,backgroundRefreshPreservesReading:true,realRequests:0}));
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
