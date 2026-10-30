'use strict';
(()=>{
 fetch('/api/fish/state').then(r=>r.ok?r.json():null).then(data=>{if(data?.memory?.name)window.FishName=data.memory.name;}).catch(()=>{});
 const params=new URLSearchParams(location.search),view=params.get('fish'),id=params.get('id');
 if(!view)return;
 let attempts=0;const timer=setInterval(()=>{if(++attempts>40){clearInterval(timer);return;}if(typeof state==='undefined'||!state)return;clearInterval(timer);history.replaceState(null,'',location.pathname);if(view==='execution'&&id){show('work');executionDetail(id);}else if(['items','work','auto'].includes(view))show(view);},250);
})();
