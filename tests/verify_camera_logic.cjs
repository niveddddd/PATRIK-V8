const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
let stop=0;const video={pause(){},srcObject:null};const elements={cameraVideo:video,cameraMessage:{},'page-camera':{classList:{contains:()=>true}}};const ctx=vm.createContext({$:id=>elements[id],clearTimeout(){},setTimeout(){},ESTOP_ACTIVE:false,signingOut:false,document:{hidden:false},console});vm.runInContext(fs.readFileSync('frontend/static/camera.js','utf8'),ctx);const run=s=>vm.runInContext(s,ctx);
assert.equal(run('cameraStats(new Uint8Array(64),null).brightness'),0);
assert.ok(Math.abs(run('cameraStats(new Uint8Array(64).fill(255),null).brightness')-255)<1e-8);
assert.ok(Math.abs(run('cameraStats(new Uint8Array(64).fill(255),[0,0,0,0]).change')-255)<1e-8);
ctx.trackStop=()=>stop++;run('cameraStream={getTracks:()=>[{stop:trackStop}]};cameraStop()');assert.equal(stop,1);assert.equal(video.srcObject,null);
assert.equal(run('cameraAllowed()'),true);ctx.ESTOP_ACTIVE=true;assert.equal(run('cameraAllowed()'),false);ctx.ESTOP_ACTIVE=false;ctx.document.hidden=true;assert.equal(run('cameraAllowed()'),false);
assert.match(run('cameraError({name:"NotAllowedError"})'),/permission denied/);assert.match(run('cameraError({name:"NotReadableError"})'),/busy/);console.log('PASS: dark/bright/changed sample metrics, stop tracks, Emergency Stop, hidden tab, camera permission/busy errors.');
