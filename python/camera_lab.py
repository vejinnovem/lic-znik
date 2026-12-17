"""Bench-only camera acquisition and optical marker test for lic-znik."""
import json, os, pathlib, re, shutil, threading, time, uuid
from urllib.parse import urlsplit
from collections import deque

class PeakCapture:
    """Observe decoded frames and accumulate a change exposure inside marked ROIs."""
    def __init__(self, base, regions, low, threshold, start, pulse_mode=False):
        self.base=base
        self.regions=regions
        self.low=low
        self.threshold=threshold
        self.start=start
        self.lock=threading.Lock()
        self.rise=None
        self.fall=None
        self.off_requested=False
        self.pulse_mode=pulse_mode
        self.end_elapsed=None
        self.led_edges=[]
        self.observed_on=False
        self.frame_observations=[]
        self.previous_frame=None
        self.change_events=[]
        self.event_images=[]
        self.event_threshold=0
        self.led_on=None
        self.led_peak=None
        self.led_last=None
        self.fall_min=None
        self.fall_limit=None
        self.fall_samples=0
        self.below=0
        self.best=None
        self.best_key=(-1,-1)
        self.best_scores={}
        self.region_peaks={}
        self.best_stamp=None
        self.frames=0
        self.error=None
        self.sealed=False
        self.input_frames=0
        self.dropped_frames=0
        self.processed_frames=0
        self.processing_ms=0.0
        self.processing_max_ms=0.0
        import numpy as np
        self.mask=np.zeros(base.shape[:2],dtype=np.uint8)
        for name,box in regions.items():
            if name!='led': CameraLab.crop(self.mask,box)[:]=1
        CameraLab.crop(self.mask,regions['led'])[:]=0
        self.counts=np.zeros(base.shape[:2],dtype=np.uint32)

    def observe(self, frame, stamp):
        import cv2
        with self.lock:
            if self.sealed or self.error or self.fall is not None: return
            try:
                if frame.shape!=self.base.shape: raise ValueError('Camera resolution changed.')
                bright=CameraLab.brightness(frame,self.regions['led'])
                self.led_last=bright
                if self.rise is None:
                    if bright<self.low+self.threshold: return
                    self.rise=stamp
                    self.led_on=bright
                    self.led_peak=bright
                if self.pulse_mode:
                    self.led_peak=max(self.led_peak,bright)
                    limit=self.low+max(self.threshold/2,0.25*(self.led_on-self.low))
                    on=bright>limit if self.observed_on else bright>=self.low+self.threshold
                    if on!=self.observed_on:
                        self.observed_on=on
                        self.led_edges.append(dict(offset_ms=round((stamp-self.rise)*1000),on=on))
                if not self.off_requested or (self.pulse_mode and (self.end_elapsed is None or stamp<self.rise+self.end_elapsed+.35)):
                    self.led_peak=max(self.led_peak,bright)
                else:
                    self.fall_samples+=1
                    self.fall_min=bright if self.fall_min is None else min(self.fall_min,bright)
                    # A relative threshold tolerates exposure drift while retaining hysteresis.
                    self.fall_limit=self.low+max(self.threshold/2,0.25*(self.led_on-self.low))
                    if bright<=self.fall_limit:
                        self.below+=1
                        if self.below>=2:
                            self.fall=stamp
                            return
                        return
                    self.below=0
                # One full image difference per decoded frame; use the same
                # threshold as the original changed-pixel detector.
                d=CameraLab.max_diff(self.base,frame)
                d[self.mask==0]=0
                self.counts+=(d>=25)
                scores={}
                for name,box in self.regions.items():
                    if name=='led': continue
                    roi=CameraLab.crop(d,box)
                    scores[name]=dict(mean=round(cv2.mean(roi)[0],2),changed_pct=round(100*cv2.countNonZero(cv2.compare(roi,25,cv2.CMP_GE))/roi.size,2))
                    previous=self.region_peaks.get(name,0)
                    self.region_peaks[name]=max(previous,scores[name]['changed_pct'])
                key=(max((v['changed_pct'] for v in scores.values()),default=0),
                     max((v['mean'] for v in scores.values()),default=0))
                self.frames+=1
                if self.pulse_mode:
                    offset=round((stamp-self.rise)*1000)
                    event_pct=0.0
                    if self.previous_frame is not None:
                        delta=CameraLab.max_diff(self.previous_frame,frame)
                        delta[self.mask==0]=0
                        event_pct=max((CameraLab.changed_pct(CameraLab.crop(delta,box)) for name,box in self.regions.items() if name!='led'),default=0)
                    self.frame_observations.append(dict(offset_ms=offset,led=self.observed_on,changed_pct=key[0],step_change_pct=event_pct))
                    if self.event_threshold>0 and event_pct>=self.event_threshold:
                        event=dict(offset_ms=offset,change_pct=event_pct)
                        if len(self.event_images)<8:
                            event['image_index']=len(self.event_images)
                            self.event_images.append(frame.copy())
                        self.change_events.append(event)
                    self.previous_frame=frame
                if key>self.best_key:
                    self.best_key=key
                    self.best=frame.copy()
                    self.best_scores=scores
                    self.best_stamp=stamp
            except Exception as e:
                self.error=str(e)

    def seal(self):
        with self.lock: self.sealed=True

    def state(self):
        with self.lock:
            if self.error: raise ValueError(self.error)
            return self.rise,self.fall

    def mark_off(self, elapsed=None):
        with self.lock:
            self.end_elapsed=elapsed
            self.off_requested=True

    def pulse_diagnostics(self):
        with self.lock:
            return dict(led_edges=list(self.led_edges),frame_observations=list(self.frame_observations),change_events=[dict(x) for x in self.change_events])

    def diagnostics(self):
        with self.lock:
            vals=dict(led_off=self.low,led_on=self.led_on,led_peak=self.led_peak,led_last=self.led_last,fall_min=self.fall_min,fall_limit=self.fall_limit)
            return dict(**{k:round(v,1) if v is not None else None for k,v in vals.items()},fall_samples=self.fall_samples,frames_analyzed=self.frames,rise_seen=self.rise is not None,fall_seen=self.fall is not None,input_frames=self.input_frames,dropped_frames=self.dropped_frames,processed_frames=self.processed_frames,analysis_mean_ms=round(self.processing_ms/max(1,self.processed_frames),2),analysis_max_ms=round(self.processing_max_ms,2),analysis_error=self.error)

    def result(self, allow_partial=False):
        with self.lock:
            if self.error and not allow_partial: raise ValueError(self.error)
            if self.best is None or self.rise is None or (self.fall is None and not allow_partial):
                raise ValueError('Incomplete optical capture.')
            import cv2
            import numpy as np
            exposure={}
            for name,box in self.regions.items():
                if name=='led': continue
                roi=CameraLab.crop(self.counts,box)
                exposure[name]=round(float((roi>0).mean()*100),2)
            # Fixed frequency scale with square-root emphasis for brief events.
            # A pixel seen changing only once is still visible; unchanged stays black.
            level=np.where(self.counts>0,64+191*np.sqrt(self.counts/max(1,self.frames)),0).astype(np.uint8)
            heat=cv2.applyColorMap(level,cv2.COLORMAP_TURBO)
            heat[self.counts==0]=0
            return (self.best,self.best_scores,self.region_peaks,self.frames,
                    round((self.rise-self.start)*1000), self.led_on,
                    round((self.best_stamp-self.rise)*1000), exposure,heat)

