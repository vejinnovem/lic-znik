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
  const urlKey='licznik.discovery.rtsp.v1';
  let savedTests=[], newestResult=null, historyLoaded=false;
  try { el('Url').value=localStorage.getItem(urlKey)||''; } catch {}
  el('Forget').onclick=()=>{try{localStorage.removeItem(urlKey);}catch{}el('Url').value='';el('Progress').textContent='Saved camera address removed.';};
  el('Remember').onchange=()=>{if(!el('Remember').checked){try{localStorage.removeItem(urlKey);}catch{}}};
  const name=()=>el('Region').value==='custom'?el('Custom').value.trim():el('Region').value;
  function showError(e){el('Progress').textContent=e.message||String(e);notice(e.message||String(e),true);}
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
    const url=el('Url').value.trim();
    await request('connect',{url});
    if(el('Remember').checked){try{localStorage.setItem(urlKey,url);}catch{showError(Error('Could not remember camera address.'));}}
    else el('Url').value='';
    if(picture)picture.close();picture=null;lastSeq=-1;redraw();el('Progress').textContent='Connecting camera…';
  });
  el('Disconnect').onclick=()=>perform(async()=>{await request('disconnect');picture=null;lastSeq=-1;redraw();});
  async function led(cmd){
    if(working)throw Error('Test running. Cancel it first.');
    el('LedStatus').textContent='Sending '+cmd+'…';
    try {
      await request('led',{command:cmd});
      el('LedStatus').textContent='Queued: '+cmd+' — see Serial monitor for firmware reply.';
    } catch(e) {el('LedStatus').textContent=e.message;throw e;}
  }
  async function quiet(){await request('quiet');el('Progress').textContent='STOP queued; waiting for quiet CAN status.';}
  el('Quiet').onclick=()=>perform(quiet);
  el('Reference').onclick=()=>perform(async()=>{if(working)throw Error('Test running.');await request('reference');el('Progress').textContent='E90 reference requested (background CAN enabled).';});
  const sourceLog=document.getElementById('log');let logScheduled=false;
  function mirrorLog(){if(logScheduled)return;logScheduled=true;requestAnimationFrame(()=>{logScheduled=false;if(!document.getElementById('discovery').classList.contains('active'))return;const target=el('Log');const top=target.scrollTop;target.replaceChildren(...Array.from(sourceLog.children).slice(-300).map(n=>n.cloneNode(true)));target.scrollTop=el('LogFollow').checked?target.scrollHeight:top;});}
  new MutationObserver(mirrorLog).observe(sourceLog,{childList:true});
  document.querySelector('nav button[data-tab="discovery"]').addEventListener('click',mirrorLog);
  el('LedOn').onclick=()=>perform(()=>led('CAMLED 1'));
  el('LedOff').onclick=()=>perform(()=>led('CAMLED 0'));
  el('LedPulse').onclick=()=>perform(()=>led('CAMLED PULSE 2000'));
  el('Rpm').onclick=()=>el('Command').value='RPM 2000';
  el('High').onclick=()=>el('Command').value='HIGHBEAM 1';
  el('Raw').onclick=()=>el('Command').value='TX 335 00 48 58';
  async function run(cmd){
    if(!el('Settle').reportValidity()||!el('Threshold').reportValidity())return;
    if(!regions.led)throw Error('Mark the sync LED first.');
    if(cmd.startsWith('TX ')&&!confirm('Send this raw CAN frame to the isolated cluster? Effects are not necessarily reversible.'))return;
    await request('test',{command:cmd,rois:regions,settle_ms:Number(el('Settle').value),threshold:Number(el('Threshold').value)});working=true;el('Progress').textContent='Starting test…';
  }
  el('Run').onclick=()=>perform(()=>run(el('Command').value.trim().toUpperCase()));
  el('Calibrate').onclick=()=>perform(()=>run('CALIBRATE'));
  el('Cancel').onclick=()=>perform(()=>request('cancel'));
  let gallerySession=null,galleryOffset=0,galleryIds=new Set(),gallerySaved=false;
  function resetGallery(){el('Gallery').replaceChildren();galleryIds=new Set();}
  function addGallery(r){
    if(!r.id||galleryIds.has(r.id))return;
    galleryIds.add(r.id);
    const card=document.createElement('article');card.className='discSweepRow';
    const title=document.createElement('div');title.className='discSweepTitle';
    const scores=Object.entries(r.scores||{}).sort((a,b)=>b[1].changed_pct-a[1].changed_pct);
    title.textContent=(r.partial_capture?'INCOMPLETE CAPTURE · ':'')+(r.trial_kind==='control'||r.command==='CALIBRATE'?'CONTROL — no test frame · ':r.trial_kind==='rapid'?'RANGE CANDIDATE · ':'')+r.command+' · '+r.latency_ms+' ms · '+(r.frames_analyzed==null?'':r.frames_analyzed+' frames · exposure '+r.exposure_changed_pct+'% · ')+scores.slice(0,4).map(([k,v])=>k+' '+Number(v.changed_pct).toFixed(2)+'%').join(' | ')+' · '+r.id;
    card.append(title);
    if(r.partial_capture||r.optical_warning){const note=document.createElement('p');note.className='hint';note.textContent=[r.partial_capture?r.error:null,r.optical_warning].filter(Boolean).join(' · ');card.append(note);}
    if(r.trial_kind==='rapid'){
      const details=document.createElement('details'),summary=document.createElement('summary'),pre=document.createElement('pre');
      summary.textContent='Attempted '+(r.tx_timeline||[]).length+'/'+(r.batch_commands||[]).length+' frames · '+(r.tx_failures||0)+' TX failures'+(r.tx_error?' · '+r.tx_error:'')+' · peak '+r.peak_offset_ms+' ms after optical rise';
      pre.textContent=(r.tx_timeline||[]).map(x=>(x.number?'#'+x.number+' · ':'')+x.offset_ms+'–'+(x.end_ms??'?')+' ms: '+x.command+' — '+(x.reply||x.error||'unconfirmed')).join('\n');
      details.append(summary,pre);card.append(details);
      if(r.pulse_mode){
        const pulses=document.createElement('p');pulses.className='hint';
        const rises=(r.led_edges||[]).filter(x=>x.on).length;
        pulses.textContent='Optical rises: '+rises+' (including start marker); expected '+((r.tx_timeline||[]).length+1)+'. Change events: '+(r.change_events||[]).length+'. Approximate alignment only; verify this range.';
        card.append(pulses);
        for(const e of r.change_events||[]){
          if(e.image_index==null)continue;
          const link=document.createElement('a');link.textContent='Change '+e.offset_ms+' ms ('+e.change_pct+'%)';link.href='/api/discovery/image/'+r.id+'/event-'+e.image_index;link.target='_blank';link.rel='noopener';link.style.marginRight='12px';card.append(link);
        }
      }
    }
    const grid=document.createElement('div');grid.className='discResults';
    for(const [label,name] of [['Before','before'],[r.heat_saved?'Peak reaction':'Marker detected','after'],[r.heat_saved?'Change exposure':'Absolute difference',r.heat_saved?'heat':'diff']]){
      const fig=document.createElement('figure'),cap=document.createElement('figcaption'),a=document.createElement('a'),img=document.createElement('img');
      const url='/api/discovery/image/'+r.id+'/'+name;
      cap.textContent=label;a.href=url;a.target='_blank';a.rel='noopener';img.src=url;img.loading='lazy';img.decoding='async';img.alt=label; a.append(img);fig.append(cap,a);grid.append(fig);
    }
    card.append(grid);
    if(r.heat_saved){const link=document.createElement('a');link.textContent='Peak-frame absolute difference';link.href='/api/discovery/image/'+r.id+'/diff';link.target='_blank';link.rel='noopener';card.append(link);}
    el('Gallery').append(card);
  }
  async function updateSweep(sw,analysis){
    const received=analysis?.received||0, processed=analysis?.processed||0,dropped=analysis?.dropped||0;
    el('AnalysisProgress').max=Math.max(1,received);el('AnalysisProgress').value=Math.min(received,processed);
    el('AnalysisCount').textContent=analysis?processed+' / '+received+' frames · '+dropped+' dropped':'Idle';
    if(!sw)return;
    if(gallerySession!==sw.id){gallerySession=sw.id;galleryOffset=0;gallerySaved=false;resetGallery();}
    const attempted=(sw.raw_frames_attempted||0)+(sw.current_tx_attempted||0),ok=(sw.raw_frames_ok||0)+(sw.current_tx_ok||0),failed=(sw.raw_frames_failed||0)+(sw.current_tx_failed||0);
    el('TxProgress').max=Math.max(1,sw.planned_raw_frames||0);el('TxProgress').value=attempted;
    el('TxCount').textContent=attempted+' / '+(sw.planned_raw_frames||0)+' · OK '+ok+' · failed '+failed;
    el('SweepProgress').max=Math.max(1,sw.total);el('SweepProgress').value=sw.completed;
    el('ObservationCount').textContent=sw.completed+' / '+sw.total+(sw.rapid?' blocks / controls':' tests');
    if(gallerySaved)return;
    const elapsed=sw.elapsed_s||0;
    const remaining=sw.state==='Running'&&sw.completed?Math.min(Math.max(0,sw.hours*3600-elapsed),Math.max(0,(sw.total-sw.completed)*elapsed/sw.completed)):null;
    el('SweepStatus').textContent=sw.state+' · '+(sw.mode||'cold')+' · '+sw.completed+'/'+sw.total+' · '+(sw.raw_hits??sw.hits)+(sw.rapid?' block candidates · ':' raw candidates · ')+(sw.control_hits||0)+' control candidates · '+Math.round(elapsed/60)+' min elapsed'+(remaining===null?'':' · estimated '+Math.ceil(remaining/60)+' min remaining')+(sw.current?' · '+sw.current:sw.failed_command?' · failed: '+sw.failed_command:'');
    el('Assessment').textContent=(sw.profile_verified?'E90 background verified. ':sw.quiet_verified?'Background CAN verified quiet. ':'Background verification pending. ')+('control '+(sw.control_completed||0)+'/'+(sw.control_total||0)+'; candidates '+(sw.control_hits||0)+'; max '+(sw.control_max_pct||0)+'%. Raw '+(sw.raw_completed||0)+'. ')+(sw.optical_warning?sw.optical_warning+' ':'')+(sw.partial_evidence?'Partial evidence saved; incomplete block not counted as completed. ':'')+(sw.control_warning?sw.control_warning+' ':'')+(sw.can_warning?'CAN: '+sw.can_warning+'. ':'')+(sw.rx_overflow_seen?'RX buffer overflow flagged (possibly latched); received-frame log may be incomplete. ':'')+(sw.health_stop?sw.health_stop+' ':'')+(sw.seconds_per_test==null?'':sw.seconds_per_test+' s/test · '+sw.hit_pct+'% visual candidates · marker '+sw.latency_ms+' ms. ')+(sw.assessment||'');
    if(galleryOffset<sw.hits){
      const f=await api('discovery/sweep/feed?offset='+galleryOffset);
      if(f.session===gallerySession){for(const r of f.results)addGallery(r);galleryOffset+=f.results.length;}
    }
  }
  el('Sweep').onclick=()=>perform(async()=>{
    for(const id of ['Settle','Threshold','Hours','Minimum','Baseline','QuietWait','Controls','BlockSize','Gap'])if(!el(id).reportValidity())return;
    if(!regions.led||Object.keys(regions).length<2)throw Error('Mark LED and at least one instrument region first.');
    const data={mode:el('Mode').value,controls:Number(el('Controls').value),strict_controls:el('StrictControls').checked,rapid:el('Strategy').value==='block',pulse_mode:false,block_size:Number(el('BlockSize').value),gap_ms:Number(el('Gap').value),first:el('First').value.trim(),last:el('Last').value.trim(),patterns:el('Patterns').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),hours:Number(el('Hours').value),minimum_pct:Number(el('Minimum').value),repeat_ms:Number(el('Repeat').value),baseline_ms:Number(el('Baseline').value),quiet_s:Number(el('QuietWait').value),settle_ms:Number(el('Settle').value),threshold:Number(el('Threshold').value),rois:regions};
    if(!data.mode.startsWith('control-')&&!confirm('Start experimental CAN sweep on an isolated bench cluster? Unknown frames can cause persistent changes.'))return;
    await request('sweep',data);working=true;gallerySession=null;gallerySaved=false;el('SweepStatus').textContent='Starting sweep…';
  });
  el('SweepStop').onclick=()=>perform(()=>request('cancel'));
  el('GallerySaved').onclick=()=>perform(async()=>{
    resetGallery();gallerySaved=true;
    let offset=0;
    while(true){
      const j=await api('discovery/history?offset='+offset),rows=j.results||[];
      for(const r of rows)addGallery(r);
      el('SweepStatus').textContent='Saved image results: '+galleryIds.size;
      offset+=rows.length;if(rows.length<200)break;
    }
  });
  function renderResult(result){
    el('Result').textContent=result?JSON.stringify(result,null,2):'No result.';
    el('Scores').replaceChildren();
    if(result){
      if(result.state==='Done'){
        const kind=result.command==='CALIBRATE'?'Calibration (no test CAN command)':'Test: '+result.command;
        el('Summary').textContent=kind+' · completed · marker latency '+result.latency_ms+' ms · LED '+result.led_off+' → '+result.led_on+(result.frames_analyzed==null?'':' · '+result.frames_analyzed+' frames · exposure '+result.exposure_changed_pct+'% · peak +'+result.peak_offset_ms+' ms')+' · saved '+result.id+(result.cleanup_warning?' · '+result.cleanup_warning:'')+(result.save_warning?' · '+result.save_warning:'');
        for(const [name,score] of Object.entries(result.scores||{}).sort((a,b)=>b[1].changed_pct-a[1].changed_pct)){
          const row=document.createElement('tr');
          for(const value of [name,Number(score.changed_pct).toFixed(2)+'%',Number(score.mean).toFixed(2),result.region_exposure_pct?.[name]==null?'—':Number(result.region_exposure_pct[name]).toFixed(2)+'%']){
            const cell=document.createElement('td');cell.textContent=value;row.append(cell);
          }
          el('Scores').append(row);
        }
      } else el('Summary').textContent=(result.error||result.state)+(result.cleanup_warning?' · '+result.cleanup_warning:'');
    } else el('Summary').textContent='No saved result.';
    el('AfterCaption').textContent=result?.heat_saved?'Peak reaction':'Marker detected';
    el('DiffCaption').textContent=result?.heat_saved?'Change exposure':'Absolute difference';
    const diffLink=el('PeakDiffLink');diffLink.hidden=!result?.heat_saved;
    if(result?.heat_saved)diffLink.href='/api/discovery/image/'+result.id+'/diff';else diffLink.removeAttribute('href');
    for(const [id,n] of [['Before','before'],['After','after'],['Diff',result?.heat_saved?'heat':'diff']]){
      const img=el(id),link=el(id+'Link');
      if(result?.id&&result.images_saved!==false){const url='/api/discovery/image/'+result.id+'/'+n;img.src=url;link.href=url;}
      else {img.removeAttribute('src');link.removeAttribute('href');}
    }
  }
  function showSelected(){const id=el('History').value;renderResult(id?savedTests.find(r=>r.id===id):(newestResult||savedTests[0]));}
  async function refreshHistory(){
    const j=await api('discovery/history');
    const selected=el('History').value;
    savedTests=j.results||[];
    el('History').replaceChildren(new Option('Latest result',''));
    for(const r of savedTests)el('History').append(new Option(r.id+' · '+r.command+' · '+r.latency_ms+' ms',r.id));
    if(savedTests.some(r=>r.id===selected))el('History').value=selected;
    el('HistoryCount').textContent=savedTests.length+' saved successful tests shown (latest 200). All files remain on disk.';
    historyLoaded=true;showSelected();
  }
  el('History').onchange=showSelected;
  el('RefreshHistory').onclick=()=>perform(refreshHistory);
  async function tick(){
    if(busy||!document.getElementById('discovery').classList.contains('active'))return;
    busy=true;
    try{
      const s=await api('discovery/state');working=s.busy;
      if(!historyLoaded)await refreshHistory();
      const d=s.camera_diagnostics||{};
      el('Status').textContent=s.camera+(s.age_ms===null?'':' · newest frame '+s.age_ms+' ms ago')+(d.decoded_fps==null?'':' · RTSP '+d.decoded_fps+' fps')+(d.analysis_fps==null?'':' · analysis '+d.analysis_fps+' fps')+(d.last_analysis_ms==null?'':' · '+d.last_analysis_ms+' ms/frame')+' · queue '+(d.queue_depth??0)+'/'+(d.queue_limit??8)+' · dropped '+(d.dropped_frames??0)+(s.camera!=='Live'&&picture?' · last image (not live)':'');
      for(const id of ['Connect','Disconnect','Run','Calibrate','LedOn','LedOff','LedPulse','Reset','Remove'])el(id).disabled=working;
      el('Cancel').disabled=!working;
      el('Quiet').disabled=working;el('Reference').disabled=working||!state.connected;
      el('CanMode').textContent=state.connected?('Firmware: BASE_TX='+ (state.status?.BASE_TX??'?')+' · '+(state.status?.BASE_TX==='0'?'built-in CAN stopped':state.status?.BASE_TX==='1'?'background CAN active':'awaiting status')+' · TX_OK='+ (state.status?.TX_OK??'?')+' · EFLG='+ (state.status?.EFLG??'?')):'Arduino not connected';
      el('Mode').disabled=working;el('Controls').disabled=working;el('StrictControls').disabled=working;el('Strategy').disabled=working;el('BlockSize').disabled=working;el('Gap').disabled=working;el('Sweep').disabled=working;el('SweepStop').disabled=!working||s.sweep?.state!=='Running';el('GallerySaved').disabled=working;
      await updateSweep(s.sweep,s.analysis_progress);
      if(s.result){
        if(s.busy)el('Progress').textContent=s.result.stage||'Running';
        else {
          const signature=JSON.stringify(s.result);
          if(signature!==lastResult){
            el('Progress').textContent=s.result.state==='Done'?'Test completed':(s.result.error||s.result.state);
            if(s.result.cleanup_warning)el('Progress').textContent+=' · '+s.result.cleanup_warning;
            lastResult=signature;
            newestResult=s.result;
            if(s.result.state==='Done'||s.result.state==='Sweep finished')await refreshHistory();
            else showSelected();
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
      } else if(s.camera==='Disconnected'&&picture){picture.close();picture=null;lastSeq=-1;redraw();}
    }catch(e){el('Status').textContent='Discovery unavailable';}
    finally{busy=false;}
  }
  save();setInterval(tick,250);tick();
})();
