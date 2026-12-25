(() => {
  const root=document.documentElement, get=id=>document.getElementById(id);
  const hero=document.querySelector('.loq-art'), wave=get('voiceWave');
  if(!hero || !wave) return;
  const mode=get('motionQuality'), note=document.querySelector('.motion-voice-note');
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const readings=Array(9).fill(0);
  let stale, online=false, stopped=false;
  try { mode.value=localStorage.getItem('patrik_quality')||'balanced'; }catch{}
  function refresh(){
    root.dataset.quality=reduced.matches || document.hidden || root.dataset.motion==='off'?'off':mode.value;
    hero.dataset.phase=stopped?'stopped':!online?'offline':!get('chatWorking').hidden?'thinking':wave.dataset.state;
  }
  mode.onchange=()=>{try{localStorage.setItem('patrik_quality',mode.value)}catch{} refresh()};
  const observer=new MutationObserver(refresh);
  for(const [node,attr] of [[root,'data-motion'],[wave,'data-state'],[get('chatWorking'),'hidden']])
    observer.observe(node,{attributes:true,attributeFilter:[attr]});
  reduced.addEventListener('change',refresh);
  document.addEventListener('visibilitychange',refresh);
  for(let i=0;i<4;i++) hero.append(document.createElement('i'));
  function level(value){
    readings.shift();
    readings.push(value===null?0:Math.min(1,Math.sqrt(value/6000)));
    if(value===null) readings.fill(0);
    [...wave.children].forEach((bar,i)=>bar.style.setProperty('--level',Math.max(.06,readings[i])));
    note.textContent=value===null?'Wake microphone · no recent sample':'Wake microphone · live input level';
  }
  window.patrikMotion=(type,data)=>{
    if(type==='mic_level' && Number.isFinite(data.rms) && data.rms>=0){
      clearTimeout(stale); level(data.rms); stale=setTimeout(()=>level(null),900);
    } else if(type==='telemetry'){
      online=true; stopped=!!data.emergency_stop.active;
      const p=data.performance;
      for(const [name,value] of [['CPU',p.cpu?.usage_pct],['RAM',p.memory?.ram_pct]]){
        const meter=get('live'+name);
        meter.querySelector('span').textContent=Number.isFinite(value)?Math.round(value)+'%':'Unavailable';
        meter.style.setProperty('--fill',Number.isFinite(value)?Math.min(100,Math.max(0,value))+'%':'0%');
      }
      refresh();
    } else if(type==='offline'){
      online=false; level(null);refresh();
      for(const meter of document.querySelectorAll('.pulseMeters div')){
        meter.querySelector('span').textContent='Offline';meter.style.setProperty('--fill','0%');
      }
    }
  };
  refresh(); level(null);
})();
