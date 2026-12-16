'use strict';
(() => {
  const el=id=>document.getElementById('disc'+id);
  const canvas=el('Canvas'),ctx=canvas.getContext('2d');
  let regions=Object.create(null),picture=null,drag=null,working=false,lastResult='',lastSeq=-1,busy=false;
  try { const v=JSON.parse(localStorage.getItem('licznik.discovery.rois.v1')||'{}');
    if(v&&typeof v==='object'&&!Array.isArray(v)) for(const [k,a] of Object.entries(v)) {
      if(/^[A-Za-z0-9 _-]{1,40}$/.test(k)&&Array.isArray(a)&&a.length===4&&a.every(Number.isFinite)&&a.every(n=>n>=0&&n<=1)&&a[2]>=.005&&a[3]>=.005&&a[0]+a[2]<=1.000001&&a[1]+a[3]<=1.000001) regions[k]=a;
    }
  } catch {}
  const name=()=>el('Region').value==='custom'?el('Custom').value.trim():el('Region').value;
  function showError(e){el('Progress').textContent=e.message||String(e);}
  async function request(path,body) {
    const t=await fetch('/api/maintenance',{cache:'no-store'}).then(r=>r.json());
    const r=await fetch('/api/discovery/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Licznik-Token':t.token},body:JSON.stringify(body||{})});
    const j=await r.json();if(!r.ok)throw Error(j.error||r.status);return j;
  }
  async function perform(fn){try{await fn();}catch(e){showError(e);}}
  function redraw(){
    const w=canvas.width,h=canvas.height;
    ctx.fillStyle='#111418';ctx.fillRect(0,0,w,h);
    if(picture)ctx.drawImage(picture,0,0,w,h);
    else {ctx.font='20px system-ui';ctx.fillStyle='#a5adb7';ctx.fillText('Connect a camera to mark regions',24,40);}
    function rect(k,a){
      const [x,y,rw,rh]=a.map((n,i)=>n*(i%2?h:w));
      ctx.strokeStyle=k==='led'?'#ffb35a':'#77b7ff';ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=Math.max(2,w/500);ctx.strokeRect(x,y,rw,rh);
      ctx.font=Math.max(12,w/65)+'px system-ui';ctx.fillText(k,x+3,Math.max(14,y-4));
    }
    Object.entries(regions).forEach(([k,a])=>rect(k,a));
    if(drag)rect(name()||'custom',box(drag.a,drag.b));
  }
  function box(a,b){return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.abs(a[0]-b[0]),Math.abs(a[1]-b[1])];}
  function point(e){const r=canvas.getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))];}
  function save(){
    try{localStorage.setItem('licznik.discovery.rois.v1',JSON.stringify(regions));}catch{}
    el('Regions').replaceChildren();
    for(const k of Object.keys(regions)){const item=document.createElement('button');item.textContent=k;item.type='button';item.onclick=()=>{
      const preset=[...el('Region').options].some(o=>o.value===k&&k!=='custom');
      el('Region').value=preset?k:'custom';el('Custom').hidden=preset;if(!preset)el('Custom').value=k;
    };el('Regions').append(item);}
    redraw();
  }
  canvas.addEventListener('pointerdown',e=>{
    if(!picture||working||e.button!==0)return;
    const k=name();if(!/^[A-Za-z0-9 _-]{1,40}$/.test(k)||(!Object.hasOwn(regions,k)&&Object.keys(regions).length>=32)){showError(Error('Enter a valid region name (max 32 regions).'));return;}
    drag={a:point(e),b:point(e),key:k};canvas.setPointerCapture(e.pointerId);redraw();
  });
  canvas.addEventListener('pointermove',e=>{if(drag){drag.b=point(e);redraw();}});
  canvas.addEventListener('pointerup',e=>{if(!drag)return;const a=box(drag.a,point(e));const k=drag.key;drag=null;if(a[2]>=.005&&a[3]>=.005){regions[k]=a;save();}else redraw();});
  canvas.addEventListener('pointercancel',()=>{drag=null;redraw();});
  el('Region').onchange=()=>{el('Custom').hidden=el('Region').value!=='custom';};
  el('Remove').onclick=()=>{if(!working){delete regions[name()];save();}};
  el('Reset').onclick=()=>{if(!working&&confirm('Clear all marked regions?')){regions=Object.create(null);save();}};
  el('Connect').onclick=()=>perform(async()=>{
    await request('connect',{url:el('Url').value.trim()});el('Url').value='';picture=null;lastSeq=-1;redraw();el('Progress').textContent='Connecting camera…';
  });
  el('Disconnect').onclick=()=>perform(async()=>{await request('disconnect');picture=null;lastSeq=-1;redraw();});
  async function led(cmd){if(working)throw Error('Test running.');if(!el('Bench').checked)throw Error('Confirm isolated bench cluster.');
    if(!state.connected||state.mock||state.beam?.enabled||state.demo)throw Error('Connect real Arduino; stop telemetry and demo first.');
    await api('commands',{commands:[cmd]});el('Progress').textContent='Queued: '+cmd+' (check Serial monitor and image).';}
  el('LedOn').onclick=()=>perform(()=>led('CAMLED 1'));
  el('LedOff').onclick=()=>perform(()=>led('CAMLED 0'));
  el('LedPulse').onclick=()=>perform(()=>led('CAMLED PULSE 2000'));
  el('Rpm').onclick=()=>el('Command').value='RPM 2000';
  el('High').onclick=()=>el('Command').value='HIGHBEAM 1';
  el('Raw').onclick=()=>el('Command').value='TX 335 00 48 58';
  async function run(cmd){if(!el('Bench').checked)throw Error('Confirm isolated bench cluster.');
    if(!el('Settle').reportValidity()||!el('Threshold').reportValidity())return;
    if(!regions.led)throw Error('Mark the sync LED first.');
    if(cmd.startsWith('TX ')&&!confirm('Send this raw CAN frame to the isolated cluster? Effects are not necessarily reversible.'))return;
    await request('test',{command:cmd,rois:regions,settle_ms:Number(el('Settle').value),threshold:Number(el('Threshold').value),bench:true});working=true;el('Progress').textContent='Starting test…';
  }
  el('Run').onclick=()=>perform(()=>run(el('Command').value.trim().toUpperCase()));
  el('Calibrate').onclick=()=>perform(()=>run('CALIBRATE'));
  el('Cancel').onclick=()=>perform(()=>request('cancel'));
  async function tick(){
    if(busy||!document.getElementById('discovery').classList.contains('active'))return;
    busy=true;
    try{
      const s=await api('discovery/state');working=s.busy;
      el('Status').textContent=s.camera+(s.age_ms===null?'':' · newest frame '+s.age_ms+' ms ago');
      for(const id of ['Connect','Disconnect','Run','Calibrate','LedOn','LedOff','LedPulse','Reset','Remove'])el(id).disabled=working;
      el('Cancel').disabled=!working;
      if(s.result){
        if(s.busy)el('Progress').textContent=s.result.stage||'Running';
        else {
          const signature=JSON.stringify(s.result);
          if(signature!==lastResult){
            el('Progress').textContent=s.result.state==='Done'?'Test completed':(s.result.error||s.result.state);
            if(s.result.cleanup_warning)el('Progress').textContent+=' · '+s.result.cleanup_warning;
            lastResult=signature;
            el('Result').textContent=JSON.stringify(s.result,null,2);
            for(const [id,n] of [['Before','before'],['After','after'],['Diff','diff']]){
              const img=el(id),link=el(id+'Link');
              if(s.result.id){const url='/api/discovery/image/'+s.result.id+'/'+n;img.src=url;link.href=url;}
              else{img.removeAttribute('src');link.removeAttribute('href');}
            }
          }
        }
      }
      if(s.camera==='Live'&&s.seq!==lastSeq){
        const res=await fetch('/api/discovery/preview?seq='+s.seq,{cache:'no-store'});
        if(res.ok){
          const bitmap=await createImageBitmap(await res.blob());
          if(picture)picture.close();picture=bitmap;lastSeq=s.seq;
          if(canvas.width!==bitmap.width||canvas.height!==bitmap.height){canvas.width=bitmap.width;canvas.height=bitmap.height;}
          redraw();
        }
      } else if(s.camera!=='Live'&&picture){picture.close();picture=null;lastSeq=-1;redraw();}
    }catch(e){el('Status').textContent='Discovery unavailable';}
    finally{busy=false;}
  }
  save();setInterval(tick,250);tick();
})();
