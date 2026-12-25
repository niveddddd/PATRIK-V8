// Isolated DOM-free unit tests for new presentation logic; does not perform Windows actions.
const vm=require('vm'),fs=require('fs'),assert=require('assert/strict'),path=require('path');
const prefs=new Map(),elements=new Map();
const get=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,textContent:'',innerHTML:'',disabled:false});return elements.get(id);};
const doc={documentElement:{dataset:{}},getElementById:get};
const ctx=vm.createContext({document:doc,localStorage:{getItem:k=>prefs.get(k),setItem:(k,v)=>prefs.set(k,v)},console,JSON,Number,Date});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/static/studio.js'),'utf8'),ctx);
const run=code=>vm.runInContext(code,ctx);
run('setStudioTheme("daylight")');assert.equal(doc.documentElement.dataset.theme,'daylight');assert.equal(get('studioTheme').value,'daylight');assert.equal(prefs.get('patrik_studio_theme'),'"daylight"');
run('setStudioTheme("<script>")');assert.equal(doc.documentElement.dataset.theme,'aurora');run('cycleStudioTheme()');assert.equal(doc.documentElement.dataset.theme,'midnight');
run('setStudioMotion(false)');assert.equal(doc.documentElement.dataset.motion,'off');assert.equal(get('studioMotion').checked,false);assert.equal(prefs.get('patrik_studio_motion'),'false');
assert.equal(run('studioPct(null)'),null);assert.equal(run('studioPct(0)'),0);assert.equal(run('studioPct(102)'),null);assert.equal(run('studioPct("4")'),null);assert.equal(run('studioNumber(undefined," GB")'),'Unavailable');assert.equal(run('studioNumber(0," MB")'),'0 MB');
assert.equal(run('studioMatches([{id:"voice",name:"Voice Assistant"},{id:"doctor",name:"System Doctor"}]," VOICE ").length'),1);
assert.equal(run('studioMatches([{id:"voice",name:"Voice Assistant"}],"none").length'),0);
assert.equal(run('studioFilterProcesses([{name:"z.exe",pid:10,ram_mb:20},{name:"a.exe",pid:11,ram_mb:100}],".exe","ram_mb")[0].pid'),11);
assert.equal(run('studioFilterProcesses([{name:"z.exe",pid:10},{name:"a.exe",pid:11}],"10","name")[0].pid'),10);
console.log('PASS: theme validation and persistence, cycling, animation preference, missing and zero values, page search, process filtering and sorting.');
