// Tests UI state transitions only, with a mocked DOM and no system access.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const base=path.join(__dirname,'../frontend/static');
const els=new Map();const get=id=>{if(!els.has(id))els.set(id,{textContent:'',dataset:{},addEventListener(){},classList:{toggle(name,on){this[name]=on;}}});return els.get(id);};
const doc={getElementById:get,documentElement:{dataset:{}},addEventListener(){}};
const ctx=vm.createContext({document:doc,window:{addEventListener(){}},navigator:{},console,localStorage:{getItem:()=> 'false'}});
vm.runInContext(fs.readFileSync(path.join(base,'app.js'),'utf8').replace(/init\(\)\.catch\(displayError\);\s*$/,''),ctx);
for(const [input,state] of [[{listening:true},'listening'],[{speaking:true},'speaking'],[{},'idle']]){
 ctx.input=input;vm.runInContext('updateVoiceOrb(input)',ctx);
 assert.equal(get('voiceOrb').dataset.state,state);assert.equal(get('voiceWave').dataset.state,state);assert.equal(get('voiceOrb').textContent,state.toUpperCase());assert.equal(get('voiceOrb').classList.active,state!=='idle');
}
vm.runInContext(fs.readFileSync(path.join(base,'motion-preference.js'),'utf8'),ctx);assert.equal(doc.documentElement.dataset.motion,'off');
ctx.localStorage.getItem=()=> 'true';vm.runInContext(fs.readFileSync(path.join(base,'motion-preference.js'),'utf8'),ctx);assert.equal(doc.documentElement.dataset.motion,'on');
console.log('PASS: listening/speaking/idle visual state, waveform state, saved login motion preference.');
