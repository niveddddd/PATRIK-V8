const $ = (id) => document.getElementById(id);
let CSRF = "";

let TELEMETRY_WS = null;
let SCREEN_WS = null;
let ESTOP_ACTIVE = false;
const perfHistory = [];
let localSession = true;
let telemetryTimer = null;
let signingOut = false;
let chatBusy = false;
const escapeHtml = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
class SafeMarkup { constructor(value) { this.value = value; } toString() { return this.value; } }
function h(parts, ...values) { return new SafeMarkup(parts.reduce((out, part, i) => out + part + (i < values.length ? (values[i] instanceof SafeMarkup ? values[i].value : escapeHtml(values[i])) : ''), '')); }

// Presentation only: untrusted values are escaped, never interpreted as HTML.
const reportLabels={ok:'Operation result',status:'Status',ram_pct:'RAM usage (%)',ram_mb:'RAM (MB)',temp_c:'Temperature (°C)',peak_pct:'Peak microphone signal (%)',max_block_rms_pct:'Strongest average signal (%)',signal_detected:'Audio signal detected',sample_rate:'Sample rate (Hz)',mic_muted:'PATRIK microphone muted',whisper_loaded:'Speech model loaded',uptime_sec:'Uptime (seconds)',requires_approval:'Approval required',verified:'Verified',friendlyname:'Device name',starttype:'Startup type',problem:'Problem code'};
function reportLabel(key){ const k=String(key); return reportLabels[k.toLowerCase()] || k.replace(/([a-z0-9])([A-Z])/g,'$1 $2').replace(/[_-]+/g,' ').replace(/^./,c=>c.toUpperCase()); }
function reportValue(value,key='') {
  if(value===null || value===undefined) return 'Not reported';
  if(typeof value==='boolean') return key==='ok' ? (value?'Request returned successfully':'Request failed') : value?'Yes':'No';
  if(typeof value==='string' && !value.trim())return 'No text returned';
  return String(value);
}
function reportTree(data,depth=0,key='') {
  if(data===null || typeof data!=='object')return h`<span class="report-value">${reportValue(data,key)}</span>`;
  if(depth>=5)return h`<span class="report-empty">More nested information in technical details.</span>`;
  if(Array.isArray(data)){
    if(!data.length)return h`<p class="report-empty">No records returned.</p>`;
    const shown=data.slice(0,12).map((v,i)=>h`<div class="report-item">${typeof v==='object'&&v!==null?h`<div class="report-item-title">Record ${i+1}</div>${reportTree(v,depth+1)}`:reportTree(v,depth+1)}</div>`);
    return h`<div class="report-list">${new SafeMarkup(shown.join(''))}${data.length>12?h`<p class="report-empty">${data.length-12} more records in technical details.</p>`:''}</div>`;
  }
  const entries=Object.entries(data);if(!entries.length)return h`<p class="report-empty">No information returned.</p>`;
  return h`<div class="report-fields">${new SafeMarkup(entries.slice(0,24).map(([k,v])=>v!==null&&typeof v==='object'?h`<section class="report-section"><h4>${reportLabel(k)}</h4>${reportTree(v,depth+1,k)}</section>`:h`<div class="report-row"><span class="report-label">${reportLabel(k)}</span>${reportTree(v,depth+1,k)}</div>`).join(''))}${entries.length>24?h`<p class="report-empty">${entries.length-24} more fields in technical details.</p>`:''}</div>`;
}
function reportMarkup(data){return h`<div class="report-content">${reportTree(data)}</div><details class="technical-details"><summary>Technical details</summary><pre class="code">${JSON.stringify(data,null,2) ?? 'No data returned'}</pre></details>`;}
function showReport(id,data){const el=$(id); if(!el)return; const raw=JSON.stringify(data); if(el.dataset.lastReport===raw && el.querySelector('.report-content'))return; const wasOpen=el.querySelector('details.technical-details')?.open; el.innerHTML=reportMarkup(data);el.dataset.lastReport=raw; if(wasOpen)el.querySelector('details.technical-details').open=true;}
// Decode only valid JSON objects or arrays embedded in a response; preserve all surrounding prose.
function splitReportText(text){
  text=String(text??'');const parts=[];let pos=0,start=0,budget=Math.max(20000,text.length*8);
  while(pos<text.length && budget>0){
    if(text[pos]!=='{'&&text[pos]!=='['){pos++;continue;}
    let stack=[],quoted=false,escaped=false,end=-1;
    for(let i=pos;i<text.length && budget-- > 0;i++){
      const c=text[i];if(quoted){if(escaped)escaped=false;else if(c==='\\')escaped=true;else if(c==='"')quoted=false;continue;}
      if(c==='"'){quoted=true;continue;}
      if(c==='{'||c==='[')stack.push(c);
      else if(c==='}'||c===']'){if(stack.pop()!==(c==='}'?'{':'['))break;if(!stack.length){end=i+1;break;}}
    }
    if(end!==-1){try{const data=JSON.parse(text.slice(pos,end));if(pos>start)parts.push({text:text.slice(start,pos)});parts.push({data});pos=end;start=end;continue;}catch{}}
    pos++;
  }
  if(start<text.length)parts.push({text:text.slice(start)});return parts;
}
// Only normalize known legacy spacing / details markers in prose; JSON and code remain escaped.
function cleanReportProse(text){return String(text).replace(/&(?:amp;)?#(?:x20|32);/gi,' ').replace(/^\s*\*\*Technical details\*\*\s*$/gim,'');}
function assistantMarkup(text){return new SafeMarkup(splitReportText(text).map(p=>Object.hasOwn(p,'data')?String(reportMarkup(p.data)):String(h`<div class="report-prose">${cleanReportProse(p.text)}</div>`)).join(''));}
function showVoiceResult(d){const heard=d.stt||d; const reply=d.ai?.reply||d.ai?.error; const el=$('voiceTranscriptOut');el.innerHTML=h`<div class="report-content"><div class="report-row"><span class="report-label">Recognized speech</span><span>${heard.text || 'No speech recognized'}</span></div>${reply?h`<section class="report-section"><h4>PATRIK response</h4>${assistantMarkup(reply)}</section>`:''}${heard.error?h`<p>${heard.error}</p>`:''}</div><details class="technical-details"><summary>Technical details</summary><pre class="code">${JSON.stringify(d,null,2)}</pre></details>`;}

function notice(message, kind = 'info') {
  const el = $('uiNotice'); el.textContent = String(message); el.dataset.kind = kind; el.hidden = false;
}
function errorText(d, fallback) {
  // Empty or boolean fields must not hide a real message elsewhere in the response.
  const read = (value, depth=0) => {
    if(depth>3 || value==null) return '';
    if(typeof value==='string') return value.trim().slice(0,1200);
    if(Array.isArray(value)) return value.map(v=>read(v,depth+1)).filter(Boolean).slice(0,5).join('; ');
    if(typeof value==='object') return ['msg','message','error','detail','reason'].map(k=>read(value[k],depth+1)).find(Boolean)||'';
    return '';
  };
  for(const obj of [d,d?.result,d?.output,d?.stt,d?.ai,d?.launch]) {
    if(!obj || typeof obj!=='object') continue;
    for(const key of ['error','detail','message','reason','reply','note','skipped']) {
      const msg=read(obj[key]); if(msg) return msg;
    }
    if(obj.cancelled===true) return 'The operation was cancelled.';
    if(Number.isInteger(obj.exit_code) && obj.exit_code!==0) return `The operation exited with code ${obj.exit_code}. Check its output or server log.`;
    if(obj.skipped===true) return 'The operation was skipped. Check its prerequisites and Emergency Stop status.';
  }
  return fallback;
}
function requestLabel(url,method) {
  const path=String(url).split('?')[0];
  const names={'/api/voice/listen':'Voice listening','/api/voice/speak':'Voice output','/api/voice/transcribe-audio':'Speech recognition','/api/voice/wake-word':'Wake word','/api/ai/chat':'AI command','/api/ai/openrouter-key':'Save API key','/api/auth/password':'Change password','/api/doctor/repair':'System repair','/api/dev/run-tests':'Developer tests','/api/network/flush-dns':'DNS repair'};
  return names[path] || `${method} ${path}`;
}
function displayError(e) { notice(e?.message || 'Request failed. Check PATRIK and try again.', 'error'); }
window.addEventListener('unhandledrejection', e => { e.preventDefault(); displayError(e.reason); });
function stopScreen() {
  if (SCREEN_WS) { SCREEN_WS.close(); SCREEN_WS = null; }
  $('liveScreenImg').removeAttribute('src');
}
function closeConnections() {
  signingOut = true; clearTimeout(telemetryTimer); stopScreen();
  if (TELEMETRY_WS) TELEMETRY_WS.close();
  if (mediaRec && mediaRec.state === 'recording') { mediaRec.onstop = null; mediaRec.stop(); }
  if (mediaStream) { mediaStream.getTracks().forEach(t=>t.stop()); mediaStream = null; }
}
function goLogin() { if(typeof cameraStop==='function')cameraStop(); closeConnections(); localStorage.removeItem('patrik_device_token'); location.replace('/login'); }
const actions = {
  runRepair: el => runRepair(el.dataset.arg), launchApp: el => launchApp(el.dataset.arg),
  closeApp: el => closeApp(Number(el.dataset.arg)), revokeDevice: el => revokeDevice(el.dataset.arg),
  browseFiles: el => browseFiles(el.dataset.arg), previewFile: el => previewFile(el.dataset.arg), recycleFile: el => recycleFile(el.dataset.arg),
  runSchedule: el => runSchedule(el.dataset.arg), toggleSchedule: el => toggleSchedule(el.dataset.arg, el.dataset.flag === 'true'),
  approvePerm: el => approvePerm(el.dataset.arg, false), denyPerm: el => denyPerm(el.dataset.arg)
};
document.addEventListener('click', e => {
  const el = e.target.closest('button[data-action]');
  if (!el || !Object.hasOwn(actions, el.dataset.action)) return;
  el.disabled = true;
  Promise.resolve().then(()=>actions[el.dataset.action](el)).catch(displayError).finally(()=>{el.disabled=false;});
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.getRegistrations().then(regs=>Promise.all(regs.map(r=>r.unregister()))).catch(()=>{});
}

async function api(url, opts = {}) {
  const method = (opts.method || 'GET').toUpperCase();
  const headers = new Headers(opts.headers || {});
  if (method !== 'GET' && !(opts.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  if (CSRF && method !== 'GET') headers.set('X-CSRF', CSRF);
  let r;
  try { r = await fetch(url, {...opts, headers, credentials:'same-origin', cache:'no-store'}); }
  catch { throw new Error('Cannot reach PATRIK. Check whether the server is running.'); }
  if (r.status === 401) { goLogin(); throw new Error('Session expired. Please sign in again.'); }
  let d;
  try { d = await r.json(); } catch { throw new Error(`Invalid server response (HTTP ${r.status}).`); }
  if (!r.ok || d?.ok === false) {
    const label=requestLabel(url,method);
    const fallback=r.ok ? 'The server reported a failed operation but supplied no reason. Check the PATRIK terminal log.' : `Server request failed (HTTP ${r.status}).`;
    throw new Error(`${label}: ${errorText(d,fallback)}`);
  }
  if (method !== 'GET' && d?.requires_approval) notice('Approval required. Open Administrator Permissions.', 'warning');
  return d;
}


function toggleSidebar() {
  const open=$("sidebar").classList.toggle("open"); document.querySelector(".mobile-menu-btn").setAttribute("aria-expanded",String(open));
}

function nav(page) {
  if (!$(`page-${page}`)) return;
  if (page !== "screen") stopScreen();
  if (page !== "camera" && typeof cameraStop === "function") cameraStop();
  document.querySelectorAll(".page").forEach((p) => p.classList.remove("active"));
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
  const el = $("page-" + page);
  if (el) el.classList.add("active");
  const btn = document.querySelector(`.nav-item[data-page="${page}"]`);
  document.querySelectorAll(".nav-item").forEach(b => b.removeAttribute("aria-current"));
  if (btn) { btn.classList.add("active"); btn.setAttribute("aria-current", "page"); }
  document.querySelector(".content").scrollTop = 0;
  $("sidebar").classList.remove("open"); document.querySelector(".mobile-menu-btn").setAttribute("aria-expanded","false");

  const loaders = {
    studio: loadStudioHealth,
    camera: cameraProfileStatus,
    command: loadAiStatus,
    voice: loadVoice,
    overview: refreshTelemetry,
    doctor: loadDoctorInit,
    performance: loadPerformance,
    wifi: loadNetwork,
    windows: loadWindowsControl,
    remote: async()=>{await loadRemote();await guardianStatus();},
    screen: loadScreenStatus,
    files: () => browseFiles(),
    developer: loadDev,
    security: loadSecurity,
    automation: loadSchedules,
    memory: loadMemory,
    permissions: loadPermissions,
    notifications: loadNotifications,
    logs: loadLogs,
    settings: loadSettings,
    about: loadAbout,
  };
  if (loaders[page]) Promise.resolve().then(loaders[page]).catch(displayError);
}

async function init() {
  const me = await api("/api/auth/me");
  CSRF = me.csrf;
  localSession = !me.is_remote;
  updateRemotePill(me.is_remote, me.active_remote_sessions);
  initStudio();
  initGuardian();
  initCamera();
  // No remote/local model probe should hold up the desktop UI or telemetry.
  connectTelemetryWs();
  void loadAiStatus().catch(displayError);
  if ($('page-studio').classList.contains('active')) loadStudioHealth().catch(displayError);
  await Promise.allSettled([loadChatHistory(), loadPermissions(), refreshTelemetry(), api("/api/emergency/status").then(d=>setEmergencyStopUi(d.active))].map(p=>p.catch(displayError)));
}

function updateRemotePill(isRemote, count) {
  const p = $("pillRemote");
  if (isRemote || count > 0) {
    p.className = "pill warn hide-sm";
    p.innerHTML = h`<span class="dot"></span>Remote Session${count > 1 ? "s (" + count + ")" : " Active"}`;
  } else {
    p.className = "pill ok hide-sm";
    p.innerHTML = '<span class="dot"></span>Local session';
  }
}

function connectTelemetryWs() {
  if (signingOut || (TELEMETRY_WS && TELEMETRY_WS.readyState < 2)) return;
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  TELEMETRY_WS = new WebSocket(`${proto}//${location.host}/ws/telemetry`);
  TELEMETRY_WS.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      window.patrikMotion?.(msg.type,msg.data);
      if (msg.type === "telemetry") {
        renderTelemetry(msg.data.performance);
        setEmergencyStopUi(msg.data.emergency_stop.active);
        updateRemotePill(!localSession, msg.data.remote_sessions);
        $("connectionStatus").textContent = "Live telemetry";
        if (msg.data.voice) updateVoiceOrb(msg.data.voice);
      } else if (msg.type === "permission_request") {
        loadPermissions();
      } else if (msg.type === "voice_state") {
        updateVoiceOrb(msg.data || {});
      }
    } catch {}
  };
  TELEMETRY_WS.onclose = (e) => {
    window.patrikMotion?.("offline");
    $('connectionStatus').textContent = 'Telemetry disconnected';
    if (signingOut) return;
    if (e.code === 4401 || e.code === 4403) { goLogin(); return; }
    telemetryTimer = setTimeout(async()=>{ try { await api('/api/auth/me'); connectTelemetryWs(); } catch(e) { displayError(e); if(!signingOut) telemetryTimer=setTimeout(connectTelemetryWs, 5000); } }, 4000);
  };
}

function setEmergencyStopUi(active) {
  if(active && !ESTOP_ACTIVE && typeof guardianCancelSpeech==='function'){guardianFeedbackEpoch++;guardianCaptureId++;guardianCancelSpeech();}
  ESTOP_ACTIVE = Boolean(active);
  if (active) { stopScreen(); if(typeof cameraStop==='function')cameraStop('Emergency Stop active.'); }
  const btn = $("btnEstop");
  const banner = $("estopBanner");
  btn.classList.toggle("active", active);
  btn.textContent = active ? "RESUME PATRIK" : "EMERGENCY STOP";
  banner.classList.toggle("show", active);
}

async function toggleEmergencyStop() {
  if (ESTOP_ACTIVE) {
    if (!confirm("Resume PATRIK AI normal operations?")) return;
    const d = await api("/api/emergency/resume", { method: "POST", body: "{}" });
    setEmergencyStopUi(d.active);
  } else {
    const d = await api("/api/emergency/trigger", { method: "POST", body: JSON.stringify({ reason: "Dashboard Emergency Stop", by: "dashboard" }) });
    setEmergencyStopUi(d.active);
  }
}

async function logout() {
  if(typeof cameraStop==='function')cameraStop();
  await api('/api/auth/logout', {method:'POST',body:'{}'});
  goLogin();
}


// --- 1. AI Command Center ---
async function loadAiStatus() {
  const d = await api("/api/ai/status");
  const pill = $("pillAi");
  pill.className = `pill ${/unavailable|stopped/i.test(d.active_provider || "") || (/^ollama/i.test(d.active_provider || "") && d.ollama?.selected_available === false) ? "warn" : "ok"} hide-sm`;
  pill.innerHTML = h`<span class="dot"></span>${d.active_provider}`;
  $("agentsList").innerHTML = (d.agents || []).map((a) =>
    h`<div class="card" style="padding:10px"><div style="color:var(--cyan);font-weight:700;font-size:.84rem">${a.name}</div><div class="metric-sub">${a.role}</div></div>`
  ).join("");
}

async function loadChatHistory() {
  const d = await api("/api/ai/history");
  const box = $("chatBox");
  box.innerHTML = "";
  for (const m of d.messages || []) appendChatMsg(m.role, m.content, `${m.agent || ""} ${m.provider || ""}`.trim());
}

function appendChatMsg(role, content, meta = "") {
  const box = $("chatBox");
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "assistant"}`;
  if (meta) {
    const m = document.createElement("div");
    m.className = "msg-meta";
    m.textContent = meta;
    div.appendChild(m);
  }
  const body = document.createElement("div");
  if(role === "user") body.textContent = content; else body.innerHTML = assistantMarkup(content);
  div.appendChild(body);
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

async function sendChat(overrideText) {
  if (chatBusy) return;
  const input = $('chatInput'); const msg = (overrideText || input.value).trim();
  if (!msg) return;
  chatBusy = true; $('chatWorking').hidden = false; $('btnSendChat').disabled = true; $('btnSendChat').textContent = 'Working…';
  if (!overrideText) input.value = '';
  appendChatMsg('user', msg);
  const live=guardianFeedbackEnabled(); const voiceEpoch=guardianFeedbackEpoch;
  if(live) guardianSpeak('Understood. I am processing your request.');
  try {
    const d = await api('/api/ai/chat',{method:'POST',body:JSON.stringify({message:msg,mode:$('aiModeSelect').value,speak_reply:!live&&$('speakReplies').checked})});
    appendChatMsg('assistant',d.reply || 'No response returned.',`${d.agent || 'PATRIK'} • ${d.provider || ''}`);
    loqNext(msg,d);
    if(live && voiceEpoch===guardianFeedbackEpoch) guardianSpeak(guardianReplyText(d));
    showReport("lastPlanBox", {objective:d.objective,plan:d.plan,verification:d.verification});
    if (d.verification?.status === 'awaiting_approval') await loadPermissions();
  } catch(e) { if(live && voiceEpoch===guardianFeedbackEpoch)guardianSpeak('The request failed. Please review the error on screen.'); appendChatMsg('assistant',e.message,'Request failed'); displayError(e); }
  finally { chatBusy=false; $('chatWorking').hidden=true; $('btnSendChat').disabled=false; $('btnSendChat').textContent='Execute'; }
}

async function showHealthBrief() {
  const btn = $('btnHealthBrief');
  if (chatBusy || btn.disabled) return;
  btn.disabled = true;
  btn.textContent = 'Reading laptop health…';
  try {
    const brief = await api('/api/ai/health-brief', {method:'POST', body:'{}'});
    const rows = Object.entries(brief.readings || {}).map(([label, value]) => label + ': ' + (value ?? 'Unavailable'));
    const parts = [rows.join(' · '), ...(brief.findings || [])];
    if (brief.commentary) parts.push('Local AI explanation: ' + brief.commentary);
    appendChatMsg('assistant', parts.join('\n\n'), 'Health brief • ' + (brief.provider === 'ollama' ? 'Local Ollama' : 'Built-in explanation'));
  } catch (e) {
    displayError(e);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Explain laptop health';
  }
}

function quickCmd(txt) { sendChat(txt); }
function voiceDoctor(command){nav("command"); quickCmd(command);}
async function resetChat() {
  if(chatBusy || !confirm("Clear this conversation?")) return;
  await api("/api/ai/reset", { method: "POST", body: "{}" });
  $("chatBox").innerHTML = "";
}

// --- 2. Voice Assistant ---
async function loadVoice() {
  const d = await api("/api/voice/status");
  const voice=d.voice||{}, wake=d.wake_word||{}, devices=(d.microphones||[]).filter(m=>m.index>=0), voices=d.tts_voices||[];
  $("voiceStatusBox").innerHTML=h`<div class="voice-status-grid"><div><span>Microphone</span><strong>${voice.mic_muted?'Muted in PATRIK':'Not muted in PATRIK'}</strong></div><div><span>Wake word</span><strong>${wake.enabled?'Running (recognition unverified)':'Off'}</strong></div><div><span>Speech recognition</span><strong>${voice.whisper_loaded?'Model loaded':'Model not loaded'}</strong></div><div><span>Language</span><strong>${({auto:'Automatic',en:'English',ml:'Malayalam'})[voice.language]||voice.language||'Not reported'}</strong></div></div>`;
  const input=$('wakeInput');
  input.replaceChildren(new Option('System default',''), ...devices.map(m=>new Option(m.name,String(m.index))));
  input.value=voice.mic_device_index==null?'':String(voice.mic_device_index);
  $('wakeSensitivity').value=Math.round((wake.sensitivity??.55)*100);
  $('wakeTimeout').value=d.timeout??8;
  $('wakeApply').onclick=async()=>{
    try{
      await api('/api/v2/voice/preferences',{method:'POST',body:JSON.stringify({
        device:input.value===''?null:Number(input.value),sensitivity:Number($('wakeSensitivity').value)/100,
        timeout:Number($('wakeTimeout').value)})});
      $('wakeFeedback').textContent='Saved';
    }catch(e){$('wakeFeedback').textContent=e.message}
  };
  $("wakeWordNote").innerHTML=h`<div class="voice-device-summary"><h4>Voice devices</h4><p>${devices.length} input device entries · ${voices.length} text-to-speech voices</p><p>${wake.custom_onnx_present?'Custom wake-word file detected. Activation still needs testing.':'Custom Hey Patrik model not installed. Keyword fallback is configured; recognition is not verified.'}</p>${devices.length?h`<details><summary>Available microphones</summary><ul>${new SafeMarkup(devices.map(m=>String(h`<li>${m.name}</li>`)).join(''))}</ul></details>`:''}<details class="technical-details"><summary>Technical details &amp; setup instructions</summary><pre class="code">${JSON.stringify({voice,wake_word:wake,microphones:d.microphones,tts_voices:voices},null,2)}</pre></details></div>`;
  updateVoiceOrb(voice);
  $("btnWakeWord").textContent = d.wake_word.enabled ? "Disable wake word" : "Enable wake word";
  $("btnWakeWord").dataset.enabled = d.wake_word.enabled ? "1" : "0";
  $("btnMuteMic").textContent = d.voice.mic_muted ? "Unmute PATRIK mic" : "Mute PATRIK mic";
  $("btnMuteMic").dataset.muted = d.voice.mic_muted ? "1" : "0";
}

function updateVoiceOrb(v) {
  if(typeof guardianSpeaking!=='undefined' && guardianSpeaking)v={...v,speaking:true};
  const state=v.listening?'listening':v.speaking?'speaking':'idle';
  const orb=$('voiceOrb'), wave=$('voiceWave');
  orb.classList.toggle('active',state!=='idle');
  orb.dataset.state=state;
  const label=state.toUpperCase();
  if(orb.textContent!==label) orb.textContent=label;
  if(wave) wave.dataset.state=state;
}
let listeningBusy=false;
async function voiceListenAndRun() {
  if(listeningBusy || guardianVoiceBusy || guardianSpeaking) return; listeningBusy=true; updateVoiceOrb({listening:true});
  $('voiceTranscriptOut').textContent='Listening… speak now.';
  try {
    const d=await api('/api/voice/listen',{method:'POST',body:JSON.stringify({execute:true,speak_reply:true,language:$('voiceLang').value})});
    showVoiceResult(d);
    if(d.stt?.text) appendChatMsg('user',`[Voice] ${d.stt.text}`);
    if(d.ai) appendChatMsg('assistant',d.ai.reply || d.ai.error || 'No response.',d.ai.agent || 'Voice');
  } catch(e) { $('voiceTranscriptOut').textContent=e.message; displayError(e); }
  finally { listeningBusy=false; updateVoiceOrb({}); }
}


async function toggleWakeWord() {
  const en = $("btnWakeWord").dataset.enabled !== "1";
  await api("/api/voice/wake-word", { method: "POST", body: JSON.stringify({ enabled: en }) });
  loadVoice();
}
async function toggleMicMute() {
  const m = $("btnMuteMic").dataset.muted !== "1";
  await api("/api/voice/mute", { method: "POST", body: JSON.stringify({ muted: m }) });
  loadVoice();
}
async function stopSpeaking() { guardianFeedbackEpoch++;guardianCancelSpeech(); await api("/api/voice/stop-speaking", { method: "POST", body: "{}" }); }
async function speakText() { await api("/api/voice/speak", { method: "POST", body: JSON.stringify({ text: $("ttsTestInput").value }) }); }

let mediaRec = null;
let mediaStream = null;
let mediaChunks = [];
async function toggleBrowserRecord() {
  const btn=$('btnBrowserRec');
  if(mediaRec?.state==='recording'){ mediaRec.stop(); btn.disabled=true; return; }
  btn.disabled=true;
  try {
    if(!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw new Error('Browser microphone recording is unavailable. Use localhost and check permissions.');
    mediaStream=await navigator.mediaDevices.getUserMedia({audio:true});
    mediaRec=new MediaRecorder(mediaStream); mediaChunks=[];
    const recorder=mediaRec; const stream=mediaStream;
    recorder.ondataavailable=e=>{if(e.data.size)mediaChunks.push(e.data);};
    recorder.onstop=async()=>{
      stream.getTracks().forEach(t=>t.stop()); mediaStream=null;
      try {
        const blob=new Blob(mediaChunks,{type:recorder.mimeType || 'audio/webm'}); const fd=new FormData();
        fd.append('audio',blob,recorder.mimeType.includes('ogg')?'voice.ogg':recorder.mimeType.includes('mp4')?'voice.mp4':'voice.webm');
        fd.append('execute','true'); fd.append('language',$('voiceLang').value);
        const d=await api('/api/voice/transcribe-audio',{method:'POST',body:fd});
        showVoiceResult(d);
      } catch(e){ $('voiceTranscriptOut').textContent=e.message; displayError(e); }
      finally{ mediaChunks=[]; mediaRec=null; btn.textContent='Start recording'; btn.disabled=false; }
    };
    recorder.onerror=()=>{stream.getTracks().forEach(t=>t.stop()); mediaStream=null; mediaRec=null; btn.disabled=false; btn.textContent='Start recording'; notice('Recording failed.','error');};
    recorder.start(); btn.textContent='Stop & Send Recording';
  } catch(e){ if(mediaStream)mediaStream.getTracks().forEach(t=>t.stop()); mediaStream=null; $('voiceTranscriptOut').textContent=e.message; displayError(e); }
  finally{ btn.disabled=false; }
}


// --- 3 & 5. Overview & Performance ---
async function refreshTelemetry() {
  const snap = await api("/api/performance/snapshot");
  renderTelemetry(snap);
}

function renderTelemetry(s) {
  if (!s?.cpu || !s?.memory || !s?.gpu || !s?.battery) return;
  perfHistory.push({ cpu: s.cpu.usage_pct, ram: s.memory.ram_pct, gpu: s.gpu.usage_pct || 0 });
  if (perfHistory.length > 45) perfHistory.shift();

  const bat = s.battery.present ? `${s.battery.percent}% ${s.battery.plugged_in ? "(Charging)" : "(Battery)"}` : "AC / N/A";
  const gpuTxt = s.gpu.available ? `${s.gpu.usage_pct}% • ${s.gpu.temp_c}°C` : "Unavailable";
  const diskTxt = s.primary_disk ? `${s.primary_disk.free_gb} GB free (${s.primary_disk.used_pct}%)` : "N/A";

  $("overviewCards").innerHTML = h`
    <div class="card"><h3>CPU</h3><div class="metric-val">${s.cpu.usage_pct}%</div><div class="metric-sub">${s.cpu.freq_mhz || "?"} MHz • ${s.cpu.temp_c ? s.cpu.temp_c + "°C" : "Temp N/A"}</div></div>
    <div class="card"><h3>Memory</h3><div class="metric-val">${s.memory.ram_pct}%</div><div class="metric-sub">${s.memory.ram_used_gb} / ${s.memory.ram_total_gb} GB</div></div>
    <div class="card"><h3>NVIDIA GPU</h3><div class="metric-val">${gpuTxt}</div><div class="metric-sub">${s.gpu.name || s.gpu.note || ""}</div></div>
    <div class="card"><h3>Battery &amp; Disk</h3><div class="metric-val">${bat}</div><div class="metric-sub">Disk: ${diskTxt}</div></div>
  `;
  showReport("overviewHardware", { system: s.system, uptime_sec: s.uptime_sec, battery: s.battery, disks: s.disks });
  drawChart("overviewChart");
  drawChart("perfChart");
  renderStudioTelemetry(s);
}

function drawChart(canvasId) {
  const c = $(canvasId);
  if (!c || !perfHistory.length) return;
  const ctx = c.getContext("2d");
  const w = c.width, h = c.height;
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = "rgba(148,163,184,0.12)";
  for (let y = 25; y < h; y += 35) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }

  const drawSeries = (key, color) => {
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.beginPath();
    perfHistory.forEach((p, idx) => {
      const x = (idx / Math.max(1, perfHistory.length - 1)) * (w - 16) + 8;
      const y = h - 10 - (Math.max(0, Math.min(100, Number(p[key]) || 0)) / 100) * (h - 20);
      if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  };
  if (canvasId === 'studioChart') {
    const theme = getComputedStyle(document.documentElement);
    drawSeries('cpu', theme.getPropertyValue('--accent').trim());
    drawSeries('ram', theme.getPropertyValue('--accent2').trim());
  } else {
    drawSeries("cpu", "#22d3ee");
    drawSeries("ram", "#3b82f6");
    drawSeries("gpu", "#10b981");
  }
}

async function loadBatteryHealth() {
  const d = await api("/api/performance/battery-health");
  showReport("overviewHardware", d);
}

async function loadPerformance() {
  const d = await api("/api/performance/processes");
  $("procTable").querySelector("tbody").innerHTML = (d.processes || []).map((p) =>
    h`<tr><td>${p.pid}</td><td>${p.name}</td><td>${p.ram_mb}</td><td>${p.cpu_pct}</td><td>${p.status}</td></tr>`
  ).join("");
}

// --- 4. System Doctor ---
async function loadDoctorInit() {
  const d = await api("/api/doctor/repairs");
  $("repairCatalog").innerHTML = Object.entries(d.catalog || {}).map(([id, spec]) =>
    h`<div class="row" style="justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--line-soft)">
      <div><b>${spec.title}</b> <span class="badge info">L${spec.level} • ${spec.risk}</span><div class="metric-sub">${spec.description}</div></div>
      <button class="btn sm" data-action="runRepair" data-arg="${id}">Run / Request</button>
    </div>`
  ).join("");
  showReport("doctorReportView", d.reports || []);
}

async function runDiagnostics() {
  $("doctorFindings").textContent = "Running Windows Event Log, Service, Driver, Disk, and Network diagnostics...";
  let d; try { d=await api("/api/doctor/diagnostics"); } catch(e){ $("doctorFindings").textContent=e.message; throw e; }
  $("doctorFindings").innerHTML = (d.findings && d.findings.length)
    ? d.findings.map((f) => h`<div style="margin-bottom:8px"><span class="badge ${f.severity === "critical" ? "danger" : f.severity === "warning" ? "warn" : "info"}">${f.severity}</span> <b>${f.problem}</b><div class="metric-sub">${f.probable_cause}</div></div>`).join("")
    : '<span class="badge ok">No findings returned. This is not proof that the system is healthy.</span>';
  showReport("doctorReportView", d.evidence);
}

async function runRepair(id) {
  const d = await api("/api/doctor/repair", { method: "POST", body: JSON.stringify({ repair_id: id }) });
  showReport("doctorReportView", d);
  if (d.requires_approval) {
    alert("Authorization queued in Administrator Permissions!");
    loadPermissions();
  }
}

// --- 6. Wi-Fi Sense ---
async function loadNetwork() {
  const d = await api("/api/network/diagnostics");
  $("wifiCards").innerHTML = h`
    <div class="card"><h3>Wi-Fi SSID &amp; Signal</h3><div class="metric-val">${d.wifi.ssid || d.status}</div><div class="metric-sub">Signal: ${d.wifi.signal_pct ?? "N/A"}% • Band: ${d.wifi.band || "N/A"} • Ch: ${d.wifi.channel || "N/A"}</div></div>
    <div class="card"><h3>Gateway &amp; Internet</h3><div class="metric-val">${d.internet_ok ? "Online" : "Offline"}</div><div class="metric-sub">GW: ${d.gateway_test.latency_ms ?? "?"}ms • Net: ${d.internet_test.latency_ms ?? "?"}ms</div></div>
    <div class="card"><h3>DNS &amp; Traffic</h3><div class="metric-val">${d.dns_ok ? "DNS OK" : "DNS Fail"}</div><div class="metric-sub">↓ ${d.traffic.rx_kbps} kbps • ↑ ${d.traffic.tx_kbps} kbps</div></div>
  `;
  showReport("wifiDetails", d);
}
async function flushDns() {
  const d = await api("/api/network/flush-dns", { method: "POST", body: "{}" });
  showReport("wifiDetails", d);
}

// --- 7. Windows Control ---
async function loadWindowsControl() {
  const [apps, set] = await Promise.all([api("/api/windows/apps"), api("/api/windows/settings")]);
  $("installedAppsList").innerHTML = (apps.installed || []).map((a) =>
    h`<div class="row" style="justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--line-soft)"><span>${a.name}</span><button class="btn sm" data-action="launchApp" data-arg="${a.name}">Launch</button></div>`
  ).join("");
  $("runningAppsTable").querySelector("tbody").innerHTML = (apps.running || []).map((p) =>
    h`<tr><td>${p.pid}</td><td>${p.name}</td><td>${p.window_title || ""}</td><td>${p.ram_mb}</td><td>${p.critical ? h`<span class="badge info">Protected</span>` : h`<button class="btn sm danger" data-action="closeApp" data-arg="${p.pid}">Close</button>`}</td></tr>`
  ).join("");
  $('volSlider').disabled = !set.volume?.available;
  $('btnApplyVolume').disabled = $('btnToggleMute').disabled = !set.volume?.available;
  $('volumeValue').textContent = set.volume?.available ? `${set.volume.volume_pct}%${set.volume.muted?' (muted)':''}` : 'Unavailable';
  if(set.volume?.available) $('volSlider').value=set.volume.volume_pct;
  $('brightSlider').disabled = $('btnApplyBrightness').disabled = !set.brightness?.available;
  $('brightnessValue').textContent=set.brightness?.available?`${set.brightness.brightness_pct}%`:'Unavailable';
  if(set.brightness?.available) $('brightSlider').value=set.brightness.brightness_pct;
}
async function launchApp(name) {
  const n = (name || $("appLaunchInput").value).trim();
  if (!n) { notice("Enter an application name.","warning"); return; }
  await api("/api/windows/app/launch", { method: "POST", body: JSON.stringify({ app_name: n }) });
  loadWindowsControl();
}
async function closeApp(pid) {
  if (!confirm("Close process PID " + pid + "?")) return;
  await api("/api/windows/app/close", { method: "POST", body: JSON.stringify({ pid }) });
  loadWindowsControl();
}
async function applyVolume() { await api("/api/windows/volume", { method: "POST", body: JSON.stringify({ level_pct: Number($("volSlider").value) }) }); await loadWindowsControl(); notice("Volume request completed; current value refreshed."); }
async function toggleWinMute() {
  const s = await api("/api/windows/settings");
  if(!s.volume?.available) throw new Error("Volume control unavailable."); await api("/api/windows/volume", { method: "POST", body: JSON.stringify({ mute: !s.volume.muted }) }); await loadWindowsControl();
}
async function applyBrightness() { await api("/api/windows/brightness", { method: "POST", body: JSON.stringify({ level_pct: Number($("brightSlider").value) }) }); await loadWindowsControl(); notice("Brightness request completed; current value refreshed."); }
async function powerAction(action) {
  const d = await api("/api/windows/power", { method: "POST", body: JSON.stringify({ action }) });
  if (d.requires_approval) { alert("Power action queued for explicit confirmation in Administrator Permissions."); loadPermissions(); }
}

// --- 8. Remote Control ---
async function loadRemote() {
  window.refreshTrustedPhone?.();
  const d = await api("/api/remote/status");
  $('remoteStatusBox').textContent = `Direct dashboard access: local only. Trusted phones use a separate encrypted listener.
Server listener: 127.0.0.1 (when launched normally)
Saved configuration: ${d.tailscale.remote_enabled?'enabled (outdated setting)':'disabled'}
Tailscale: ${d.tailscale.tailscale_installed?'installed':'not installed'}
Port: ${d.tailscale.port}`;
  $("btnToggleRemote").dataset.enabled = d.tailscale.remote_enabled ? "1" : "0";
  $('btnToggleRemote').disabled = !d.tailscale.remote_enabled && d.tailscale.bind_host === '127.0.0.1';
  $('btnToggleRemote').textContent = $('btnToggleRemote').disabled ? 'Remote access disabled' : 'Clear outdated remote configuration';
  $("devicesList").innerHTML = (d.devices || []).map((dev) =>
    h`<div class="row" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--line-soft)">
      <div><b>${dev.name}</b> (${dev.remote_ip || "local"}) <span class="badge ${dev.revoked ? "danger" : "ok"}">${dev.revoked ? "Revoked" : "Active"}</span></div>
      ${dev.revoked ? "" : h`<button class="btn sm danger" data-action="revokeDevice" data-arg="${dev.id}">Revoke</button>`}
    </div>`
  ).join("") || '<div class="metric-sub">No paired mobile devices yet.</div>';
}
async function toggleRemoteAccess() {
  await api('/api/remote/toggle',{method:'POST',body:JSON.stringify({enabled:false})});
  await loadRemote(); notice('Remote configuration reset. Local-only access remains active.');
}

async function generatePairingCode() { notice('Phone pairing is disabled in this local-only build.','warning'); }

async function revokeDevice(id) { await api(`/api/remote/devices/${id}/revoke`, { method: "POST", body: "{}" }); loadRemote(); }
async function changePassword() {
  const input=$('newPasswordInput'); const password=input.value;
  if(password.length<8 || password.trim()!==password) { notice('Use at least 8 characters with no leading or trailing spaces.','error'); return; }
  if(password!==$('confirmPasswordInput').value){ notice('Passwords do not match.','error'); return; }
  if(!confirm('Change password and sign out all sessions?')) return;
  await api('/api/auth/password',{method:'POST',body:JSON.stringify({password})});
  input.value=''; $('confirmPasswordInput').value=''; sessionStorage.setItem('patrik_login_notice','Password changed. Sign in with your new password.'); goLogin();
}


// --- 9. Live Screen ---
async function loadScreenStatus() {
  const d=await api('/api/screen/status');
  $('screenStatus').textContent=d.blocked_by_emergency_stop?'Blocked by Emergency Stop':d.approved?'Screen sharing approved':'Screen sharing disabled';
  $('btnConnectScreen').disabled=!d.approved || d.blocked_by_emergency_stop;
  if(!d.approved || d.blocked_by_emergency_stop) stopScreen();
}
async function toggleScreenPermission(approved) { if(approved && !confirm('Allow screen capture and streaming?'))return; await api('/api/screen/permission',{method:'POST',body:JSON.stringify({approved})}); if(!approved)stopScreen(); await loadScreenStatus(); }
async function startScreenWs() {
  await loadScreenStatus(); if($('btnConnectScreen').disabled)return;
  stopScreen(); const proto=location.protocol==='https:'?'wss:':'ws:';
  const ws=new WebSocket(`${proto}//${location.host}/ws/screen`); SCREEN_WS=ws;
  $('screenStatus').textContent='Connecting…';
  ws.onmessage=ev=>{if(SCREEN_WS!==ws)return;try{const d=JSON.parse(ev.data);if(d.type==='frame' && ['image/jpeg','image/png'].includes(d.mime)){ $('liveScreenImg').src=`data:${d.mime};base64,${d.data}`; $('screenStatus').textContent='Live screen connected'; } else { $('liveScreenImg').removeAttribute('src'); $('screenStatus').textContent=d.reason || d.error || 'Stream paused'; }}catch{notice('Invalid screen stream message.','error');}};
  ws.onclose=()=>{if(SCREEN_WS===ws){SCREEN_WS=null;$('liveScreenImg').removeAttribute('src');$('screenStatus').textContent='Screen disconnected';}};
}

async function analyzeScreenOcr() {
  const d = await api("/api/screen/analyze", { method: "POST", body: JSON.stringify({ prompt: "Extract visible text and UI context." }) });
  showReport("screenOcrOut", d);
}
async function sendRemoteType() {
  await api("/api/windows/input", { method: "POST", body: JSON.stringify({ kind: "type", payload: { text: $("remoteTypeInput").value } }) });
}

// --- 10. File Manager ---
async function browseFiles(dir) {
  const d=await api(dir?`/api/files/browse?directory=${encodeURIComponent(dir)}`:'/api/files/browse');
  $('fileDirInput').value=d.current_dir || '';
  const parent=d.parent_dir?h`<button class="btn sm" data-action="browseFiles" data-arg="${d.parent_dir}">↑ Parent</button>`:'';
  const entries=(d.entries || []).map(e=>h`<div class="row file-entry"><span>${e.is_dir?'📁':'📄'} ${e.name}</span><div class="row">${e.is_dir?h`<button class="btn sm" data-action="browseFiles" data-arg="${e.path}">Open</button>`:h`<button class="btn sm" data-action="previewFile" data-arg="${e.path}">Preview</button><button class="btn sm danger" data-action="recycleFile" data-arg="${e.path}">Recycle</button>`}</div></div>`).join('');
  $('filesTableWrap').innerHTML=String(parent)+(entries || '<p class="metric-sub">No files found.</p>');
}

async function searchFiles() {
  const d = await api(`/api/files/search?query=${encodeURIComponent($("fileSearchInput").value)}`);
  showReport("filePreviewOut", d.matches || d);
}
async function previewFile(p) {
  const d = await api(`/api/files/preview?path=${encodeURIComponent(p)}`);
  if(typeof d.content === "string") { $("filePreviewOut").innerHTML=h`<pre class="file-content">${d.content}</pre>`; } else showReport("filePreviewOut",d);
}
async function recycleFile(p) {
  const d = await api("/api/files/delete", { method: "POST", body: JSON.stringify({ path: p, confirmed: false }) });
  if (d.requires_approval) { notice("Recycle Bin action queued in Administrator Permissions.","warning"); await loadPermissions(); } else { await browseFiles($("fileDirInput").value); notice("Recycle operation returned successfully."); }
}
async function analyzeStorage() {
  const d = await api(`/api/files/storage?directory=${encodeURIComponent($("fileDirInput").value || "")}`);
  showReport("filePreviewOut", d);
}

// --- 11. Developer Workspace ---
async function loadDev() {
  const d = await api("/api/dev/workspaces");
  $("devWsSelect").innerHTML = (d.workspaces || []).map((w) => h`<option value="${w}">${w}</option>`).join("");
  showReport("devOutput", d.history || []);
}
async function createDevProject() {
  const d = await api("/api/dev/project", { method: "POST", body: JSON.stringify({ workspace: $("devWsSelect").value, project_name: $("devProjName").value, template: $("devTplSelect").value }) });
  showReport("devOutput", d);
}
async function devGitStatus() { showReport("devOutput", await api("/api/dev/git-status", { method: "POST", body: JSON.stringify({ workspace: $("devWsSelect").value }) })); }
async function devDeps() { showReport("devOutput", await api("/api/dev/deps", { method: "POST", body: JSON.stringify({ workspace: $("devWsSelect").value }) })); }
async function devRunTests() {
  $("devOutput").textContent = "Running pytest...";
  try {showReport("devOutput", await api("/api/dev/run-tests", { method: "POST", body: JSON.stringify({ workspace: $("devWsSelect").value }) }));} catch(e){$("devOutput").textContent=e.message;throw e;}
}

// --- 12. Browser Automation ---
async function browserOpenUrl() {
  $("browserShotImg").removeAttribute("src");
  $("browserTextOut").textContent = "Loading page in Playwright Chromium...";
  let d; try {d=await api("/api/browser/open", { method: "POST", body: JSON.stringify({ url: $("browserUrlInput").value, capture_screenshot: true }) });} catch(e){$("browserTextOut").textContent=e.message;throw e;}
  showReport("browserTextOut", d);
  if (d.screenshot_file) $("browserShotImg").src = `/api/browser/screenshot/${encodeURIComponent(d.screenshot_file)}`; else $("browserShotImg").removeAttribute("src");
}
async function browserSearch() {
  $("browserTextOut").textContent = "Searching...";
  let d; try {d=await api("/api/browser/search", { method: "POST", body: JSON.stringify({ query: $("browserUrlInput").value }) });} catch(e){$("browserTextOut").textContent=e.message;throw e;}
  showReport("browserTextOut", d);
}

// --- 13. Security Center ---
async function loadSecurity() {
  const d = await api("/api/security/overview");
  showReport("secDefenderOut", { defender: d.defender, firewall: d.firewall, startup_apps: d.startup_apps });
  showReport("secNetOut", { usb_devices: d.usb_devices, connections: d.connections, flagged_processes: d.flagged_processes });
}
async function triggerDefenderScan() {
  const d = await api("/api/security/defender-scan", { method: "POST", body: "{}" });
  notice(d.requires_approval ? "Defender scan awaiting approval." : "Defender scan request returned; review the result.");
  loadPermissions();
}

// --- 14. Automation Center ---
async function loadSchedules() {
  const d = await api("/api/schedules");
  $("schedulesList").innerHTML = (d.schedules || []).map((s) =>
    h`<div class="row" style="justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--line-soft)">
      <div><b>${s.name}</b> <span class="badge info">${s.cron_or_interval}</span><div class="metric-sub">Type: ${s.job_type} • Last: ${s.last_status || "never"}</div></div>
      <div class="row">
        <button class="btn sm" data-action="runSchedule" data-arg="${s.id}">Run Now</button>
        <button class="btn sm" data-action="toggleSchedule" data-arg="${s.id}" data-flag="${!s.enabled}">${s.enabled ? "Disable" : "Enable"}</button>
      </div>
    </div>`
  ).join("");
}
async function createSchedule() {
  await api("/api/schedules", { method: "POST", body: JSON.stringify({ name: $("schedName").value, job_type: $("schedType").value, spec: $("schedSpec").value, enabled: true, params: { message: $("schedMsg").value } }) });
  loadSchedules();
}
async function runSchedule(id) { await api(`/api/schedules/${id}/run`, { method: "POST", body: "{}" }); loadSchedules(); }
async function toggleSchedule(id, en) { await api(`/api/schedules/${id}/toggle`, { method: "POST", body: JSON.stringify({ enabled: en }) }); loadSchedules(); }

// --- 15. Memory ---
async function loadMemory() { showReport("memoryOut", await api("/api/memory/overview")); }
async function searchMemory() { showReport("memoryOut", await api(`/api/memory/search?q=${encodeURIComponent($("memSearchInput").value)}`)); }
async function addNote() {
  await api("/api/memory/note", { method: "POST", body: JSON.stringify({ title: $("noteTitle").value, content: $("noteContent").value }) });
  $("noteTitle").value = ""; $("noteContent").value = ""; loadMemory();
}
async function addPreference() {
  await api("/api/memory/preference", { method: "POST", body: JSON.stringify({ key: $("prefKey").value, value: $("prefVal").value }) });
  $("prefKey").value = ""; $("prefVal").value = ""; loadMemory();
}

// --- 16. Permissions ---
async function loadPermissions() {
  const d = await api("/api/permissions/status");
  const pending = d.pending || [];
  $("pillPending").textContent = `Approvals: ${pending.length}`;
  $("pillPending").className = pending.length ? "pill warn hide-sm" : "pill hide-sm";
  $("pendingPerms").innerHTML = pending.map((p) =>
    h`<div class="card" style="margin-bottom:10px;border-color:rgba(245,158,11,.5)">
      <div><b>${p.action}</b> <span class="badge warn">${p.level_label} (${p.risk})</span></div>
      <div class="metric-sub" style="margin:6px 0">${p.summary}</div>
      <div class="row">
        <button class="btn primary sm" data-action="approvePerm" data-arg="${p.id}">Approve Once</button>
        
        <button class="btn danger sm" data-action="denyPerm" data-arg="${p.id}">Deny</button>
      </div>
    </div>`
  ).join("") || '<div class="metric-sub">No pending authorization requests.</div>';
  showReport("permStatusOut", { is_admin: d.is_admin, preapproved_level3: d.preapproved_level3, allowed_admin_operations: d.allowed_admin_operations, recent_history: (d.history || []).slice(0, 12) });
}
async function approvePerm(id, pre) {
  const d = await api(`/api/permissions/${id}/approve`, { method: "POST", body: JSON.stringify({ preapprove_level3: pre }) });
  notice(d.execution?.ok === false ? errorText(d.execution,"Approved operation failed.") : "Approval processed. Review the execution result below.", d.execution?.ok === false ? "error" : "info");
  showReport("permExecutionOut", d.execution || d);
  loadPermissions();
}
async function denyPerm(id) { await api(`/api/permissions/${id}/deny`, { method: "POST", body: "{}" }); loadPermissions(); }

// --- 17-20. Notifications, Logs, Settings, About ---
async function loadNotifications() {
  const d = await api("/api/notifications");
  $("notificationsList").innerHTML = (d.notifications || []).map((n) =>
    h`<div style="padding:8px 0;border-bottom:1px solid var(--line-soft)"><span class="badge ${n.priority === "critical" ? "danger" : n.priority === "warning" ? "warn" : "info"}">${n.priority}</span> <b>${n.title}</b> — ${n.message} <span class="metric-sub">(${n.created_at})</span></div>`
  ).join("") || '<div class="metric-sub">No notifications yet.</div>';
}
async function markNotificationsRead() { await api("/api/notifications/read", { method: "POST", body: "{}" }); loadNotifications(); }
async function loadLogs() { showReport("logsOut", await api("/api/logs")); }
async function loadSettings() {
  const d = await api("/api/settings");
  const c = d.config;
  $("setOllamaModel").value = c.ollama_model;
  try { const status=await api('/api/ai/status'); const models=status.ollama?.models || []; if(models.length) $('localModelOptions').replaceChildren(...models.map(m=>{const o=document.createElement('option');o.value=m;return o;})); } catch(e){ displayError(e); }
  $("setOpenRouterModel").value = c.openrouter_model;
  $("setOfflineOnly").checked = c.offline_only;
  $("setWhisperModel").value = c.whisper_model;
  $("setTtsRate").value = c.tts_rate;
  $("setDoctorMode").value = c.doctor_mode;
  $("setQuietHours").checked = c.quiet_hours_enabled;
}
async function saveSettings() {
  await api("/api/settings", {
    method: "POST",
    body: JSON.stringify({
      ollama_model: $("setOllamaModel").value,
      openrouter_model: $("setOpenRouterModel").value,
      offline_only: $("setOfflineOnly").checked,
      whisper_model: $("setWhisperModel").value,
      tts_rate: Number($("setTtsRate").value),
      doctor_mode: $("setDoctorMode").value,
      quiet_hours_enabled: $("setQuietHours").checked,
    }),
  });
  alert("Settings saved.");
  loadAiStatus();
}
async function saveOrKey() {
  if (!$("setOrKey").value.trim()) { notice("Enter an API key or use Remove Key.","warning"); return; }
  const d = await api("/api/ai/openrouter-key", { method: "POST", body: JSON.stringify({ api_key: $("setOrKey").value }) });
  $("setOrKey").value = "";
  alert(d.configured ? "OpenRouter key securely stored in Windows Credential Manager." : "OpenRouter key removed.");
  loadAiStatus();
}
async function loadAbout() { showReport("aboutOut", await api("/api/about")); }

async function removeOrKey(){if(!confirm('Remove saved OpenRouter API key?'))return;await api('/api/ai/openrouter-key',{method:'POST',body:JSON.stringify({api_key:''})});$('setOrKey').value='';notice('API key removed.');await loadAiStatus();}
function togglePassword(){ const input=$('newPasswordInput'); const visible=input.type==='password'; input.type=visible?'text':'password'; $('confirmPasswordInput').type=input.type; $('showPassword').textContent=visible?'Hide passwords':'Show passwords'; }
$('volSlider').addEventListener('input',()=>{$('volumeValue').textContent=$('volSlider').value+'% (pending)';});
$('brightSlider').addEventListener('input',()=>{$('brightnessValue').textContent=$('brightSlider').value+'% (pending)';});
window.addEventListener('pagehide',closeConnections);
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
init().catch(displayError);