class CameraLab:
    def __init__(self, root, require_existing=False):
        self.root=pathlib.Path(root)
        self.require_existing=require_existing
        self.lock=threading.RLock()
        self.condition=threading.Condition(self.lock)
        self.generation=0
        self.thread=None
        self.frame=None
        self.seq=0
        self.when=0
        self.state='Disconnected'
        self.busy=False
        self.cancel=threading.Event()
        self.result=None
        self.sweep=None
        self.sweep_hits=[]
        self.capture=None
        self.analysis_queue=deque()
        self.analysis_queue_limit=8
        self.decode_times=deque(maxlen=60)
        self.analysis_times=deque(maxlen=60)
        self.analysis_dropped=0
        self.last_read_ms=None
        self.last_analysis_ms=None
        self.camera_error=None
        self.preview_lock=threading.Lock()
        self.preview_cache=None

    def camera_diagnostics(self):
        with self.lock:
            def fps(times):
                return round((len(times)-1)/(times[-1]-times[0]),2) if len(times)>1 and times[-1]>times[0] else None
            return dict(camera_state=self.state,decoded_fps=fps(self.decode_times),analysis_fps=fps(self.analysis_times),
                        frame_age_ms=round((time.monotonic()-self.when)*1000) if self.frame is not None else None,
                        queue_depth=len(self.analysis_queue),queue_limit=self.analysis_queue_limit,
                        dropped_frames=self.analysis_dropped,last_read_ms=self.last_read_ms,
                        last_analysis_ms=self.last_analysis_ms,camera_error=self.camera_error)

    def offer_analysis(self, capture, frame, stamp):
        # Caller holds condition lock. Never block RTSP read on capture.lock.
        capture.input_frames+=1
        if len(self.analysis_queue)>=self.analysis_queue_limit:
            old,_,_=self.analysis_queue.popleft()
            old.dropped_frames+=1
            self.analysis_dropped+=1
        self.analysis_queue.append((capture,frame,stamp))

    def analyzer(self, g):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: g!=self.generation or self.analysis_queue)
                if g!=self.generation: return
                capture,frame,stamp=self.analysis_queue.popleft()
                if capture is not self.capture: continue
            start=time.monotonic()
            capture.observe(frame,stamp)
            elapsed=(time.monotonic()-start)*1000
            with self.condition:
                if g!=self.generation: return
                capture.processed_frames+=1
                capture.processing_ms+=elapsed
                capture.processing_max_ms=max(capture.processing_max_ms,elapsed)
                self.last_analysis_ms=round(elapsed,2)
                self.analysis_times.append(time.monotonic())
                self.condition.notify_all()

    def attach_capture(self,capture):
        with self.condition:
            self.analysis_queue.clear()
            self.analysis_times.clear()
            self.last_analysis_ms=None
            self.capture=capture

    def detach_capture(self,capture):
        with self.condition:
            if self.capture is capture:
                self.capture=None
                # Queued frames no longer belong to a live observation.
                self.analysis_queue.clear()
        if capture is not None: capture.seal()

    def ensure_storage(self):
        if self.require_existing:
            if not self.root.is_dir(): raise OSError('Discovery storage unavailable: '+str(self.root))
        else:
            self.root.mkdir(parents=True,exist_ok=True)

    def run_folder(self, session):
        self.ensure_storage()
        folder=self.root/('sweep-'+session if session else 'manual')
        folder.mkdir(exist_ok=True)
        return folder

    def append_result(self, result):
        folder=self.run_folder(result.get('session'))
        with (folder/'results.jsonl').open('a',encoding='utf-8') as fp:
            fp.write(json.dumps(result,ensure_ascii=False)+'\n')
            fp.flush()

    @staticmethod
    def normalize_url(url):
        if not isinstance(url,str) or len(url)>2048:
            raise ValueError('Enter an RTSP URL.')
        url=url.strip()
        p=urlsplit(url)
        if p.scheme not in ('rtsp','rtsps','rtspt') or not p.hostname:
            raise ValueError('Only RTSP/RTSPS/RTSPT URLs are accepted.')
        # VLC-style RTSPT is RTSP with interleaved TCP transport.
        if p.scheme=='rtspt': url='rtsp'+url[url.index(':'):]
        return url

    def connect(self, url):
        url=self.normalize_url(url)
        # Use TCP by default; administrators may override FFmpeg options
        # before starting lic-znik for cameras requiring UDP.
        os.environ.setdefault('OPENCV_FFMPEG_CAPTURE_OPTIONS','rtsp_transport;tcp')
        try:
            import cv2
        except ImportError:
            raise ValueError('OpenCV missing. Run CAMERA.bat.')
        with self.condition:
            if self.busy: raise ValueError('Test running.')
            self.generation+=1
            g=self.generation
            self.frame=None
            self.analysis_queue.clear()
            self.decode_times.clear()
            self.analysis_times.clear()
            self.analysis_dropped=0
            self.last_read_ms=None
            self.last_analysis_ms=None
            self.camera_error=None
            self.state='Connecting'
            threading.Thread(target=self.analyzer,args=(g,),daemon=True).start()
            self.thread=threading.Thread(target=self.reader,args=(cv2,url,g),daemon=True)
            self.thread.start()

    def reader(self, cv2, url, g):
        cap=None
        failure='Could not open RTSP stream (check URL, credentials, port and TCP transport)'
        try:
            cap=cv2.VideoCapture(url,cv2.CAP_FFMPEG,[cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,10000,cv2.CAP_PROP_READ_TIMEOUT_MSEC,5000])
            if not cap.isOpened(): raise RuntimeError()
            failure='RTSP opened but no video frames received, or stream disconnected'
            while True:
                with self.lock:
                    if g!=self.generation: return
                read_start=time.monotonic()
                ok,frame=cap.read()
                read_end=time.monotonic()
                if not ok or frame is None: raise RuntimeError('RTSP read returned no frame')
                with self.condition:
                    if g!=self.generation: return
                    self.seq+=1
                    self.frame=frame
                    self.when=read_end
                    self.last_read_ms=round((read_end-read_start)*1000,2)
                    self.decode_times.append(read_end)
                    capture=self.capture
                    self.state='Live'
                    if capture is not None: self.offer_analysis(capture,frame,read_end)
                    self.condition.notify_all()
        except Exception as e:
            with self.condition:
                if g==self.generation:
                    self.state=failure
                    # Avoid persisting RTSP URLs or credentials from backend exceptions.
                    self.camera_error=dict(kind=type(e).__name__,reason=failure,last_read_ms=self.last_read_ms)
                    self.condition.notify_all()
        finally:
            if cap is not None: cap.release()

    def disconnect(self):
        with self.condition:
            if self.busy: raise ValueError('Cancel test first.')
            self.generation+=1
            self.frame=None
            self.analysis_queue.clear()
            self.camera_error=None
            self.state='Disconnected'
            self.condition.notify_all()

    def snapshot(self):
        with self.lock:
            capture=self.capture
            analysis=dict(received=capture.input_frames,processed=capture.processed_frames,dropped=capture.dropped_frames) if capture else None
            return dict(analysis_progress=analysis,camera=self.state,seq=self.seq,age_ms=round((time.monotonic()-self.when)*1000) if self.frame is not None else None,busy=self.busy,result=self.result,sweep=dict(self.sweep) if self.sweep else None,camera_diagnostics=self.camera_diagnostics())

    def latest(self):
        with self.lock:
            if self.state!='Live' or self.frame is None or time.monotonic()-self.when>3:
                raise ValueError('No fresh camera frame.')
            return self.seq,self.when,self.frame.copy()

    def jpeg(self):
        import cv2
        with self.preview_lock:
            seq,_,frame=self.latest()
            if self.preview_cache is not None and self.preview_cache[0]==seq:
                return self.preview_cache[1]
            h,w=frame.shape[:2]
            if w>960: frame=cv2.resize(frame,(960,max(1,round(h*960/w))),interpolation=cv2.INTER_AREA)
            ok,data=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,80])
            if not ok: raise ValueError('JPEG encoding failed.')
            self.preview_cache=(seq,data.tobytes())
            return self.preview_cache[1]

    def next_frame(self, seq, deadline, g):
        with self.condition:
            while True:
                if self.cancel.is_set(): raise ValueError('Cancelled.')
                if g!=self.generation or self.state!='Live': raise ValueError('Camera disconnected.')
                left=deadline-time.monotonic()
                if left<=0: raise ValueError('Camera/marker timeout.')
                if self.frame is not None and self.seq>seq and time.monotonic()-self.when<3:
                    return self.seq,self.when,self.frame.copy()
                self.condition.wait(min(left,.15))

    @staticmethod
    def rois(value):
        if not isinstance(value,dict) or 'led' not in value or len(value)>32:
            raise ValueError('Mark the LED ROI first (max 32 regions).')
        result={}
        for name,box in value.items():
            if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9 _-]{1,40}',name) or not isinstance(box,list) or len(box)!=4:
                raise ValueError('Invalid ROI.')
            if any(type(x) not in (int,float) or not 0<=x<=1 for x in box):
                raise ValueError('Invalid ROI coordinates.')
            x,y,w,h=box
            if w<.005 or h<.005 or x+w>1.000001 or y+h>1.000001:
                raise ValueError('ROI too small or outside image.')
            result[name]=box
        return result

    @staticmethod
    def max_diff(a,b):
        import cv2
        x,y,z=cv2.split(cv2.absdiff(a,b))
        return cv2.max(cv2.max(x,y),z)

    @staticmethod
    def changed_pct(roi):
        import cv2
        return round(100*cv2.countNonZero(cv2.compare(roi,25,cv2.CMP_GE))/roi.size,2)

    @staticmethod
    def crop(frame, box):
        h,w=frame.shape[:2]
        x,y,a,b=box
        x1,y1=int(x*w),int(y*h)
        x2,y2=min(w,max(x1+1,round((x+a)*w))),min(h,max(y1+1,round((y+b)*h)))
        return frame[y1:y2,x1:x2]

    @classmethod
    def brightness(cls, frame, box):
        # Max colour channel detects saturated red/green LEDs as well as white.
        return float(cls.crop(frame,box).max(axis=2).mean())

    @staticmethod
    def command(raw, cold=False):
        if not isinstance(raw,str): raise ValueError('Invalid command.')
        raw=' '.join(raw.upper().split())
        if raw in ('CALIBRATE','HIGHBEAM 0','HIGHBEAM 1'): return raw
        if re.fullmatch(r'RPM [0-9]{1,4}',raw) and int(raw.split()[1])<=6000: return raw
        if re.fullmatch(r'TX [0-9A-F]{1,3}( [0-9A-F]{2}){0,8}',raw):
            fid=int(raw.split()[1],16)
            if fid<0x700 and (cold or fid not in (0x130,0x0AA,0x1A6,0x349,0x19E,0x0C0,0x0D7,0x1FB,0x1D0,0x1D2)):
                return raw
        raise ValueError('Use CALIBRATE, RPM 0..6000, HIGHBEAM 0/1 or a standard TX frame below 0x700 with 0–8 data bytes (reserved IDs allowed only in cold sweep).')

    def start(self, bridge, data):
        import cv2
        regions=self.rois(data.get('rois'))
        cmd=self.command(data.get('command'))
        settle=data.get('settle_ms',1000)
        threshold=data.get('threshold',20)
        if type(settle) is not int or not 0<=settle<=5000 or type(threshold) is not int or not 3<=threshold<=150:
            raise ValueError('Invalid settle time or brightness threshold.')
        with bridge.lock:
            with self.lock:
                if self.busy: raise ValueError('Test already running.')
                if not bridge.port or bridge.mock or bridge.beam.sock or bridge.demo or bridge.queue or bridge.maintenance:
                    raise ValueError('Connect physical Arduino, stop telemetry/demo, and wait for queue to empty.')
                self.ensure_storage()
                self.latest()
                bridge.lab_active=True
                self.busy=True
                self.cancel.clear()
                self.result={'state':'Running','stage':'Preparing'}
                g=self.generation
        threading.Thread(target=self.run,args=(bridge,cmd,regions,settle,threshold,g),daemon=True).start()

    # Cyclic IDs emitted by NORMAL (including ADD slots) must not be fuzzed concurrently.
    PROFILE_IDS=frozenset((0x130,0x0AA,0x1A6,0x349,0x19E,0x0C0,0x0D7,0x1FB,0x1D0,0x1D2,0x39E,0x0C4,0x12F,0x381,0x1F6,0x21A,0x34F,0x202,0x592))

    @staticmethod
    def expand_patterns(patterns):
        if not isinstance(patterns,list) or not 1<=len(patterns)<=32:
            raise ValueError('Enter 1–32 payload templates.')
        expanded=[]
        seen=set()
        for pattern in patterns:
            if not isinstance(pattern,str): raise ValueError('Invalid payload.')
            p=' '.join(pattern.upper().split())
            m=re.fullmatch(r'([0-9A-F]{2})([+*])',p)
            walk=re.fullmatch(r'WALK(?: ([1-8]))?',p)
            byte_scan=re.fullmatch(r'BYTE ([1-8]) ([1-8])',p)
            if walk:
                lengths=[int(walk.group(1))] if walk.group(1) else range(1,9)
                values=[]
                for n in lengths:
                    for pos in range(n):
                        for bit in range(8):
                            for fill in (0,255):
                                raw=[fill]*n
                                raw[pos]^=1<<bit
                                values.append(' '.join(f'{v:02X}' for v in raw))
            elif byte_scan:
                n,pos=map(int,byte_scan.groups())
                if pos>n: raise ValueError('BYTE position must be within its DLC.')
                values=[]
                for v in range(256):
                    raw=[0]*n
                    raw[pos-1]=v
                    values.append(' '.join(f'{x:02X}' for x in raw))
            elif p=='EMPTY':
                values=['']
            elif m:
                byte,op=m.groups()
                values=[' '.join([byte]*n if op=='*' else [byte]+['00']*(n-1)) for n in range(1,9)]
            elif re.fullmatch(r'[0-9A-F]{2}( [0-9A-F]{2}){0,7}',p):
                values=[p]
            else:
                raise ValueError('Use EMPTY, XX*, XX+, WALK [DLC], BYTE DLC position, or literal hex bytes.')
            for value in values:
                if value not in seen:
                    expanded.append(value); seen.add(value)
                    if len(expanded)>4096: raise ValueError('Maximum 4096 unique payloads per ID.')
        # Interleave DLCs, rather than testing all templates of one kind first.
        return sorted(expanded,key=lambda x:len(x.split()))

    @staticmethod
    def sweep_ids(data):
        ranges=data.get('ranges','')
        if not isinstance(ranges,str) or len(ranges)>512: raise ValueError('Invalid ID ranges.')
        if ranges.strip():
            parts=re.split(r'[\s,;]+',ranges.strip())
        else:
            first,last=data.get('first'),data.get('last')
            if not isinstance(first,str) or not isinstance(last,str): raise ValueError('Enter hexadecimal start/end IDs.')
            parts=[first+'-'+last]
        ids=set()
        for part in parts:
            m=re.fullmatch(r'([0-9A-Fa-f]{1,3})(?:-([0-9A-Fa-f]{1,3}))?',part)
            if not m: raise ValueError('Use hexadecimal IDs or ranges, e.g. 12E-131,21A-21B.')
            first=int(m.group(1),16)
            last=int(m.group(2) or m.group(1),16)
            if not 0<=first<=last<=0x6FF: raise ValueError('Use IDs 000–6FF.')
            ids.update(range(first,last+1))
        return sorted(ids)

    @classmethod
    def sweep_plan(cls, data):
        mode=data.get('mode','profile')
        if mode not in ('profile','cold','control-profile','control-cold'): raise ValueError('Invalid sweep mode.')
        controls=data.get('controls',3)
        if type(controls) is not int or not 1<=controls<=100: raise ValueError('Use 1–100 control trials.')
        if mode.startswith('control-'): return ['CALIBRATE']*controls
        clean=cls.expand_patterns(data.get('patterns'))
        ids=[fid for fid in cls.sweep_ids(data) if mode!='profile' or fid not in cls.PROFILE_IDS]
        if len(ids)*len(clean)>500000: raise ValueError('Plan exceeds 500000 commands; narrow the ID ranges or payloads.')
        commands=[]
        for fid in ids:
            for payload in clean:
                commands.append(cls.command(('TX %03X'%fid+(' '+payload if payload else '')),cold=mode=='cold'))
        if not commands: raise ValueError('No eligible CAN IDs in range.')
        return commands

    @staticmethod
    def rapid_groups(commands, size, align_ids=False):
        if type(size) is not int or not 2<=size<=32: raise ValueError('Rapid block: 2–32 frames.')
        if not align_ids: return [commands[i:i+size] for i in range(0,len(commands),size)]
        groups=[]
        for command in commands:
            if not groups or len(groups[-1])>=size or groups[-1][0].split()[1]!=command.split()[1]: groups.append([])
            groups[-1].append(command)
        return groups

    def start_sweep(self, bridge, data):
        import cv2
        regions=self.rois(data.get('rois'))
        if len(regions)<2: raise ValueError('Mark at least one instrument region as well as LED.')
        commands=self.sweep_plan(data)
        mode=data.get('mode','profile')
        controls=data.get('controls',3)
        strict_controls=data.get('strict_controls',False)
        if type(strict_controls) is not bool: raise ValueError('Invalid strict control setting.')
        rapid=data.get('rapid',False)
        pulse_mode=data.get('pulse_mode',False)
        if type(pulse_mode) is not bool: raise ValueError('Invalid pulse mode.')
        if pulse_mode: rapid=True
        block_size=data.get('block_size',16)
        gap_ms=data.get('gap_ms',50)
        if type(rapid) is not bool: raise ValueError('Invalid rapid mode.')
        if type(gap_ms) is not int or not 25<=gap_ms<=100: raise ValueError('Rapid spacing: 25–100 ms.')
        if type(block_size) is not int or not 2<=block_size<=32: raise ValueError('Rapid block: 2–32 frames.')
        if mode.startswith('control-'): rapid=False; pulse_mode=False
        planned_raw=0 if mode.startswith('control-') else len(commands)
        payloads=[] if mode.startswith('control-') else self.expand_patterns(data.get('patterns'))
        targeted=bool(data.get('ranges','').strip()) if not mode.startswith('control-') else False
        if rapid: commands=self.rapid_groups(commands,block_size,align_ids=targeted)
        if not mode.startswith('control-'): commands=['CALIBRATE']*controls+commands
        profile=mode in ('profile','control-profile')
        settle=data.get('settle_ms',1000)
        threshold=data.get('threshold',20)
        minimum=data.get('minimum_pct',1.0)
        hours=data.get('hours',24)
        repeat=data.get('repeat_ms',0)
        baseline=data.get('baseline_ms',500)
        quiet=data.get('quiet_s',5)
        if type(baseline) is not int or not 100<=baseline<=5000 or type(quiet) is not int or not 0<=quiet<=180: raise ValueError('Invalid baseline or quiet wait.')
        if type(settle) is not int or not 0<=settle<=5000 or type(threshold) is not int or not 3<=threshold<=150:
            raise ValueError('Invalid settle time or LED threshold.')
        if type(minimum) not in (int,float) or not .01<=minimum<=100 or type(hours) not in (int,float) or not (hours==0 or .01<=hours<=24):
            raise ValueError('Invalid change threshold or time limit.')
        if type(repeat) is not int or not (repeat==0 or 100<=repeat<=1000): raise ValueError('Repeat: 0 or 100–1000 ms.')
        with bridge.lock:
            with self.lock:
                if self.busy or not bridge.port or bridge.mock or bridge.maintenance or bridge.lab_active:
                    raise ValueError('Connect physical Arduino and stop any active test.')
                self.ensure_storage()
                self.latest()
                bridge.enter_discovery(queue_stop=False,profile=profile)
                bridge.lab_active=True
                self.busy=True
                self.cancel.clear()
                self.sweep_hits=[]
                self.sweep=dict(id=uuid.uuid4().hex,state='Running',total=len(commands),completed=0,hits=0,current='',minimum_pct=minimum,hours=hours,quiet_verified=False,baseline_ms=baseline,quiet_s=quiet,latency_ms=None,assessment='Waiting for observations',mode=mode,background='profile' if profile else 'cold',control_total=controls,control_completed=0,control_hits=0,control_max_pct=0.0,raw_completed=0,raw_hits=0,strict_controls=strict_controls,control_warning='',control_region_max={},rapid=rapid,block_size=block_size,gap_ms=gap_ms,planned_raw_frames=planned_raw,selected_ranges=data.get('ranges',''),targeted=targeted,payload_count=len(payloads),payload_dlcs=sorted({len(p.split()) for p in payloads}),raw_frames_attempted=0,raw_frames_ok=0,raw_frames_failed=0,saved_image_bytes=0,current_tx_attempted=0,current_tx_ok=0,current_tx_failed=0,current_tx_total=0,pulse_mode=pulse_mode,consecutive_tx_errors=0,tx_error_limit=8)
                self.result={'state':'Running','stage':'Preparing sweep'}
                g=self.generation
        threading.Thread(target=self.run_sweep,args=(bridge,commands,regions,settle,threshold,g,minimum,hours,repeat,baseline,quiet),daemon=True).start()

    @staticmethod
    def quiet_verified(before, after):
        a=dict(re.findall(r'(\w+)=([^ ]+)',before))
        z=dict(re.findall(r'(\w+)=([^ ]+)',after))
        return (a.get('BASE_TX')=='0' and z.get('BASE_TX')=='0'
                and all(k in a and k in z and a[k]==z[k] for k in ('TX_OK','TX_FAIL')))

    @staticmethod
    def can_fields(status):
        return dict(re.findall(r'(\w+)=([^ ]+)',status))

    @staticmethod
    def can_health(fields, tolerant=False):
        try:
            if fields.get('READY')!='1': return 'CAN not ready'
            if fields.get('FW')!='0.4.4': return 'Flash firmware v0.4.4 first'
            if int(fields['CANCTRL'],16)&0x10: return 'MCP2515 ABAT still set'
            if int(fields['CANSTAT'],16)&0xE0: return 'MCP2515 not in normal mode'
            tec=int(fields['TEC']); rec=int(fields['REC']); flags=int(fields['EFLG'],16)
            if tec >= (96 if tolerant else 1) or rec or (flags&0x3F):
                return 'CAN errors: TEC='+fields['TEC']+' REC='+fields['REC']+' EFLG='+fields['EFLG']
        except (KeyError,ValueError): return 'Incomplete CAN diagnostics'
        return ''

    @staticmethod
    def rx_overflow(fields):
        # RX0OVR/RX1OVR are sticky receive-overrun flags, not bus-off.
        try: return bool(int(fields.get('EFLG','0'),16)&0xC0)
        except (TypeError,ValueError): return False

    @classmethod
    def can_trial_warning(cls, before, after, tolerated_failures=0, tolerant=False):
        warning=cls.can_health(after,tolerant)
        if warning: return warning
        try:
            if int(after['TX_FAIL'])-int(before['TX_FAIL'])!=tolerated_failures: return 'Unexpected TX_FAIL change during observation'
        except (KeyError,ValueError): return 'Missing CAN transmission counters'
        return ''

    @staticmethod
    def control_assessment(sweep):
        if not sweep.get('control_hits'): return '', False
        changed=[f'{name} {value:.2f}%' for name,value in sorted(sweep.get('control_region_max',{}).items(),key=lambda x:-x[1]) if value>=sweep['minimum_pct']]
        warning='Control changes without test frames: '+(', '.join(changed) or str(sweep['control_max_pct'])+'%')+'. Raw candidates may include background changes.'
        return warning, bool(sweep.get('strict_controls')) and not sweep['mode'].startswith('control-')

    def run_sweep(self, bridge, commands, regions, settle, threshold, g, minimum, hours, repeat, baseline, quiet):
        started=time.monotonic()
        session=self.sweep['id']
        final='Done'
        profile=self.sweep['background']=='profile'
        controls_only=self.sweep['mode'].startswith('control-')
        health_failed=False
        tolerant=not profile and not controls_only and self.sweep.get('rapid',False)
        try:
            initial=self.can_fields(bridge.lab_exchange('STATUS',self.cancel))
            with self.lock: self.sweep['can_initial']=initial
            if initial.get('FW')!='0.4.4': raise ValueError('Flash firmware v0.4.4 first.')
            # A single start-of-session reset clears stale noncritical TEC,
            # without concealing repeated communication failures during the sweep.
            if not profile and not controls_only and self.can_health(initial) and not self.can_health(initial,True):
                bridge.lab_exchange('CANRESET',self.cancel)
                reset=self.can_fields(bridge.lab_exchange('STATUS',self.cancel))
                with self.lock: self.sweep['can_after_initial_reset']=reset
                if self.can_health(reset): raise ValueError('CANRESET did not restore healthy controller.')
            self.stage('Activating E90 reference profile' if profile else 'Stopping all built-in CAN transmissions')
            bridge.lab_exchange('NORMAL' if profile else 'STOP',self.cancel)
            if profile: bridge.lab_exchange('CLOCKOFF',self.cancel)
            status=bridge.lab_exchange('STATUS',self.cancel)
            self.stage('Waiting for selected background to stabilise')
            if self.cancel.wait(max(.5,quiet)): raise ValueError('Cancelled.')
            check=bridge.lab_exchange('STATUS',self.cancel)
            a,z=self.can_fields(status),self.can_fields(check)
            with self.lock:
                self.sweep['can_preflight_before']=a; self.sweep['can_preflight_after']=z
                self.sweep['rx_overflow_seen']=any(self.rx_overflow(x) for x in (initial,a,z))
            if profile:
                if z.get('BASE_TX')!='1' or z.get('IGN')!='1' or int(z.get('TX_OK','0'))<=int(a.get('TX_OK','0')):
                    health_failed=True
                    raise ValueError('E90 background not active; check firmware and power.')
                with self.lock: self.sweep['profile_verified']=True
            else:
                if not self.quiet_verified(status,check):
                    raise ValueError('Background CAN not quiet; check firmware and power.')
                with self.lock: self.sweep['quiet_verified']=True
            warning=self.can_trial_warning(a,z)
            if warning:
                with self.lock: self.sweep['can_warning']=warning
                if not controls_only:
                    health_failed=True
                    raise ValueError('CAN preflight: '+warning+'; use CANRESET and verify wiring/profile.')
            for cmd in commands:
                if self.cancel.is_set(): final='Cancelled';break
                if hours and time.monotonic()-started>=hours*3600: final='Time limit reached';break
                self.ensure_storage()
                if shutil.disk_usage(self.root).free<512*1024*1024:
                    final='Stopped: less than 512 MiB free disk space';break
                batch=cmd if isinstance(cmd,list) else None
                label=(('PULSE ' if self.sweep.get('pulse_mode') else 'RAPID ')+batch[0].split()[1]+'–'+batch[-1].split()[1]+' ('+str(len(batch))+' frames)') if batch else cmd
                with self.lock:
                    self.sweep.update(current=label,current_tx_attempted=0,current_tx_ok=0,current_tx_failed=0,current_tx_total=len(batch) if batch else int(cmd!='CALIBRATE'))
                result=self.run(bridge,label,regions,settle,threshold,g,session,minimum,0 if batch else repeat,baseline if self.sweep['completed'] else max(baseline,2000),batch=batch,gap_ms=self.sweep['gap_ms'],pulse_mode=bool(batch and self.sweep.get('pulse_mode')),tolerant=bool(batch and tolerant))
                if batch:
                    with self.lock:
                        self.sweep['raw_frames_attempted']+=len(result.get('tx_timeline',[]))
                        self.sweep['raw_frames_ok']+=sum(1 for x in result.get('tx_timeline',[]) if x.get('reply')=='TX RESULT=0')
                        self.sweep['raw_frames_failed']+=result.get('tx_failures',0)
                        self.sweep.update(current_tx_attempted=0,current_tx_ok=0,current_tx_failed=0,current_tx_total=0)
                elif cmd!='CALIBRATE' and result.get('state')=='Done':
                    with self.lock:
                        self.sweep['raw_frames_attempted']+=1
                        self.sweep['raw_frames_ok']+=1
                        self.sweep.update(current_tx_attempted=0,current_tx_ok=0,current_tx_failed=0,current_tx_total=0)
                with self.lock: self.sweep['saved_image_bytes']+=result.get('image_bytes',0)
                if result.get('rx_overflow_seen'):
                    with self.lock: self.sweep['rx_overflow_seen']=True
                if result.get('optical_warning'):
                    with self.lock: self.sweep['optical_warning']=result['optical_warning']
                warning=self.can_trial_warning(result.get('can_before',{}),result.get('can_after_cleanup',{}),result.get('tx_failures',0) if tolerant and batch else 0,tolerant and bool(batch))
                if warning:
                    with self.lock: self.sweep['can_warning']=warning
                    if not controls_only: health_failed=True
                if result.get('state')!='Done':
                    with self.lock:
                        self.sweep['failed_command']=label; self.sweep['failed_result']=result
                        if result.get('partial_capture') and result.get('images_saved'):
                            self.sweep_hits.append(result)
                            self.sweep['hits']=len(self.sweep_hits)
                            self.sweep['partial_evidence']=True
                    final='Cancelled' if self.cancel.is_set() else 'Error: '+result.get('error','Unknown error')
                    break
                with self.lock:
                    self.sweep['completed']+=1
                    if cmd=='CALIBRATE':
                        self.sweep['control_completed']+=1
                        self.sweep['control_hits']+=int(bool(result.get('images_saved')))
                        self.sweep['control_max_pct']=max(self.sweep['control_max_pct'],result.get('peak_changed_pct',0),result.get('exposure_changed_pct',0))
                        for group in ('region_peaks_pct','region_exposure_pct'):
                            for name,value in result.get(group,{}).items():
                                peaks=self.sweep['control_region_max']
                                peaks[name]=max(peaks.get(name,0),value)
                    else:
                        self.sweep['raw_completed']+=1
                        self.sweep['raw_hits']+=int(bool(result.get('images_saved')))
                    if result.get('images_saved'):
                        self.sweep_hits.append(result)
                        self.sweep['hits']=len(self.sweep_hits)
                    self.sweep['elapsed_s']=round(time.monotonic()-started,1)
                    n=self.sweep['completed']; hits=self.sweep['hits']
                    self.sweep['latency_ms']=result.get('latency_ms')
                    self.sweep['hit_pct']=round(100*hits/n,2)
                    self.sweep['seconds_per_test']=round(self.sweep['elapsed_s']/n,2)
                    raw=self.sweep['raw_completed']; raw_hits=self.sweep['raw_hits']
                    self.sweep['assessment']=('Very few visual responses: possible missing wake/keepalive, wrong payload/DLC, or threshold; not proof of sleep.' if raw>=100 and raw_hits/raw<=.01 else 'Visual candidates only; no proof of accepted signals.')
                if result.get('tx_error'):
                    health_failed=True
                    with self.lock: self.sweep['failed_command']=result.get('failed_frame',label); self.sweep['failed_result']=result
                    final='Stopped: '+result['tx_error'];break
                if health_failed:
                    final='Stopped: '+warning;break
                if cmd=='CALIBRATE' and self.sweep['control_completed']==self.sweep['control_total']:
                    with self.lock:
                        control_warning,strict_stop=self.control_assessment(self.sweep)
                        self.sweep['control_warning']=control_warning
                    if strict_stop:
                        final='Stopped: strict control trials exceeded visual threshold';break
                if result.get('cleanup_warning') or result.get('save_warning'):
                    final='Stopped: '+(result.get('cleanup_warning') or result.get('save_warning'));break
            else:
                final='Done'
        except Exception as e:
            final='Cancelled' if self.cancel.is_set() else 'Error: '+str(e)
        finally:
            if health_failed:
                try:
                    bridge.lab_exchange('STOP',threading.Event())
                    with bridge.lock:
                        bridge.settings.update(discovery_mode=True,manual_mode=True)
                        bridge.save_settings()
                    with self.lock: self.sweep['health_stop']='Background stopped; manual CANRESET required if errors persist.'
                except Exception as e:
                    with self.lock: self.sweep['health_stop']='STOP not confirmed: '+str(e)
            with bridge.lock:
                bridge.lab_active=False
                with self.lock:
                    self.sweep['state']=final
                    self.sweep['current']=''
                    self.sweep['current_tx_total']=0
                    self.sweep['elapsed_s']=round(time.monotonic()-started,1)
                    self.sweep['camera_diagnostics']=self.camera_diagnostics()
                    self.busy=False
                    self.result={'state':'Sweep finished','stage':final}
                    try:
                        self.ensure_storage()
                        (self.run_folder(session)/'summary.json').write_text(json.dumps(self.sweep,indent=2),encoding='utf-8')
                    except OSError:
                        self.sweep['assessment']+=' Could not save session summary.'

    def sweep_feed(self, offset):
        with self.lock:
            return dict(session=self.sweep['id'] if self.sweep else None,offset=offset,results=self.sweep_hits[offset:offset+100])

    def stage(self, stage):
        with self.lock: self.result={'state':'Running','stage':stage}

    @staticmethod
    def encode_evidence(name, img):
        """Keep analytical images lossless; compress photographic evidence."""
        import cv2
        if name in ('before','after') or name.startswith('event-'):
            ext='.jpg'
            ok,buf=cv2.imencode(ext,img,[cv2.IMWRITE_JPEG_QUALITY,85])
        else:
            # OpenCV WEBP quality > 100 selects lossless encoding.
            # Some OpenCV distributions lack this encoder: retain PNG fallback.
            ext='.webp'
            try:
                ok,buf=cv2.imencode(ext,img,[cv2.IMWRITE_WEBP_QUALITY,101])
            except (cv2.error,AttributeError):
                ok=False
            if not ok:
                ext='.png'
                ok,buf=cv2.imencode(ext,img,[cv2.IMWRITE_PNG_COMPRESSION,6])
        if not ok: raise ValueError('Image encoding failed: '+name)
        return ext,buf.tobytes()

    def save_capture(self,capture,key,cmd,reply,regions,settle,threshold,session,minimum,repeat,baseline,fields,pulse_mode,partial=False):
        import cv2
        base=capture.base
        low=capture.low
        after,scores,region_peaks,frames,lag,bright,peak_offset,exposure,heat=capture.result(allow_partial=partial)
        self.stage('Saving peak reaction')
        diff=self.max_diff(base,after)
        h,w=diff.shape
        x,y,a,b=regions['led']
        diff[int(y*h):min(h,round((y+b)*h)),int(x*w):min(w,round((x+a)*w))]=0
        folder=self.run_folder(session)
        peak=max((d['changed_pct'] for d in scores.values()),default=0)
        exposure_peak=max(exposure.values(),default=0)
        images_saved=partial or session is None or max(peak,exposure_peak)>=minimum or (pulse_mode and bool(capture.change_events))
        image_files={}
        image_bytes=0
        event_files=[]
        if images_saved:
            evidence=[('before',base),('after',after),('diff',diff),('heat',heat)]
            if pulse_mode:
                evidence.extend(('event-'+str(i),img) for i,img in enumerate(capture.event_images))
            for name,img in evidence:
                ext,data=self.encode_evidence(name,img)
                filename=key+'-'+name+ext
                (folder/filename).write_bytes(data)
                image_files[name]=filename
                image_bytes+=len(data)
                if name.startswith('event-'): event_files.append(filename)
        result=dict(state='Done',id=key,command=cmd,reply=reply,latency_ms=lag,led_off=round(low,1),led_on=round(bright,1),scores=scores,rois=regions,settle_ms=settle,threshold=threshold,event_files=event_files,image_files=image_files,image_bytes=image_bytes)
        result.update(session=session,images_saved=images_saved,peak_changed_pct=peak,minimum_pct=minimum,repeat_ms=repeat,baseline_ms=baseline,base_tx=fields.get('BASE_TX'),capture_mode='optical-window-exposure',frames_analyzed=frames,peak_offset_ms=peak_offset,region_peaks_pct=region_peaks,region_exposure_pct=exposure,exposure_changed_pct=exposure_peak,heat_saved=images_saved)
        if partial: result['partial_capture']=True
        return result

    def run(self, bridge, cmd, regions, settle, threshold, g, session=None, minimum=0, repeat=0, baseline=2000, batch=None, gap_ms=50,pulse_mode=False,tolerant=False):
        import cv2
        sent=False
        restore=None
        result=None
        capture=None
        key=time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
        fields={}
        reply=None
        off_status=None
        tx_timeline=[]
        tx_error=None
        failed_frame=None
        tx_failures=0
        consecutive=self.sweep.get('consecutive_tx_errors',0) if batch and session is not None else 0
        try:
            status=bridge.lab_exchange('STATUS',self.cancel)
            if 'CAMLED=' not in status: raise ValueError('Flash firmware v0.4.4 first.')
            if cmd!='CALIBRATE' and 'READY=1' not in status: raise ValueError('CAN not ready.')
            fields=dict(re.findall(r'(\w+)=([^ ]+)',status))
            if session is not None and cmd!='CALIBRATE':
                warning=self.can_health(fields,tolerant)
                if warning: raise ValueError('CAN before test: '+warning)
            if cmd.startswith(('RPM ','HIGHBEAM ')) and fields.get('BASE_TX')!='1': raise ValueError('Known E90 reference test needs E90 reference mode (NORMAL).')
            if cmd.startswith('RPM '): restore='RPM '+fields['RPM']
            if cmd.startswith('HIGHBEAM '): restore='HIGHBEAM '+str(int(bool(int(fields['LIGHTS'],16)&2)))
            bridge.lab_exchange('CAMLED 0',self.cancel)
            self.stage('Waiting for LED-off baseline')
            # Allow the video pipeline to drain before baseline; unknown long delay
            # is handled by checking off/on and requiring a falling edge.
            seq,_,frame=self.latest()
            end=time.monotonic()+baseline/1000
            deadline=end+5
            values=[]
            while time.monotonic()<end or len(values)<3:
                seq,_,frame=self.next_frame(seq,deadline,g)
                values.append(self.brightness(frame,regions['led']))
            base=frame
            low=sum(values[-3:])/3
            if max(values[-3:])-min(values[-3:])>threshold/2: raise ValueError('LED baseline unstable.')
            self.stage('Starting optical observation')
            start=time.monotonic()
            capture=PeakCapture(base,regions,low,threshold,start,pulse_mode)
            capture.event_threshold=minimum if pulse_mode else 0
            self.attach_capture(capture)
            # The physical LED starts before the first TX. The analyzer scores
            # each frame continuously, even while the serial thread waits.
            bridge.lab_exchange('CAMLED PULSE 12000',self.cancel)
            # Optical lead: allow the camera at least a frame to see the LED
            # before the cluster can react (without waiting for network latency).
            if self.cancel.wait(.4 if pulse_mode else .25 if batch else .15): raise ValueError('Cancelled.')
            if pulse_mode:
                bridge.lab_exchange('CAMLED 0',self.cancel)
                if self.cancel.wait(.15): raise ValueError('Cancelled.')
            if batch:
                self.stage('Sending rapid block / observing all frames')
                for i,frame_cmd in enumerate(batch):
                    if self.cancel.is_set(): raise ValueError('Cancelled.')
                    if time.monotonic()-start>=(15 if pulse_mode else 8): raise ValueError('Rapid block time budget exceeded.')
                    with self.lock:
                        if g!=self.generation or self.state!='Live' or time.monotonic()-self.when>3:
                            raise ValueError('Camera disconnected or stalled.')
                    entry=dict(command=frame_cmd,number=self.sweep.get('raw_frames_attempted',0)+i+1,offset_ms=round((time.monotonic()-start)*1000))
                    if pulse_mode:
                        entry['led_on_ms']=round((time.monotonic()-start)*1000)
                        bridge.lab_exchange('CAMLED PULSE 1000',self.cancel)
                    entry['offset_ms']=round((time.monotonic()-start)*1000)
                    tx_timeline.append(entry)
                    sent=True
                    failed=False
                    try:
                        entry['reply']=bridge.lab_exchange(frame_cmd,self.cancel)
                        consecutive=0
                    except ValueError as e:
                        if self.cancel.is_set(): raise
                        entry['error']=str(e)
                        failed=True
                        # Only actual TX failure replies are tolerable. A missing
                        # acknowledgement from Arduino itself remains fatal.
                        if not re.fullmatch(r'CAN TX failed: TX RESULT=\d+',str(e)):
                            tx_error=str(e); failed_frame=frame_cmd
                        else:
                            tx_failures+=1; consecutive+=1
                            if not tolerant or consecutive>=8:
                                tx_error=str(e) if not tolerant else '8 consecutive CAN TX failures'
                                failed_frame=frame_cmd
                            else:
                                entry['can_status']=self.can_fields(bridge.lab_exchange('STATUS',self.cancel))
                                problem=self.can_health(entry['can_status'],True)
                                if problem:
                                    tx_error=problem; failed_frame=frame_cmd
                    entry['end_ms']=round((time.monotonic()-start)*1000)
                    if session is not None:
                        with self.lock:
                            self.sweep['current_tx_attempted']=len(tx_timeline)
                            self.sweep['current_tx_ok']+=int(entry.get('reply')=='TX RESULT=0')
                            self.sweep['current_tx_failed']=tx_failures
                    if pulse_mode:
                        # Keep a visible pulse even when TX finishes in a few ms.
                        left=max(0,.12-(time.monotonic()-start-entry['led_on_ms']/1000))
                        if self.cancel.wait(left): raise ValueError('Cancelled.')
                        bridge.lab_exchange('CAMLED 0',self.cancel)
                        entry['led_off_ms']=round((time.monotonic()-start)*1000)
                    if tx_error: break
                    if i+1<len(batch) and self.cancel.wait(max(gap_ms/1000,.15 if failed else 0)): raise ValueError('Cancelled.')
                reply='Rapid block'
            elif cmd!='CALIBRATE':
                self.stage('Sending test command / observing all frames')
                sent=True
                reply=bridge.lab_exchange(cmd,self.cancel)
            else: reply='Calibration only'
            until=time.monotonic()+settle/1000
            next_tx=time.monotonic()+repeat/1000
            deadline=max(start+10,until+10) if pulse_mode else start+10
            while True:
                rise,fall=capture.state()
                now=time.monotonic()
                if now>=deadline: raise ValueError('Camera/marker rising edge timeout.')
                if self.cancel.is_set(): raise ValueError('Cancelled.')
                with self.lock:
                    if g!=self.generation or self.state!='Live' or now-self.when>3:
                        raise ValueError('Camera disconnected or stalled.')
                # Block TX and settling are independent of camera delivery; the
                # delayed rising/falling edges are drained after the LED is off.
                if now>=until and (rise is not None or (batch and not pulse_mode)): break
                if repeat and cmd!='CALIBRATE' and now>=next_tx and now<until:
                    bridge.lab_exchange(cmd,self.cancel)
                    next_tx=time.monotonic()+repeat/1000
                self.cancel.wait(.01)
            self.stage('Waiting for optical falling edge / scoring remaining frames')
            capture.mark_off(time.monotonic()-start if pulse_mode else None)
            bridge.lab_exchange('CAMLED 0',self.cancel)
            off_status=dict(re.findall(r'(\w+)=([^ ]+)',bridge.lab_exchange('STATUS',self.cancel)))
            if off_status.get('CAMLED')!='0': raise ValueError('Firmware did not confirm LED off.')
            deadline=time.monotonic()+10
            while True:
                rise,fall=capture.state()
                if fall is not None: break
                if self.cancel.is_set(): raise ValueError('Cancelled.')
                if time.monotonic()>=deadline: raise ValueError('Camera/marker falling edge timeout.')
                with self.lock:
                    if g!=self.generation or self.state!='Live' or time.monotonic()-self.when>3:
                        raise ValueError('Camera disconnected or stalled.')
                self.cancel.wait(.01)
            self.detach_capture(capture)
            result=self.save_capture(capture,key,cmd,reply,regions,settle,threshold,session,minimum,repeat,baseline,fields,pulse_mode)
        except Exception as e:
            result=dict(state='Error',id=key,error=str(e),command=cmd,session=session,reply=reply,sent=sent,images_saved=False,repeat_ms=repeat,settle_ms=settle,baseline_ms=baseline,threshold=threshold)
            self.detach_capture(capture)
            if capture is not None and capture.frames and capture.best is not None:
                try:
                    evidence=self.save_capture(capture,key,cmd,reply,regions,settle,threshold,session,minimum,repeat,baseline,fields,pulse_mode,partial=True)
                    evidence.update(state='Error',error=str(e),sent=sent)
                    result=evidence
                except Exception as save_error:
                    result['partial_save_warning']='Partial evidence unavailable: '+type(save_error).__name__
        finally:
            self.detach_capture(capture)
            cleanup=[]
            # STATUS is a serial ordering barrier after an interrupted command.
            try: result['can_after_test']=dict(re.findall(r'(\w+)=([^ ]+)',bridge.lab_exchange('STATUS',threading.Event())))
            except Exception: pass
            for c in ['CAMLED 0']+([restore] if restore and sent else []):
                try: bridge.lab_exchange(c,threading.Event())
                except Exception: cleanup.append(c)
            try:
                final_status=bridge.lab_exchange('STATUS',threading.Event())
                result['can_after_cleanup']=dict(re.findall(r'(\w+)=([^ ]+)',final_status))
                if 'CAMLED=0' not in final_status: cleanup.append('LED off verification')
            except Exception: cleanup.append('LED off verification')
            if cleanup: result['cleanup_warning']='Could not confirm: '+', '.join(cleanup)+'. Check Arduino manually.'
            result['can_before']=fields
            result['trial_kind']='control' if cmd=='CALIBRATE' else 'rapid' if batch else 'test'
            if batch:
                result.update(batch_commands=batch,tx_timeline=tx_timeline,gap_ms=gap_ms,tx_error=tx_error,failed_frame=failed_frame,tx_failures=tx_failures,pulse_mode=pulse_mode)
                if session is not None:
                    with self.lock: self.sweep['consecutive_tx_errors']=consecutive
                if pulse_mode and capture is not None:
                    result.update(capture.pulse_diagnostics())
                    result['optical_alignment']='approximate; missed pulses or variable RTSP delay can shift correspondence; entire attempted range is candidate'
                result['attempted_range']=[tx_timeline[0]['command'].split()[1],tx_timeline[-1]['command'].split()[1]] if tx_timeline else []
            if session is not None: result['background']=self.sweep.get('background')
            if off_status is not None: result['can_at_led_off']=off_status
            if capture is not None:
                result['marker']=capture.diagnostics()
                if capture.dropped_frames: result['optical_warning']='Analysis queue overflow: '+str(capture.dropped_frames)+' decoded frames skipped; brief reactions may be missing.'
            result['camera_diagnostics']=self.camera_diagnostics()
            result['rx_overflow_seen']=any(self.rx_overflow(result.get(k,{}) or {}) for k in ('can_before','can_after_test','can_at_led_off','can_after_cleanup'))
            if session is not None:
                warning=self.can_trial_warning(fields,result.get('can_after_cleanup',{}),tx_failures if tolerant else 0,tolerant)
                if warning: result['can_warning']=warning
            try: self.append_result(result)
            except OSError as e: result['save_warning']='Could not save result metadata: '+str(e)
            if session is None:
                with bridge.lock:
                    bridge.lab_active=False
                    with self.lock:
                        self.result=result
                        self.busy=False
        return result

    def history(self, limit=200, offset=0):
        if not self.root.is_dir(): return []
        rows=[]
        for folder in self.root.iterdir():
            if not folder.is_dir(): continue
            if re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{8}',folder.name):
                try:
                    result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
                    if isinstance(result,dict) and result.get('id')==folder.name and result.get('state')=='Done' and result.get('images_saved') is not False:
                        rows.append(result)
                except (OSError,ValueError): continue
            elif folder.name=='manual' or re.fullmatch(r'sweep-[a-f0-9]{32}',folder.name):
                try:
                    with (folder/'results.jsonl').open(encoding='utf-8') as fp:
                        for line in fp:
                            try: result=json.loads(line)
                            except ValueError: continue
                            if isinstance(result,dict) and (result.get('state')=='Done' or result.get('partial_capture') is True) and result.get('images_saved') is True:
                                rows.append(result)
                except OSError: continue
        rows.sort(key=lambda r:r.get('id',''),reverse=True)
        return rows[offset:offset+limit]

    def image(self,key,name):
        event=bool(re.fullmatch(r'event-[0-7]',name))
        if not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{8}',key) or (not event and name not in ('before','after','diff','heat')):
            raise ValueError('Invalid image.')
        extensions=('.jpg','.png','.webp') if event or name in ('before','after') else ('.webp','.png','.jpg')
        for ext in extensions:
            old=self.root/key/(name+ext)
            if old.is_file(): return old.read_bytes()
        for folder in self.root.iterdir():
            if folder.name=='manual' or re.fullmatch(r'sweep-[a-f0-9]{32}',folder.name):
                for ext in extensions:
                    path=folder/(key+'-'+name+ext)
                    if path.is_file(): return path.read_bytes()
        raise FileNotFoundError('Image unavailable.')
