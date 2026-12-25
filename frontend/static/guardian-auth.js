/* WebAuthn serialization. Native OS verification; no photos or biometric templates. */
function guardianBytes(s){const b=atob(s.replace(/-/g,'+').replace(/_/g,'/')+'='.repeat((4-s.length%4)%4));return Uint8Array.from(b,c=>c.charCodeAt(0));}
function guardianB64(b){return btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');}
function guardianOptions(options,create){const o={...options,challenge:guardianBytes(options.challenge)};if(create){o.user={...o.user,id:guardianBytes(o.user.id)};if(o.excludeCredentials)o.excludeCredentials=o.excludeCredentials.map(c=>({...c,id:guardianBytes(c.id)}));}else if(o.allowCredentials)o.allowCredentials=o.allowCredentials.map(c=>({...c,id:guardianBytes(c.id)}));return o;}
function guardianCredential(c){if(!c)throw new Error('Windows Hello did not return a credential. No verification was completed.');const response={};for(const k of ['clientDataJSON','attestationObject','authenticatorData','signature','userHandle'])if(c.response[k]!=null)response[k]=guardianB64(c.response[k]);if(c.response.getTransports)response.transports=c.response.getTransports();return {id:c.id,rawId:guardianB64(c.rawId),type:c.type,response,clientExtensionResults:c.getClientExtensionResults(),authenticatorAttachment:c.authenticatorAttachment};}
function guardianPromptError(error,create){
  const retry=create?'You can retry setup after checking Windows Hello.':'Retry or use the password-only sign-in button.';
  switch(error?.name){
    case 'NotAllowedError':
    case 'AbortError':
      return 'Windows Hello did not complete. The prompt may have been cancelled, timed out, or been unavailable. '+retry;
    case 'InvalidStateError':
      return create?'A matching credential may already be enrolled. Check your enrollment status before trying again.':'Windows Hello could not use this credential. '+retry;
    case 'SecurityError':
      return 'Windows Hello requires the local PATRIK address. Open http://localhost:8766 and try again.';
    case 'NotSupportedError':
    case 'ConstraintError':
      return 'This device or browser could not use Windows Hello. Check Settings → Accounts → Sign-in options in Windows, or continue with your PATRIK password.';
    default:
      return 'Windows Hello could not finish this request. '+retry;
  }
}
async function guardianNative(options,create){
  if(location.hostname!=='localhost'||!window.isSecureContext)throw new Error('Open PATRIK at http://localhost:8766 in your laptop browser to use Windows Hello.');
  const credentials=navigator.credentials;
  const method=create?'create':'get';
  if(!window.PublicKeyCredential||typeof credentials?.[method]!=='function')throw new Error('Windows Hello is unavailable in this browser. Try an updated Edge or Chrome on your Windows laptop, or use your PATRIK password.');
  let o;
  try{o={publicKey:guardianOptions(options,create)};}
  catch{throw new Error('PATRIK could not read the Windows Hello setup details. Reload the page and try again.');}
  let c;
  try{c=await credentials[method](o);}
  catch(error){throw new Error(guardianPromptError(error,create));}
  return guardianCredential(c);
}
