/* All APIs are intercepted. No production database, model, or delivery is used. */
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const fs=require('fs'),path=require('path'),assert=require('assert');
const origin='http://127.0.0.1:9876',root=path.resolve(__dirname,'../static');
const after=hours=>new Date(Date.now()+hours*3600000).toISOString();
const local=value=>new Date(new Date(value).getTime()+8*3600000).toISOString().slice(0,16);
const task={id:'research-fixture',title:'笔试资料准备',task_kind:'research',cwd:'F:\\fixture',status:'running',rounds:0,max_rounds:5,batch_start_round:0,
 model:'fixture-model',budget_usd:3,interval_seconds:5,judge_enabled:1,judge_model:'fixture-model',judge_state:'idle',judge_next_prompt:'',last_result:'',
 prompt:'综合用户指定资料',continuation:'继续整理',research_start_at:after(1),next_at:after(1),research_deliver_at:after(3),research_deadline:after(24)};
const state={settings:{enabled:true,model:'fixture-model',fallback_enabled:false,fallback_models:[],budget_usd:3},items:[],reminders:[],runs:[],work_tasks:[],notifications:[],sync_jobs:[],auto:{tasks:[task],turns:[]},research_tasks:[task],
 task_view:{definitions:[],executions:[],execution_count:0},task_schedules:[],model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'},database:'isolated-fixture'};
const question={id:'login-question',state:'open',question:'网站登录已失效，请在原浏览器登录后回复。',options:[],feishu_delivery:{status:'sent'}};
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH,ignoreDefaultArgs:['--disable-dev-shm-usage'],args:['--no-sandbox','--no-zygote','--disable-gpu','--disk-cache-size=1']});
 try{
  const page=await browser.newPage(),errors=[],posts=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   if(url.origin!==origin)return route.fulfill({status:404,body:''});
   if(p==='/api/state')return json(state);
   if(p==='/api/notifications')return json({notifications:[]});
   if(p==='/api/links')return json({checks:[]});
   if(p==='/api/location')return json({enabled:false,fix:{},computer:{enabled:false,fix:{}}});
   if(p==='/api/agents')return json({agents:[]});
   if(p==='/api/manager/credits')return json({status:'unavailable',realms:{}});
   if(p==='/api/auto/'+task.id)return json({task,turns:[],reviews:[],questions:task.status==='waiting_user'?[question]:[]});
   if(req.method()==='POST'){
    const data=req.postDataJSON();posts.push({path:p,data});
    if(p==='/api/research/create')return json({task:{...task,id:'created'}});
    if(p==='/api/auto/answer'){task.status='running';task.judge_state='pending';question.state='answered';return json({content:[{type:'text',text:'回答已保存'}]});}
   }
   if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
   const file=path.join(root,p==='/'?'index.html':p.slice(1));
   if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
   let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
   return route.fulfill({contentType:({'.js':'application/javascript','.css':'text/css','.html':'text/html','.svg':'image/svg+xml','.png':'image/png'})[path.extname(file)]||'text/plain',body});
  });
  for(const width of [1280,390]){
   await page.setViewportSize({width,height:900});
   await page.goto(origin+'/?view=work');
   await page.locator('#research-body').getByText(task.title,{exact:true}).waitFor();
   await page.locator('.page-head [data-new-task]').click();
   const form=page.locator('#task-form');
   await form.locator('[name=action]').selectOption('research');
   assert(await form.locator('[name=question]').isVisible());
   assert(!(await form.locator('[name=sources]').isVisible()));
   assert(!(await form.locator('[name=sources]').evaluate(e=>e.required)));
   await form.locator('[name=title]').fill('资料整理测试');
   await form.locator('[name=question]').fill('读取指定文件和官网，整理笔试要求');
   await form.locator('[name=research_sources]').fill('https://example.com\nF:\\fixture\\notes.md');
   await form.locator('[name=when]').selectOption('later');
   await form.locator('[name=execute_at]').fill(local(after(1)));
   await form.locator('[name=research_deliver_at]').fill(local(after(3)));
   await form.locator('[name=research_deadline]').fill(local(after(24)));
   await form.locator('[name=research_rounds]').fill('3');
   await form.locator('[name=research_budget]').fill('0.5');
   await form.locator('[name=research_judge_budget]').fill('0.2');
   await page.screenshot({path:'/tmp/research-form-'+width+'.png',fullPage:true});
   await page.locator('#create-task').click();
   await page.locator('#task-dialog').waitFor({state:'hidden'});
   const submitted=posts.filter(p=>p.path==='/api/research/create').at(-1).data;
   assert.equal(submitted.max_rounds,3);assert.equal(submitted.budget_usd,0.5);assert.equal(submitted.judge_budget_usd,0.2);
   assert.deepEqual(submitted.sources,['https://example.com','F:\\fixture\\notes.md']);
   assert(submitted.execute_at.endsWith('+08:00'));assert(!('action'in submitted));assert(!('notify'in submitted));
   await page.locator('.page-head [data-new-task]').click();
   assert.equal(await form.locator('[name=action]').inputValue(),'query');
   assert(await form.locator('[name=sources]').isVisible());
   assert(await form.locator('[name=sources]').evaluate(e=>e.required));
   await form.locator('[name=action]').selectOption('notify');
   assert(await form.locator('[name=text]').isVisible());
   assert(!(await form.locator('[name=question]').evaluate(e=>e.required)));
   await page.keyboard.press('Escape');
   assert(!(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)));
  }
  task.status='waiting_user';task.rounds=1;task.judge_state='waiting_user';task.judge_question_id=question.id;
  await page.locator('#refresh').click();
  await page.locator('#research-body [data-auto-detail]').click();
  await page.locator('#detail-title').getByText('资料查询进展',{exact:true}).waitFor();
  await page.locator('form[data-judge-answer] textarea').fill('已登录，请先验证后继续');
  await page.locator('form[data-judge-answer] button').click();
  await page.waitForFunction(()=>!document.querySelector('form[data-judge-answer]'));
  assert.equal(posts.find(p=>p.path==='/api/auto/answer').data.text,'已登录，请先验证后继续');
  assert.deepEqual(errors,[]);console.log('research UI: desktop/mobile form, legacy modes, schedule payload, login answer and layout passed');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
