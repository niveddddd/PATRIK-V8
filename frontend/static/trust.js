(()=>{
 const get=id=>document.getElementById(id);
 const host=get('trustHost'), info=get('trustStatus'), code=get('trustCode');
 const start=get('trustEnable'), revoke=get('trustRevoke');
 let expires=0;
 const clear=()=>{code.hidden=true;code.textContent='';expires=0;};
 const post=(action,data={})=>api('/api/v2/phone/'+action,{method:'POST',body:JSON.stringify(data)});
 window.refreshTrustedPhone=async()=>{
   try {
     const s=await api('/api/v2/phone/status');
     const previous=host.value;
     host.replaceChildren(...s.addresses.map(ip=>new Option(ip,ip)));
     if(s.addresses.includes(previous))host.value=previous;
     start.disabled=s.trusted||s.stopped||!host.value;
     revoke.disabled=!s.listening&&!s.trusted;
     if(s.trusted || expires<Date.now() || !s.listening)clear();
     info.textContent=s.stopped?'Emergency stop active':s.trusted?
       (s.active?'Connected':s.listening?'Trusted · ready to reconnect':'Offline · check the laptop address')+' · '+s.host+' · expires '+new Date(s.expires*1000).toLocaleDateString()
       :!host.value?'Connect to private Wi-Fi':s.listening?'Pairing is open for three minutes':'No phone paired';
   }catch(e){info.textContent=e.message;}
 };
 start.onclick=async()=>{
    start.disabled=true;
    try{
      const s=await post('enable',{host:host.value});
      expires=Date.now()+180000;
      code.hidden=false;
      code.textContent='Laptop address '+s.host+' · Security number '+s.fingerprint+' · One-time code '+s.code+'. In PATRIK Mobile select Pair without QR. Check that the security numbers match before continuing.';
      await window.refreshTrustedPhone();
    }catch(e){info.textContent=e.message;start.disabled=false}
 };
 revoke.onclick=async()=>{
    try{await post('revoke');clear();await window.refreshTrustedPhone()}catch(e){info.textContent=e.message}
 };
 setInterval(()=>{
   if(document.hidden||!get('page-remote').getClientRects().length){clear();return}
   if(typeof CSRF!=='undefined'&&CSRF)window.refreshTrustedPhone();
 },4000);
})();
