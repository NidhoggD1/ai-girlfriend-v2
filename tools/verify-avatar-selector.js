const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('app/ui/static/app.js','utf8');
const code=source.slice(source.indexOf('async function toggleLipsync()'),source.indexOf('// ── 音色'));
const element=()=>({disabled:false,textContent:'',value:'',replaceChildren(...items){this.items=items}});
const elements={avatarBackendSelect:element(),avatarBackendState:element(),avatarBackendNote:element(),
 applyAvatarBackend:element(),previewAvatarBackend:element(),lipsyncToggle:element()};
const state={config:{},lipsyncEnabled:false};let response;
const ctx=vm.createContext({state,elements,document:{createElement:element},localStorage:{setItem(){}},
 showToast(){},applyLipsyncToggle(){},fetch:async()=>response});
vm.runInContext(code,ctx);
(async()=>{
 const payload={selected:'none',state:'off',ready:false,options:[
  {id:'none',label:'纯语音',available:true},
  {id:'duix',label:'Duix · 非实时',available:true,realtime:false},
  {id:'live',label:'MuseTalk · 实时（实验，待接入）',available:false,realtime:true}]};
 ctx.renderAvatarBackend(payload);
 assert.match(elements.avatarBackendSelect.items[1].textContent,/非实时/);
 assert.equal(elements.avatarBackendSelect.items[2].disabled,true);
 assert.equal(elements.previewAvatarBackend.disabled,true);
 response={ok:false,json:async()=>({detail:'请先导入角色视频'})};
 await ctx.toggleLipsync();assert.equal(state.lipsyncEnabled,false);
 response={ok:true,json:async()=>({enabled:true})};
 await ctx.toggleLipsync();assert.equal(state.lipsyncEnabled,true);
 response={ok:true,json:async()=>payload};
 await ctx.applyAvatarBackendSelection();assert.equal(state.lipsyncEnabled,false);
 state.busy=true;await ctx.applyAvatarBackendSelection();assert.equal(state.backendSwitching,false);
 let release,starts=0,stops=0;
 const ok={ok:true,arrayBuffer:async()=>new ArrayBuffer(44)};
 const audioCtx=vm.createContext({Set,Uint8Array,DataView,Error,Math,fetch:()=>new Promise(r=>{release=r}),
  AudioContext:class{constructor(){this.state='running';this.currentTime=0;this.destination={}}
   async decodeAudioData(){return {duration:1}}
   createBufferSource(){return {connect(){},start(){starts++},stop(){stops++},addEventListener(){}}}
  }});
 vm.runInContext(source.slice(source.indexOf('class PcmStreamPlayer'),source.indexOf('const audioPlayer =')),audioCtx);
 const player=vm.runInContext('new PcmStreamPlayer()',audioCtx);
 await assert.rejects(()=>player.enqueueWavUrl('https://example.invalid/audio.wav'),/无效/);
 const pending=player.enqueueWavUrl('/media/audio/reply-'+'a'.repeat(32)+'.wav');
 player.stop();release(ok);await pending;assert.equal(starts,0,'Interrupted fallback must not start late');
 audioCtx.fetch=async()=>ok;
 await player.enqueueWavUrl('/media/audio/reply-'+'a'.repeat(32)+'.wav');assert.equal(starts,1);
 player.stop();assert.equal(stops,1);
 console.log('Avatar labels/selection, confirmed toggles, same-turn WAV fallback and cancellation: PASS');
})().catch(e=>{console.error(e);process.exitCode=1});
