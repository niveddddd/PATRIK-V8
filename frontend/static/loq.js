function loqClock(){
 const d=new Date(),h=d.getHours();
 $('loqHello').textContent='Good '+(h<12?'morning':h<17?'afternoon':'evening')+'.';
 $('loqClock').textContent=d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
}
loqClock();setInterval(loqClock,30000);
$('loqAsk').onsubmit=e=>{
 e.preventDefault();const input=e.target.querySelector('input'),q=input.value.trim();
 if(!q||chatBusy||ESTOP_ACTIVE){notice('Enter a command when Patrik is ready.','warning');return}
 if(/^(what('?s| is) using (my )?(ram|memory)|show ram usage)[?!.]*$/i.test(q))loqRam(e.target.querySelector('button'));
 else studioCommand(q);
 input.value='';
};
async function loqRam(btn){
 if(ESTOP_ACTIVE)return;
 const box=$('loqResult');box.hidden=false;box.textContent='Measuring memory…';btn.disabled=true;
 try{
 const data=await api('/api/performance/processes');
 const totals=new Map();
 for(const p of data.processes||[]){
 if(Number.isFinite(+p.ram_mb)&&+p.ram_mb>0) totals.set(p.name,(totals.get(p.name)||0)+ +p.ram_mb);
 }
 const rows=[...totals].sort((a,b)=>b[1]-a[1]).slice(0,5);
 box.textContent=rows.length?'Highest memory use · grouped by app from the sampled processes':'No process readings returned.';
 for(const [name,mb] of rows){
 const row=document.createElement('p'),bar=document.createElement('meter');
 bar.max=rows[0][1];bar.value=mb;bar.setAttribute('aria-label',name);
 row.append(String(name),bar,Math.round(mb)+' MB');box.append(row);
 }
 if(rows.length)box.append('Save your work before closing unused apps. Shared memory can be counted more than once. ');
 const close=document.createElement('button');close.className='btn sm';close.textContent='Dismiss';close.onclick=()=>box.hidden=true;box.append(close);
 }catch(e){box.textContent=e.message}finally{btn.disabled=false}
}
function loqNext(msg,d){
 if(!d.ok||ESTOP_ACTIVE)return;
 const box=$('chatBox'),el=document.createElement('div');el.className='loq-next';
 function action(label,fn){const b=document.createElement('button');b.className='btn sm';b.textContent=label;b.onclick=fn;el.append(b)}
 if(/\b(camera|webcam)\b/i.test(msg)){
 const ev=d.results?.find(r=>r.output?.evidence?.camera_devices)?.output.evidence;
 const dev=ev?.camera_devices?.data;
 const devices=Array.isArray(dev)?dev:dev?[dev]:[];
 const state=ev?.camera_privacy?.data?.Value;
 el.textContent=state==='Deny'?'Windows reports camera access denied. Review Settings → Privacy & security → Camera.':
 devices.some(x=>x.Status==='OK')?'Windows detects the camera. Check the shutter, then test whether video reaches your browser.':
 'Check the privacy shutter and close other video apps before testing. Your camera stays off until you start it.';
 el.append(document.createElement('br'));action('Open Camera Doctor',()=>nav('camera'));action('Recheck device',()=>studioCommand('Check my camera'));
 }else if(/\b(ram|memory|slow|lagging)\b/i.test(msg)){
 action('Show memory by app',()=>{nav('studio');loqRam(document.querySelector('.loq-tools button'))});
 }else if(/\b(microphone|mic)\b/i.test(msg)){
 action('Open voice tests',()=>nav('voice'));
 }else return;
 box.append(el);box.scrollTop=box.scrollHeight;
}
async function loqCamera(){
 if(cameraBusy||!cameraAllowed())return;
 if(!cameraStream)await cameraStart();
 if(cameraStream&&cameraAllowed())await cameraLiveTest();
}
