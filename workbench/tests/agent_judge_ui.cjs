/* Intercept every request: verify judge settings, answers and task status without live IO. */
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const fs=require('fs'),path=require('path'),assert=require('assert');
const origin='http://127.0.0.1:9876',root=path.resolve(__dirname,'../static');
const task={id:'demo',title:'双角色任务',cwd:'F:\\fixture',status:'waiting_user',rounds:1,max_rounds:3,batch_start_round:0,
 model:'executor-model',budget_usd:3,interval_seconds:1,judge_enabled:1,judge_model:'judge-model',judge_state:'waiting_user',judge_question_id:'q1',judge_next_prompt:'',last_result:'本轮产物已交付',prompt:'原始目标',continuation:'继续推进'};
const question={id:'q1',state:'open',question:'选择保留格式还是修改格式？',options:['保留','修改'],recommendation:'建议保留',feishu_delivery:{status:'sent'}};
const reviews=[{id:'r1',state:'completed',decision:'ask_user',summary:'需要你确定交付格式。',model:'judge-model',started_at:'2026-11-08T10:00:00+08:00',next_prompt:''}];
const state={settings:{enabled:true,model:'executor-model',fallback_enabled:false,fallback_models:[],budget_usd:3},
 items:[],reminders:[],runs:[],work_tasks:[],notifications:[],sync_jobs:[],auto:{tasks:[task],turns:[]},
 task_view:{definitions:[],executions:[],execution_count:0},task_schedules:[],model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'},database:'临时演示数据'};
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});
 try{
  const page=await browser.newPage({viewport:{width:1280,height:1000}}),errors=[],posts=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route(origin+'/**',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/state')return json(state);
   if(p==='/api/fish/state')return json({memory:{name:'小鱼'},events:[],preferences:{},pet:{ready:true}});
   if(p==='/api/auto/demo')return json({task,turns:[],reviews,questions:[question]});
   if(req.method()==='POST'){
    const data=req.postDataJSON();posts.push({p,data});
    if(p==='/api/auto/answer'){
     question.state='answered';task.status='running';task.judge_state='pending';
     return json({content:[{type:'text',text:'回答已交给评判者。'}]});
    }
    if(p==='/api/auto/create')return json({task:{id:'created'}});
    if(p==='/api/auto/start')return json({task:{id:'created',status:'running'}});
   }
   if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
   const file=path.join(root,p==='/'?'index.html':p.slice(1));
   if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
   let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
   return route.fulfill({contentType:({'.js':'application/javascript','.css':'text/css','.html':'text/html','.svg':'image/svg+xml','.png':'image/png'})[path.extname(file)]||'text/plain',body});
  });
  await page.goto(origin+'/?view=auto&task=demo');
  await page.locator('#auto-body').getByText('等你回答',{exact:true}).waitFor();
  await page.locator('#detail-dialog[open]').waitFor();
  await page.locator('#detail-dialog').getByText('飞书问题卡片已发送',{exact:true}).waitFor();
  task.rounds=task.max_rounds;
  await page.locator('#detail-dialog [data-auto-detail="demo"]').click();
  await page.locator('#auto-body').getByText('轮次用完·等你决策',{exact:true}).waitFor();
  await page.locator('#detail-dialog').getByText('本批轮次已用完，回答不会自动增加执行轮数。',{exact:true}).waitFor();
  await page.locator('form[data-judge-answer="q1"] textarea').fill('选 B，只修改格式');
  await page.locator('form[data-judge-answer="q1"] button').click();
  await page.locator('#auto-body').getByText('评判者检查中',{exact:true}).waitFor();
  await page.waitForFunction(()=>!document.querySelector('form[data-judge-answer]'));
  const answer=posts.find(x=>x.p==='/api/auto/answer').data;
  assert.equal(answer.task_id,'demo');assert.equal(answer.question_id,'q1');assert.equal(answer.text,'选 B，只修改格式');assert.match(answer.request_key,/^[0-9a-f-]{36}$/);
  await page.keyboard.press('Escape');
  await page.locator('#page-new-auto').click();
  const form=page.locator('#auto-form');
  assert.equal(await form.locator('[name=judge_enabled]').isChecked(),true);
  assert.equal(await form.locator('[name=judge_model]').inputValue(),'executor-model');
  await form.locator('[name=title]').fill('新任务');await form.locator('[name=cwd]').fill('F:\\fixture');await form.locator('[name=prompt]').fill('交付报告');
  await form.locator('summary').filter({hasText:'评判者设置'}).click();
  await form.locator('[name=judge_model]').fill('review:independent');await form.locator('[name=judge_budget_usd]').fill('0.25');
  await form.locator('#create-auto').click();
  await page.waitForFunction(()=>!document.querySelector('#auto-dialog').open);
  const created=posts.find(x=>x.p==='/api/auto/create').data;
  assert.equal(created.judge_enabled,true);assert.equal(created.judge_model,'review:independent');assert.equal(created.judge_budget_usd,.25);
  await page.setViewportSize({width:375,height:850});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
  await page.goto(origin+'/?view=overview');
  // A task waiting for the user surfaces in 需要你处理, not as a table row.
  const waiting=page.locator('#attention-list .attention-row').first();await waiting.waitFor();
  assert.equal(await waiting.locator('[data-auto-detail]').isVisible(),true);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
  assert.deepEqual(errors,[]);
  console.log('Judge UI: waiting state, exact question answer, independent model settings and mobile layout passed.');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
