'use strict';

// Only contexts created by this service are reachable here. There is no
// process-name scan, user-profile lookup or global Chrome termination.
class BrowserLifecycle {
  constructor(contexts, { idleMs = 15000, isBusy = () => false } = {}) {
    if (!Number.isInteger(idleMs) || idleMs < 10) throw new Error('Invalid browser idle timeout');
    this.contexts = contexts;
    this.idleMs = idleMs;
    this.isBusy = isBusy;
    this.states = new Map();
  }
  state(platform) {
    if (!this.states.has(platform)) this.states.set(platform, { active:0, timer:null, closing:null });
    return this.states.get(platform);
  }
  async use(platform, fn) {
    const s=this.state(platform);
    clearTimeout(s.timer);
    s.active++;
    try {
      if (s.closing) await s.closing;
      return await fn();
    } finally {
      s.active--;
      this.schedule(platform);
    }
  }
  schedule(platform) {
    const s=this.state(platform);
    clearTimeout(s.timer);
    if (s.active || !this.contexts[platform]) return;
    s.timer=setTimeout(async()=>{
      const result=await this.close(platform);
      if (result.busy || result.error) this.schedule(platform);
    },this.idleMs);
    s.timer.unref?.();
  }
  async close(platform) {
    const s=this.state(platform);
    if (s.active || this.isBusy(platform)) return {platform,busy:true,closed:false};
    if (s.closing) return s.closing;
    clearTimeout(s.timer);
    const ctx=this.contexts[platform];
    if (!ctx) return {platform,closed:false,already_closed:true};
    this.contexts[platform]=null;
    s.closing=Promise.resolve().then(()=>ctx.close()).then(
      ()=>({platform,closed:true}),
      ()=>{
        // Retain ownership when closing failed so it can be retried safely.
        if (!this.contexts[platform]) this.contexts[platform]=ctx;
        return {platform,closed:false,error:'browser_close_failed'};
      }
    ).finally(()=>{s.closing=null;if(this.contexts[platform])this.schedule(platform);});
    return s.closing;
  }
  summary() {
    return Object.keys(this.contexts).map(platform=>({platform,
      open:!!this.contexts[platform], active:this.state(platform).active,
      closing:!!this.state(platform).closing, idle_timeout_ms:this.idleMs}));
  }
}
module.exports={BrowserLifecycle};
