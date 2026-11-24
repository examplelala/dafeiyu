/* Use the already installed browser runtime; all child suites intercept requests. */
const path=require('path'),{spawnSync}=require('child_process');
const runtime=process.env.PLAYWRIGHT_MODULE||path.join(path.dirname(process.execPath),'node_modules','playwright-core');
const env={...process.env,PLAYWRIGHT_MODULE:runtime,CHROME_PATH:process.env.CHROME_PATH||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'};
for(const name of ['loading_ui.cjs','ui_polish.cjs','chat_history_ui.cjs','agent_chat_ui.cjs','navigation_ui.cjs']){
  const result=spawnSync(process.execPath,[path.join(__dirname,name)],{env,stdio:'inherit',timeout:120000});
  if(result.error)throw result.error;
  if(result.status!==0)process.exit(result.status||1);
}
