(async()=>{
 const button=document.getElementById('googleLogin'), hint=document.getElementById('googleStatus');
 const base='/api/v2/auth/google/', link=!!document.getElementById('googlePassword');
 if(!button)return;
 if(location.hostname!=='localhost'){hint.textContent='Open PATRIK at localhost for Google sign-in.';return;}
 try {
   const r=await fetch(base+'status',{cache:'no-store'});
   if(!r.ok)throw Error();
   const state=await r.json();
   if(!state.configured){hint.textContent='Google sign-in needs setup on this PC.';return;}
   if(!link && !state.linked){hint.textContent='First sign in with your password and link Google under Security.';return;}
   if(link)button.textContent=state.linked?'Unlink Google':'Link Google';
   button.disabled=false;
   hint.textContent=location.search.includes('google=failed')?'Google sign-in failed or was cancelled.':'';
   button.onclick=async()=>{
     button.disabled=true;
     try {
       const input=document.getElementById('googlePassword');
       const body=JSON.stringify(link?{action:state.linked?'unlink':'link',password:input.value}:{action:'login'});
       if(input)input.value='';
       const res=await fetch(base+'begin',{method:'POST',headers:{'Content-Type':'application/json',...(link?{'X-CSRF':CSRF}:{})},body});
       const data=await res.json();
       if(!res.ok)throw Error(data.detail || 'Unable to sign in');
       if(data.url)location.assign(data.url);else location.reload();
     }catch(e){hint.textContent=e.message;button.disabled=false}
   };
 }catch{hint.textContent='Google sign-in unavailable.'}
})();
