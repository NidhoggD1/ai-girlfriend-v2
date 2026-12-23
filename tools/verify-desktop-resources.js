const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('app/desktop-panel.html','utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
const nodes=new Map();
const node=()=>({textContent:'',disabled:false,append(){},replaceChildren(){}});
let status={state:'running',error:'',owned:true,services:{'语音合成':'就绪'},models:[],routing:'off',dot:'online',
 ttsResources:{gpuAllocator:{allocated_mib:1200,reserved_mib:1600,unused_reserved_mib:400},voicePromptCacheEntries:1,idleTrimSeconds:60,idleTrimCount:2}};
const ctx=vm.createContext({document:{getElementById(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id)},createElement:node},
 fetch:async()=>({ok:true,json:async()=>status}),setInterval(){},Date});
(async()=>{
 vm.runInContext(source,ctx);await ctx.refresh();
 assert.match(nodes.get('ttsResources').textContent,/1200 MiB/);
 assert.match(nodes.get('ttsResources').textContent,/1600 MiB/);
 assert.match(nodes.get('ttsResources').textContent,/60 秒/);
 delete status.ttsResources;await ctx.refresh();
 assert.match(nodes.get('ttsResources').textContent,/未提供 CUDA/);
 assert.doesNotMatch(nodes.get('ttsResources').textContent,/undefined/);
 console.log('Desktop TTS allocator scope, idle policy and unavailable-metrics fallback: PASS');
})().catch(e=>{console.error(e);process.exitCode=1});
