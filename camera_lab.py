"""Bench-only camera acquisition and optical marker test for lic-znik."""
import json, os, pathlib, re, threading, time, uuid
from urllib.parse import urlsplit

class CameraLab:
    def __init__(self, root):
        self.root=pathlib.Path(root)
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
            self.state='Connecting'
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
                ok,frame=cap.read()
                if not ok or frame is None: raise RuntimeError()
                with self.condition:
                    if g!=self.generation: return
                    self.seq+=1
                    self.frame=frame
                    self.when=time.monotonic()
                    self.state='Live'
                    self.condition.notify_all()
        except Exception:
            with self.condition:
                if g==self.generation:
                    self.state=failure
                    self.frame=None
                    self.condition.notify_all()
        finally:
            if cap is not None: cap.release()

    def disconnect(self):
        with self.condition:
            if self.busy: raise ValueError('Cancel test first.')
            self.generation+=1
            self.frame=None
            self.state='Disconnected'
            self.condition.notify_all()

    def snapshot(self):
        with self.lock:
            return dict(camera=self.state,seq=self.seq,age_ms=round((time.monotonic()-self.when)*1000) if self.frame is not None else None,busy=self.busy,result=self.result)

    def latest(self):
        with self.lock:
            if self.frame is None or time.monotonic()-self.when>3:
                raise ValueError('No fresh camera frame.')
            return self.seq,self.when,self.frame.copy()

    def jpeg(self):
        import cv2
        _,_,frame=self.latest()
        ok,data=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,85])
        if not ok: raise ValueError('JPEG encoding failed.')
        return data.tobytes()

    def next_frame(self, seq, deadline, g):
        with self.condition:
            while True:
                if self.cancel.is_set(): raise ValueError('Cancelled.')
                if g!=self.generation or self.state!='Live': raise ValueError('Camera disconnected.')
                if self.frame is not None and self.seq>seq and time.monotonic()-self.when<3:
                    return self.seq,self.when,self.frame.copy()
                left=deadline-time.monotonic()
                if left<=0: raise ValueError('Camera/marker timeout.')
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
    def command(raw):
        if not isinstance(raw,str): raise ValueError('Invalid command.')
        raw=' '.join(raw.upper().split())
        if raw in ('CALIBRATE','HIGHBEAM 0','HIGHBEAM 1'): return raw
        if re.fullmatch(r'RPM [0-9]{1,4}',raw) and int(raw.split()[1])<=6000: return raw
        if re.fullmatch(r'TX [0-9A-F]{1,3}( [0-9A-F]{2}){1,8}',raw):
            fid=int(raw.split()[1],16)
            if fid<0x700 and fid not in (0x130,0x0AA,0x1A6,0x349,0x19E,0x0C0,0x0D7,0x1FB,0x1D0,0x1D2):
                return raw
        raise ValueError('Use CALIBRATE, RPM 0..6000, HIGHBEAM 0/1 or a standard TX frame below 0x700 (firmware-reserved IDs excluded).')

    def start(self, bridge, data):
        import cv2
        regions=self.rois(data.get('rois'))
        cmd=self.command(data.get('command'))
        settle=data.get('settle_ms',1000)
        threshold=data.get('threshold',20)
        if type(settle) is not int or not 0<=settle<=5000 or type(threshold) is not int or not 3<=threshold<=150:
            raise ValueError('Invalid settle time or brightness threshold.')
        if data.get('bench') is not True: raise ValueError('Confirm isolated bench cluster.')
        with bridge.lock:
            with self.lock:
                if self.busy: raise ValueError('Test already running.')
                if not bridge.port or bridge.mock or bridge.beam.sock or bridge.demo or bridge.queue or bridge.maintenance:
                    raise ValueError('Connect physical Arduino, stop telemetry/demo, and wait for queue to empty.')
                self.latest()
                bridge.lab_active=True
                self.busy=True
                self.cancel.clear()
                self.result={'state':'Running','stage':'Preparing'}
                g=self.generation
        threading.Thread(target=self.run,args=(bridge,cmd,regions,settle,threshold,g),daemon=True).start()

    def stage(self, stage):
        with self.lock: self.result={'state':'Running','stage':stage}

    def run(self, bridge, cmd, regions, settle, threshold, g):
        import cv2
        sent=False
        restore=None
        result=None
        try:
            status=bridge.lab_exchange('STATUS',self.cancel)
            if 'CAMLED=' not in status: raise ValueError('Flash firmware v0.4.2 first.')
            if cmd!='CALIBRATE' and 'READY=1' not in status: raise ValueError('CAN not ready.')
            fields=dict(re.findall(r'(\w+)=([^ ]+)',status))
            if cmd.startswith('RPM '): restore='RPM '+fields['RPM']
            if cmd.startswith('HIGHBEAM '): restore='HIGHBEAM '+str(int(bool(int(fields['LIGHTS'],16)&2)))
            bridge.lab_exchange('CAMLED 0',self.cancel)
            self.stage('Waiting for LED-off baseline')
            # Allow the video pipeline to drain before baseline; unknown long delay
            # is handled by checking off/on and requiring a falling edge.
            seq,_,frame=self.latest()
            end=time.monotonic()+2
            deadline=end+5
            values=[]
            while time.monotonic()<end or len(values)<3:
                seq,_,frame=self.next_frame(seq,deadline,g)
                values.append(self.brightness(frame,regions['led']))
            base=frame
            low=sum(values[-3:])/3
            if max(values[-3:])-min(values[-3:])>threshold/2: raise ValueError('LED baseline unstable.')
            if cmd!='CALIBRATE':
                self.stage('Sending test command')
                sent=True
                reply=bridge.lab_exchange(cmd,self.cancel)
            else: reply='Calibration only'
            if self.cancel.wait(settle/1000): raise ValueError('Cancelled.')
            self.stage('Waiting for optical rising edge')
            seq,_,frame=self.latest()
            if self.brightness(frame,regions['led'])>=low+threshold/2:
                raise ValueError('LED region changed before marker. Tighten ROI or adjust exposure.')
            start=time.monotonic()
            bridge.lab_exchange('CAMLED PULSE 12000',self.cancel)
            deadline=start+10
            # Use the last frame sequence before the marker command.
            while True:
                seq,stamp,frame=self.next_frame(seq,deadline,g)
                bright=self.brightness(frame,regions['led'])
                if bright>=low+threshold: break
            after=frame
            lag=round((stamp-start)*1000)
            self.stage('Waiting for optical falling edge')
            bridge.lab_exchange('CAMLED 0',self.cancel)
            deadline=time.monotonic()+10
            while True:
                seq,_,frame=self.next_frame(seq,deadline,g)
                if self.brightness(frame,regions['led'])<=low+threshold/2: break
            if after.shape!=base.shape: raise ValueError('Camera resolution changed.')
            self.stage('Saving result')
            scores={}
            diff=cv2.absdiff(base,after).max(axis=2)
            # Ignore marker even if another ROI overlaps it.
            h,w=diff.shape
            x,y,a,b=regions['led']
            diff[int(y*h):min(h,round((y+b)*h)),int(x*w):min(w,round((x+a)*w))]=0
            for name,box in regions.items():
                if name=='led': continue
                d=self.crop(diff,box)
                scores[name]=dict(mean=round(float(d.mean()),2),changed_pct=round(float((d>=25).mean()*100),2))
            key=time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
            folder=self.root/key
            folder.mkdir(parents=True)
            for name,img in [('before',base),('after',after),('diff',diff)]:
                ok,buf=cv2.imencode('.png',img)
                if not ok: raise ValueError('Image encoding failed.')
                (folder/(name+'.png')).write_bytes(buf.tobytes())
            result=dict(state='Done',id=key,command=cmd,reply=reply,latency_ms=lag,led_off=round(low,1),led_on=round(bright,1),scores=scores,rois=regions,settle_ms=settle,threshold=threshold)
            (folder/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        except Exception as e:
            result=dict(state='Error',error=str(e),command=cmd)
        finally:
            cleanup=[]
            # STATUS is a serial ordering barrier after an interrupted command.
            try: bridge.lab_exchange('STATUS',threading.Event())
            except Exception: pass
            for c in ['CAMLED 0']+([restore] if restore and sent else []):
                try: bridge.lab_exchange(c,threading.Event())
                except Exception: cleanup.append(c)
            try:
                if 'CAMLED=0' not in bridge.lab_exchange('STATUS',threading.Event()): cleanup.append('LED off verification')
            except Exception: cleanup.append('LED off verification')
            if cleanup: result['cleanup_warning']='Could not confirm: '+', '.join(cleanup)+'. Check Arduino manually.'
            if result.get('id'):
                try:
                    p=self.root/result['id']/'result.json'
                    tmp=p.with_suffix('.tmp')
                    tmp.write_text(json.dumps(result,indent=2),encoding='utf-8')
                    tmp.replace(p)
                except OSError:
                    result['save_warning']='Could not update result metadata.'
            with bridge.lock:
                bridge.lab_active=False
                with self.lock:
                    self.result=result
                    self.busy=False

    def history(self, limit=200):
        if not self.root.is_dir(): return []
        rows=[]
        for folder in sorted(self.root.iterdir(),key=lambda p:p.name,reverse=True):
            if not folder.is_dir() or not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{8}',folder.name): continue
            try:
                result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
                if not isinstance(result,dict) or result.get('id')!=folder.name or result.get('state')!='Done': continue
                rows.append(result)
            except (OSError,ValueError): continue
            if len(rows)>=limit: break
        return rows

    def image(self,key,name):
        if not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{8}',key) or name not in ('before','after','diff'):
            raise ValueError('Invalid image.')
        return (self.root/key/(name+'.png')).read_bytes()
