"""Add truthful context to original pet calls, using the existing model gateway."""
import json,urllib.error,uuid,time
if __package__:
 from .common import WORKBENCH,request
 from .context import settings,system_context
else:
 from common import WORKBENCH,request
 from context import settings,system_context
from core.reasoning import compose_system

class GatewayError(RuntimeError):pass

# 桌宠会在用户正文后追加“可选附一张表情包”的配图指令。原文以 [配图] 开头，
# 纯文字模型会误以为用户发了图片，回“只看到占位图”。转发前改写为明确的系统附注，
# 既保留表情包选择能力，又不让模型把指令当成用户输入。
MEME_INSTRUCTION='\n\n[配图]'
def rewrite_meme_instruction(content):
 if isinstance(content,str):
  at=content.find(MEME_INSTRUCTION)
  if at==-1:return content
  rest=content[at+len(MEME_INSTRUCTION):]
  line=rest.find('\n')
  rest=rest[line:] if line!=-1 else ''
  return (content[:at]+'\n\n[系统附注] 若合适，可在回复最后另起一行写 [图:名称] 附带一张表情包；'
          '这是你的可选动作，不是用户发来的图片，也不是用户发了图。可选清单：'+rest)
 if isinstance(content,list):
  return [{**block,'text':rewrite_meme_instruction(block.get('text',''))}
          if isinstance(block,dict) and block.get('type')=='text' else block for block in content]
 return content

def generate(body, tools=None, context=None, deadline_seconds=50, config=None, max_chars=35000):
 if not isinstance(body,dict) or not isinstance(body.get('messages'),list):raise ValueError('模型请求缺少 messages')
 config=config if config is not None else settings();chain=[config.get('model','cn:deepseek-v4.1-flash')]
 if config.get('fallback_enabled',True):chain+=config.get('fallback_models',[])
 chain=list(dict.fromkeys(chain))
 incoming=body.get('system','')
 if isinstance(incoming,list):incoming='\n'.join(b.get('text','') for b in incoming if isinstance(b,dict) and b.get('type')=='text')
 selected={k:v for k,v in body.items() if k in ('messages','temperature','stop_sequences')}
 selected['messages']=[{**m,'content':rewrite_meme_instruction(m.get('content'))}
                       for m in selected['messages'] if isinstance(m,dict)]
 selected.update(system=compose_system(incoming,system_context(include_workbench=False) if context is None else context,max_chars=max_chars),max_tokens=min(2048,max(128,int(body.get('max_tokens',1024)))),stream=False)
 if tools:selected['tools']=tools
 key=(WORKBENCH/'manager.key').read_text(encoding='utf-8-sig').strip()
 last='';deadline=time.monotonic()+min(50,max(1,deadline_seconds))
 for model in chain:
  if time.monotonic()>=deadline:break
  try:
   result=request('http://127.0.0.1:17864/v1/messages',selected|{'model':model},
                  {'x-api-key':key,'anthropic-version':'2023-06-01'},timeout=max(1,min(45,deadline-time.monotonic())))
   if result.get('type')=='error' or result.get('error'):
    raise GatewayError(str(result.get('error',{}).get('message','模型未能完成回复'))[:500])
   if not any(c.get('text','').strip() for c in result.get('content',[]) if c.get('type')=='text') and not (tools and any(c.get('type')=='tool_use' for c in result.get('content',[]))):raise GatewayError('模型没有返回文本')
   return result
  except urllib.error.HTTPError as exc:
   last='模型接口返回 '+str(exc.code)
   if exc.code not in (429,500,502,503,504):break
  except urllib.error.URLError:
   raise GatewayError('小鱼暂时联系不上本机模型网关（17864），请启动 WorkBuddy Manager 后重试') from None
  except GatewayError as exc:last=str(exc)
 raise GatewayError('小鱼这次没能得到模型回复：'+last)

def anthropic_stream(result):
 content=[c.get('text','') for c in result.get('content',[]) if c.get('type')=='text']
 identity=result.get('id') or 'msg_'+uuid.uuid4().hex
 usage=result.get('usage') or {}
 events=[('message_start',{'type':'message_start','message':{'id':identity,'type':'message','role':'assistant','model':result.get('model',''),'content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':usage.get('input_tokens',0),'output_tokens':0}}})]
 for i,text in enumerate(content):
  events += [('content_block_start',{'type':'content_block_start','index':i,'content_block':{'type':'text','text':''}}),('content_block_delta',{'type':'content_block_delta','index':i,'delta':{'type':'text_delta','text':text}}),('content_block_stop',{'type':'content_block_stop','index':i})]
 events += [('message_delta',{'type':'message_delta','delta':{'stop_reason':result.get('stop_reason') or 'end_turn','stop_sequence':None},'usage':{'output_tokens':usage.get('output_tokens',0)}}),('message_stop',{'type':'message_stop'})]
 return ''.join('event: '+name+'\ndata: '+json.dumps(data,ensure_ascii=False)+'\n\n' for name,data in events).encode()
