'use strict';
// These labels describe time only. They never infer whether the person finished a task.
const ReminderTime = (() => {
  const timestamp = value => value && Number.isFinite(Date.parse(value)) ? Date.parse(value) : null;
  function item(item, now = Date.now()) {
    const at = timestamp(item.deadline);
    return {at, phase:at === null ? 'undated' : at > now ? 'future' : 'elapsed',
      label:at === null ? '时间待明确' : at > now ? '未到时间' : '已到时间'};
  }
  function reminder(reminder, now = Date.now()) {
    const at=timestamp(reminder.notify_at);
    const valid=['scheduled','legacy'].includes(reminder.status);
    return {at,phase:!valid?'issue':at===null?'undated':at>now?'future':'elapsed',
      label:!valid?'安排异常':at===null?'时间待明确':at>now?'尚未到点':'已到提醒时间'};
  }
  function relative(value, now = Date.now()) {
    const at=timestamp(value);
    if(at===null)return '—';
    const delta=at-now,minutes=Math.max(1,Math.ceil(Math.abs(delta)/60000));
    const span=minutes<60?`${minutes}分钟`:minutes<1440?`${Math.floor(minutes/60)}小时${minutes%60>=10?minutes%60+'分':''}`:`${Math.floor(minutes/1440)}天${Math.floor(minutes%1440/60)?Math.floor(minutes%1440/60)+'小时':''}`;
    return delta>0?`还有 ${span}`:`已过 ${span}`;
  }
  function counts(items, now = Date.now()) {
    return items.reduce((out,entry)=>{out[item(entry,now).phase]++;return out;},{future:0,elapsed:0,undated:0});
  }
  return {timestamp,item,reminder,relative,counts};
})();
if(typeof module!=='undefined')module.exports=ReminderTime;
