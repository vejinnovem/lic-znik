"""E90 Control — local HTTP/serial bridge, firmware v0.4."""
import argparse, collections, datetime, json, os, pathlib, re, threading, time, webbrowser, hmac, sys, tempfile
import management as M
from camera_lab import CameraLab
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from beamng import OutGauge, ABS_CC_ID
from profiles import DEFAULT_PROFILE, PROFILES

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = pathlib.Path(os.environ.get('LOCALAPPDATA') or pathlib.Path.home() / '.config') / 'E90Control' / 'settings.json'

DEFAULT_DISCOVERY_ROOT = CONFIG.parent / 'discovery'

def discovery_path(value):
    if not isinstance(value, str) or len(value)>2048:
        raise ValueError('Enter an absolute folder path, or leave blank for the default.')
    if not value.strip(): return DEFAULT_DISCOVERY_ROOT
    p = pathlib.Path(os.path.expandvars(value.strip())).expanduser()
    if not p.is_absolute(): raise ValueError('Enter an absolute folder path.')
    return p

def load_settings():
    defaults = {'com': '', 'udp_port': 4444, 'rpm_max': 6000, 'profile': DEFAULT_PROFILE, 'rpm_mode':'direct', 'source_rpm_max':8000,'discovery_mode':False,'manual_mode':False,'discovery_root':''}
    try:
        raw = json.loads(CONFIG.read_text(encoding='utf-8'))
        if not isinstance(raw, dict): return defaults
        if isinstance(raw.get('com'), str) and raw['com'] != 'MOCK': defaults['com'] = raw['com']
        if type(raw.get('udp_port')) is int and 1024 <= raw['udp_port'] <= 65535: defaults['udp_port'] = raw['udp_port']
        if raw.get('rpm_max') in (4000, 6000): defaults['rpm_max'] = raw['rpm_max']
        if raw.get('profile') in PROFILES: defaults['profile']=raw['profile']
        if isinstance(raw.get('discovery_root'),str): defaults['discovery_root']=raw['discovery_root']
        if raw.get('discovery_mode') is True: defaults['discovery_mode']=True
        if raw.get('manual_mode') is True: defaults['manual_mode']=True
        if raw.get('rpm_mode') in ('direct','scaled'): defaults['rpm_mode']=raw['rpm_mode']
        if type(raw.get('source_rpm_max')) is int and 1000 <= raw['source_rpm_max'] <= 20000: defaults['source_rpm_max']=raw['source_rpm_max']
    except (OSError, ValueError, TypeError): pass
    return defaults

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None

class Bridge:
    def __init__(self):
        self.lock = threading.RLock()
        self.port = None
        self.name = ''
        self.mock = False
        self.queue = collections.deque()
        self.logs = collections.deque(maxlen=1500)
        self.seq = 0
        self.status = {}
        self.frames = {}
        self.error = ''
        self.buf = bytearray()
        self.next_send = 0
        self.next_poll = 0
        self.demo = None
        self.last_rx = 0
        self.running = True
        self.maintenance = False
        self.lab_active = False
        self.beam = OutGauge()
        self.settings = load_settings()
        self.beam.rpm_mode=self.settings['rpm_mode']; self.beam.source_rpm_max=self.settings['source_rpm_max']
        threading.Thread(target=self.worker, daemon=True).start()

    def save_settings(self, strict=False):
        try:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding='utf-8')
            tmp.replace(CONFIG)
        except OSError as e:
            self.log('ERR', 'Could not save settings: ' + str(e))
            if strict: raise

    def connect_and_start(self, name, udp_port=None, rpm_max=None):
        with self.lock:
            udp_port = self.settings['udp_port'] if udp_port is None else int(udp_port)
            rpm_max = self.settings['rpm_max'] if rpm_max is None else int(rpm_max)
            if not 1024 <= udp_port <= 65535 or rpm_max not in (4000, 6000):
                raise ValueError('Invalid UDP port or RPM limit.')
            discovery=self.settings.get('discovery_mode',False)
            self.connect(name,normal=not discovery,sync=not discovery)
            if discovery: self.queue.clear(); self.queue.extend(['STOP','STATUS','LIST'])
            if not self.mock:
                self.settings['com'] = name
                self.save_settings()
            if discovery or self.settings.get('manual_mode'): return
            try:
                self.start_beam(udp_port, rpm_max)
            except Exception as e:
                self.error = 'COM connected, but integration failed to start: ' + str(e)
                self.log('ERR', self.error)

    def set_rpm_mode(self, mode, source_max):
        if mode not in ('direct','scaled') or type(source_max) is not int or not 1000 <= source_max <= 20000:
            raise ValueError('Invalid RPM mode or range (1000–20000).')
        with self.lock:
            self.settings.update(rpm_mode=mode, source_rpm_max=source_max)
            self.beam.rpm_mode=mode; self.beam.source_rpm_max=source_max
            self.beam.last_sent.pop('RPM',None)
            self.save_settings()

    def auto_start(self):
        with self.lock:
            if not self.settings['com'] or self.connected(): return
            try:
                self.connect_and_start(self.settings['com'])
            except Exception as e:
                self.error = 'Auto-connect ' + self.settings['com'] + ': ' + str(e)
                self.log('ERR', self.error)

    def log(self, kind, message):
        self.seq += 1
        self.logs.append(dict(id=self.seq, time=datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3], kind=kind, text=message))

    def connected(self):
        return self.mock or self.port is not None

    def disconnect(self):
        with self.lock:
            abs_pending = ABS_CC_ID in self.beam.warning_ids or f'CC {ABS_CC_ID} 0' in self.queue
            if abs_pending and self.port:
                try: self.port.write(f'CC {ABS_CC_ID} 0\n'.encode('ascii')); self.port.flush()
                except Exception: pass
            self.beam.warning_ids.discard(ABS_CC_ID)
            self.beam.abs_active = False
            self.beam.stop(); self.queue.clear(); self.demo = None
            if self.port:
                try: self.port.close()
                except Exception: pass
            self.port = None; self.mock = False; self.name = ''
            self.status.clear(); self.frames.clear(); self.buf.clear(); self.last_rx = 0
            self.log('SYS', 'Disconnected. Arduino may continue transmitting the last state.')

    def maintenance_disconnect(self):
        with self.lock:
            self.running = False
            cmds = ['STOP'] if self.settings.get('discovery_mode') else self.beam.reset_commands()
            cmds += [c for c in self.queue if re.fullmatch(r'CC [0-9]+ 0', c)]
            if self.port:
                try:
                    self.port.write(('\n'.join(dict.fromkeys(cmds))+'\n').encode('ascii'))
                    self.port.flush()
                except Exception as e: self.log('ERR', 'Could not reset cluster before restart: '+str(e))
            self.disconnect()

    def connect(self, name, normal=True, sync=True):
        with self.lock:
            if self.connected(): raise ValueError('Disconnect the current port first.')
            self.error = ''; self.status.clear(); self.frames.clear(); self.buf.clear()
            self.last_rx = 0
            self.mock_frames = {}
            if name == 'MOCK':
                self.mock = True
                self.status = dict(READY='1', IGN='1', BASE_TX='1', RPM='0', SPEED='0', FUEL='50.0', CONS='0.0', LIGHTS='00', TEC='0', REC='0')
            else:
                if serial is None: raise ValueError('pyserial is missing. Run START.bat.')
                if name not in {p.device for p in list_ports.comports()}: raise ValueError('Port is unavailable. Refresh the list.')
                self.port = serial.Serial(name, 115200, timeout=0, write_timeout=0.5)
            self.name = name
            self.next_send = time.monotonic() + (0.05 if self.mock else 2.4)
            self.next_poll = self.next_send + 1
            self.log('SYS', 'Connected: ' + name + ' (115200, 8N1)')
            cmds = ['NORMAL'] if normal else []
            if sync: cmds += self.clock_commands()
            self.enqueue(cmds + ['STATUS', 'LIST'], cancel=False)

    @staticmethod
    def clock_commands():
        now = datetime.datetime.now()
        return ['DATE ' + now.strftime('%Y-%m-%d'), 'TIME ' + now.strftime('%H:%M:%S')]

    def enqueue(self, cmds, cancel=True):
        with self.lock:
            if not self.connected(): raise ValueError('Arduino is not connected.')
            if not isinstance(cmds, list) or not 1 <= len(cmds) <= 64: raise ValueError('Enter 1–64 commands.')
            cleaned = []
            for cmd in cmds:
                if not isinstance(cmd, str) or not re.fullmatch(r'[ -~]{1,95}', cmd.strip()): raise ValueError('Invalid command (ASCII, max. 95 characters).')
                cleaned.append(cmd.strip().upper())
            if cancel and self.beam.sock:
                self.stop_beam()
            if cancel and 'STOP' in cleaned:
                self.demo = None
                self.queue.clear()
            elif cancel and self.demo:
                self.cancel_demo()
            if cancel and any(c in ('NORMAL','STOP','CANRESET') for c in cleaned):
                self.queue.clear()
                self.demo=None
                # Explicit mode changes survive reconnect; they never start BeamNG.
                last=next(c for c in reversed(cleaned) if c in ('NORMAL','STOP','CANRESET'))
                self.settings.update(discovery_mode=last!='NORMAL',manual_mode=True)
                if not self.mock: self.save_settings()
            if len(self.queue) + len(cleaned) > 160: raise ValueError('Queue is full.')
            self.queue.extend(cleaned)

    def enter_discovery(self, queue_stop=True, profile=False):
        with self.lock:
            if self.maintenance or self.lab_active: raise ValueError('Discovery test or maintenance running.')
            self.beam.stop(); self.demo=None; self.queue.clear()
            self.beam.warning_ids.clear(); self.beam.abs_active=False
            self.status.pop('BASE_TX',None)
            self.settings.update(discovery_mode=not profile,manual_mode=True)
            self.save_settings()
            if self.connected() and queue_stop: self.queue.extend(['NORMAL' if profile else 'STOP','STATUS','LIST'])
            self.log('SYS','Discovery: telemetry disabled; '+('E90 reference profile' if profile else 'quiet CAN'))

    def start_beam(self, port=4444, rpm_max=6000):
        with self.lock:
            if not self.connected(): raise ValueError('Connect Arduino first.')
            self.beam.start(port,rpm_max,True,True,True)
            self.settings.update(discovery_mode=False,manual_mode=False)
            self.error = ''
            if not self.mock:
                self.settings.update(udp_port=port, rpm_max=rpm_max)
                self.save_settings()
            self.demo=None; self.queue.clear()
            self.queue.extend(['NORMAL','RPM 0','ENGINE 0','SPEED 0']+self.clock_commands()+['LIST'])
            self.log('SYS',f'BeamNG: waiting for UDP 127.0.0.1:{port}; RPM max {rpm_max}')
    def stop_beam(self):
        with self.lock:
            if self.beam.sock:
                cmds=self.beam.reset_commands(); self.beam.stop(); self.queue.clear()
                if self.connected(): self.queue.extend(cmds+['LIST'])
                self.log('SYS','BeamNG stopped; manual mode.')

    def cancel_demo(self):
        if self.demo:
            self.demo = None
            self.queue.clear()
            self.queue.extend(['SPEED 0','RPM 800','CONSUMPTION 0','IND OFF','LIGHTS 00','HANDBRAKE 0','FUEL 50'])
            self.log('SYS', 'DEMO stopped; returning to stationary state.')

    def start_demo(self):
        with self.lock:
            if not self.connected(): raise ValueError('Not connected.')
            if self.demo: raise ValueError('DEMO is already running.')
            if self.beam.sock: raise ValueError('Stop BeamNG integration first.')
            self.queue.clear()
            stages = [(0,['NORMAL','FUEL 50']), (2,['BACKLIGHT 1','IND LEFT','RPM 1500','SPEED 30','CONSUMPTION 8']), (6,['IND RIGHT','RPM 2300','SPEED 80','CONSUMPTION 12','HIGHBEAM 1']), (10,['IND OFF','RPM 3200','SPEED 120','CONSUMPTION 18','FOGFRONT 1']), (14,['RPM 1800','SPEED 60','CONSUMPTION 5','HIGHBEAM 0','FOGFRONT 0','IND HAZARD']), (18,['SPEED 0','RPM 800','CONSUMPTION 0','IND OFF','HANDBRAKE 1']), (22,['HANDBRAKE 0','LIGHTS 00','STATUS','LIST'])]
            self.demo = dict(start=time.monotonic(), stages=collections.deque(stages))
            self.log('SYS','DEMO: 22 seconds; the odometer of the physical cluster will increase.')

    def incoming(self, line):
        if not line: return
        self.last_rx = time.monotonic()
        if line.startswith('READY='):
            self.status.update(re.findall(r'(\w+)=([^ ]+)',line))
            # Keep repetitive background status out of the terminal.
            return
        if line.startswith('ADD '):
            p = line.split()
            if len(p)>=4:
                try:
                    fid = int(p[1],16); data = ' '.join(p[3:]); key = f'{fid:03X}' + (':'+' '.join(p[4:6]) if fid==0x592 else '')
                    self.frames[key] = dict(id=f'{fid:03X}', period=int(p[2]), data=data)
                except ValueError: pass
        self.log('CAN' if line.startswith('RX ') else ('ERR' if line.startswith('ERR') else 'RX'),line)

    def simulate(self, cmd):
        p=cmd.split(); a=p[0]; s=self.status
        if a=='STATUS': self.incoming(' '.join(f'{k}={v}' for k,v in s.items())); return
        if a=='LIST':
            for f in list(self.mock_frames.values()): self.incoming(f)
            return
        if a=='NORMAL':
            s.update(READY='1',IGN='1',BASE_TX='1',RPM='800',SPEED='0',SPEED_TX='1',FUEL='50.0',FUEL_TX='1',CONS='0.0',LIGHTS='00',ABS='1',SRS='1',EPS='1',ENGINE_TX='1',RUNNING='1',GEAR_TX='0')
            self.mock_frames={i: f'ADD {i} {t} {d}' for i,t,d in [('1F6',100,'80 F0 00 00 00 00 00 00'),('21A',100,'00 00 F7'),('34F',100,'FD FF'),('0C4',200,'83 00 00 00 00 FF F1 00'),('12F',100,'3F 00 00 00 00 40 01 00'),('381',1000,'35 F0 FF 00 00 00 00 00')]}
        elif a in ('RPM','SPEED','FUEL','IGN','ABS','SRS','EPS') and len(p)==2:
            s[a]=p[1] if p[1]!='OFF' else '0'
            if a in ('SPEED','FUEL'): s[a+'_TX']='0' if p[1]=='OFF' else '1'
            if a=='IGN':
                s['BASE_TX']='1'
                if p[1]=='0': s.update(RPM='0',SPEED='0',RUNNING='0')
        elif a=='CONSUMPTION' and len(p)==2: s['CONS']=p[1]
        elif a=='ENGINE' and len(p)==2: s['ENGINE_TX']='0' if p[1]=='OFF' else '1'; s['RUNNING']='1' if p[1]=='1' else '0'
        elif a=='LIGHTS' and len(p)==2:
            s['LIGHTS']=p[1]; self.mock_frames['21A']='ADD 21A 100 '+p[1]+' 00 F7'
        elif a in ('BACKLIGHT','HIGHBEAM','FOGFRONT','FOGREAR') and len(p)==2:
            b={'BACKLIGHT':4,'HIGHBEAM':2,'FOGFRONT':32,'FOGREAR':64}[a]; v=int(s.get('LIGHTS','00'),16); s['LIGHTS']=f'{(v|b if p[1]=="1" else v&~b):02X}'; self.mock_frames['21A']='ADD 21A 100 '+s['LIGHTS']+' 00 F7'
        elif a=='IND' and len(p)==2:
            v={'OFF':'80','LEFT':'91','RIGHT':'A1','HAZARD':'B1'}[p[1]]; self.mock_frames['1F6']='ADD 1F6 100 '+v+' F0 00 00 00 00 00 00'
        elif a=='HANDBRAKE' and len(p)==2:
            self.mock_frames['34F']='ADD 34F 100 '+('FE' if p[1]=='1' else 'FD')+' FF'
        elif a=='ADD' and len(p)>=4:
            fid=f'{int(p[1],16):03X}'; key=fid+(':'+' '.join(p[4:6]) if fid=='592' else ''); self.mock_frames[key]='ADD '+fid+' '+' '.join(p[2:])
        elif a=='DEL' and len(p)==2:
            fid=f'{int(p[1],16):03X}'; self.mock_frames={k:v for k,v in self.mock_frames.items() if k.split(':')[0]!=fid}
        elif a in ('CLEAR','STOP'):
            self.mock_frames.clear()
            if a=='STOP': s.update(IGN='0',BASE_TX='0',RPM='0',SPEED='0',CONS='0',ENGINE_TX='0',RUNNING='0',EPS='0',ABS='0',SRS='0',SPEED_TX='0',FUEL_TX='0',GEAR_TX='0')
        elif a=='TIME': s['CLOCK_TX']='1'
        elif a=='TX': self.incoming('TX RESULT=0'); return
        self.incoming('OK (MOCK)')

    def lab_exchange(self, cmd, cancelled):
        # Only the lab owns the serial port while lab_active is set.
        with self.lock:
            if not self.lab_active or not self.port: raise ValueError('Arduino disconnected.')
            if cancelled.is_set(): raise ValueError('Cancelled.')
            self.log('TX',cmd)
            self.port.write((cmd+'\n').encode('ascii'))
        deadline=time.monotonic()+2.5
        while time.monotonic()<deadline:
            if cancelled.is_set(): raise ValueError('Cancelled.')
            with self.lock:
                if not self.port: raise ValueError('Arduino disconnected.')
                self.buf.extend(self.port.read(min(self.port.in_waiting,4096) or 1))
                reply=None
                while b'\n' in self.buf:
                    line,_,rest=self.buf.partition(b'\n'); self.buf=bytearray(rest)
                    line=line.decode('ascii','replace').strip()
                    self.incoming(line)
                    if cmd=='STATUS':
                        if line.startswith('READY='): reply=line
                    elif line.startswith('ERR'): raise ValueError('Firmware: '+line)
                    elif cmd in ('STOP','NORMAL','CANRESET') and line=='OK '+cmd: reply=line
                    elif cmd.startswith('TX ') and line.startswith('TX RESULT='):
                        if line!='TX RESULT=0': raise ValueError('CAN TX failed: '+line)
                        reply=line
                    elif cmd not in ('STOP','NORMAL','CANRESET') and not cmd.startswith('TX ') and line=='OK': reply=line
                if len(self.buf)>8192: self.buf.clear()
                if reply is not None: return reply
            time.sleep(.005)
        raise ValueError('No firmware acknowledgement for '+cmd)

    def worker(self):
        while self.running:
            with self.lock:
                if self.connected() and not self.maintenance and not self.lab_active:
                    try:
                        now=time.monotonic()
                        if self.port:
                            data=self.port.read(min(self.port.in_waiting,4096) or 1)
                            if data:
                                self.buf.extend(data)
                                while b'\n' in self.buf:
                                    line, _, rest=self.buf.partition(b'\n'); self.buf=bytearray(rest)
                                    self.incoming(line.decode('ascii','replace').strip())
                                if len(self.buf)>8192: self.buf.clear()
                        if self.demo:
                            stages=self.demo['stages']
                            if stages and now-self.demo['start']>=stages[0][0]: self.queue.extend(stages.popleft()[1]+['LIST'])
                            if not stages and not self.queue: self.demo=None; self.log('SYS','DEMO finished.')
                        if self.beam.sock:
                            self.beam.drain(now)
                        if now>=self.next_poll and not self.queue:
                            self.queue.append('STATUS'); self.next_poll=now+1.0
                            if self.beam.sock: self.queue.append('LIST')
                        if self.beam.sock and not self.queue and now>=self.next_send:
                            cmds=self.beam.commands(now)
                            if cmds:
                                # Only newest state; write one batch, never queue old telemetry.
                                if self.mock:
                                    for cmd in cmds: self.simulate(cmd)
                                else: self.port.write(('\n'.join(cmds)+'\n').encode('ascii'))
                                for cmd in cmds:
                                    if cmd.startswith('CC '): self.log('TX',cmd)
                                self.next_send=now+.005
                        if self.queue and now>=self.next_send:
                            cmd=self.queue.popleft(); self.next_send=now+(0.005 if self.beam.sock else 0.065)
                            if cmd=='LIST': self.frames.clear()
                            if cmd!='STATUS' and not (self.beam.sock and cmd.split()[0] in ('SPEED','RPM','FUEL','COOLANT','OILTEMP')): self.log('TX',cmd)
                            if self.mock: self.simulate(cmd)
                            else: self.port.write((cmd+'\n').encode('ascii'))
                    except Exception as e:
                        self.error=str(e); self.log('ERR',str(e)); self.disconnect()
            time.sleep(.005)

    def snapshot(self, after):
        with self.lock:
            return dict(connected=self.connected(), port=self.name, mock=self.mock, error=self.error, settings=self.settings.copy(), status=self.status.copy(), frames=list(self.frames.values()), demo=bool(self.demo), beam=self.beam.snapshot(), queue=len(self.queue), last_rx_age=round(time.monotonic()-self.last_rx,1) if self.last_rx else None, logs=[x for x in self.logs if x['id']>after], seq=self.seq)

    mock_frames={}

B=Bridge()
LAB=CameraLab(discovery_path(B.settings['discovery_root']), require_existing=bool(B.settings['discovery_root'].strip()))

def storage_settings():
    with B.lock:
        return dict(configured=B.settings['discovery_root'],active=str(LAB.root),default=str(DEFAULT_DISCOVERY_ROOT),restart_required=discovery_path(B.settings['discovery_root'])!=LAB.root)

def set_storage(value):
    with B.lock:
        if B.lab_active or B.maintenance: raise ValueError('Stop the Discovery test first.')
        p=discovery_path(value)
        if not value.strip(): p.mkdir(parents=True,exist_ok=True)
        if not p.is_dir(): raise ValueError('Folder does not exist. Create it in Explorer first.')
        with tempfile.NamedTemporaryFile(dir=p,prefix='.licznik-write-test-',delete=True) as probe:
            probe.write(b'lic-znik'); probe.flush()
        old=B.settings['discovery_root']
        B.settings['discovery_root']=str(p) if value.strip() else ''
        try: B.save_settings(strict=True)
        except OSError:
            B.settings['discovery_root']=old
            raise
        return storage_settings()
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def respond(self, obj, code=200):
        data=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(code); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(data)
    def allowed(self):
        host=self.headers.get('Host','').split(':')[0]
        return host in ('localhost','127.0.0.1')
    def do_GET(self):
        if not self.allowed(): return self.respond({'error':'Local only'},403)
        from urllib.parse import urlparse,parse_qs
        u=urlparse(self.path)
        if u.path=='/api/maintenance': return self.respond(M.status())
        if u.path=='/api/maintenance/storage': return self.respond(storage_settings())
        if u.path=='/api/discovery/state': return self.respond(LAB.snapshot())
        if u.path=='/api/discovery/history':
            try: offset=max(0,int(parse_qs(u.query).get('offset',['0'])[0]))
            except ValueError: return self.respond({'error':'Invalid offset'},400)
            return self.respond({'results':LAB.history(offset=offset)})
        if u.path=='/api/discovery/sweep/feed':
            try: offset=max(0,int(parse_qs(u.query).get('offset',['0'])[0]))
            except ValueError: return self.respond({'error':'Invalid offset'},400)
            return self.respond(LAB.sweep_feed(offset))
        if u.path=='/api/discovery/preview' or u.path.startswith('/api/discovery/image/'):
            try:
                if u.path.endswith('/preview'): data,kind=LAB.jpeg(),'image/jpeg'
                else:
                    parts=u.path.split('/')
                    if len(parts)!=6: raise ValueError('Invalid image.')
                    data=LAB.image(parts[4],parts[5])
                    kind='image/jpeg' if data.startswith(b'\xff\xd8') else 'image/webp' if data[:4]==b'RIFF' and data[8:12]==b'WEBP' else 'image/png'
                self.send_response(200); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(data); return
            except (ValueError,OSError,ImportError): return self.respond({'error':'Image unavailable'},404)
        if u.path=='/api/integrations/beamng':
            try: return self.respond(M.beamng_status())
            except (OSError, ValueError) as e: return self.respond({'error':str(e)},400)
        if u.path=='/api/state':
            try: after=int(parse_qs(u.query).get('after',['0'])[0])
            except ValueError: after=0
            return self.respond(B.snapshot(after))
        if u.path=='/api/ports':
            ports=[dict(id=p.device,name=p.description) for p in list_ports.comports()] if serial else []
            return self.respond({'ports':ports,'driver':serial is not None,'settings':B.settings.copy()})
        name={'/':'index.html','/app.js':'app.js','/style.css':'style.css','/discovery.js':'discovery.js'}.get(u.path)
        if not name: return self.respond({'error':'Not found'},404)
        data=(ROOT/'web'/name).read_bytes(); self.send_response(200); self.send_header('Content-Type',{'index.html':'text/html','app.js':'application/javascript','discovery.js':'application/javascript','style.css':'text/css'}[name]+'; charset=utf-8'); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(data)
    def do_POST(self):
        if not self.allowed() or (self.headers.get('Origin') and self.headers['Origin'] not in ('http://'+self.headers['Host'],)):
            return self.respond({'error':'Local only'},403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=16000 or not self.headers.get('Content-Type','').startswith('application/json'): raise ValueError('JSON required.')
            j=json.loads(self.rfile.read(n)); path=self.path
            if path.startswith('/api/discovery/'):
                if self.headers.get('Origin') != 'http://'+self.headers['Host'] or not hmac.compare_digest(self.headers.get('X-Licznik-Token',''), M.TOKEN):
                    return self.respond({'error':'Invalid local token or origin.'},403)
                if path=='/api/discovery/connect': LAB.connect(j.get('url'))
                elif path=='/api/discovery/disconnect': LAB.disconnect()
                elif path=='/api/discovery/quiet': B.enter_discovery()
                elif path=='/api/discovery/reference': B.enter_discovery(profile=True)
                elif path=='/api/discovery/test': LAB.start(B,j)
                elif path=='/api/discovery/sweep': LAB.start_sweep(B,j)
                elif path=='/api/discovery/cancel': LAB.cancel.set()
                elif path=='/api/discovery/led':
                    cmd=j.get('command')
                    if cmd not in ('CAMLED 0','CAMLED 1','CAMLED PULSE 2000'): raise ValueError('Invalid LED command.')
                    with B.lock:
                        if B.maintenance or B.lab_active: raise ValueError('Server busy; cancel the Discovery test first.')
                        if not B.port or B.mock: raise ValueError('Connect physical Arduino first.')
                        B.enqueue([cmd],cancel=False)
                else: return self.respond({'error':'Not found'},404)
                return self.respond({'ok':True})
            if path.startswith('/api/maintenance/') or path=='/api/integrations/beamng/install':
                if self.headers.get('Origin') != 'http://'+self.headers['Host'] or not hmac.compare_digest(self.headers.get('X-Licznik-Token',''), M.TOKEN):
                    return self.respond({'error':'Invalid maintenance token or origin.'},403)
                if not M.LOCK.acquire(blocking=False): return self.respond({'error':'Another maintenance operation is running.'},409)
                try:
                    if B.maintenance: return self.respond({'error':'Server is restarting.'},409)
                    if path=='/api/maintenance/storage': return self.respond(set_storage(j.get('path')))
                    if path=='/api/maintenance/check': return self.respond(M.check_update())
                    if path=='/api/integrations/beamng/install': return self.respond(M.install_integration(j.get('folder')))
                    if path in ('/api/maintenance/restart','/api/maintenance/update'):
                        if M.STATE is None: raise ValueError('Start via START.bat to enable web restart and update.')
                        with B.lock:
                            if B.lab_active: return self.respond({'error':'Cancel the Discovery test first.'},409)
                            B.maintenance=True
                            self.server.exit_code=76 if path.endswith('/update') else 75
                        try: return self.respond({'ok':True,'instance':M.INSTANCE},202)
                        finally: threading.Thread(target=self.server.shutdown,daemon=True).start()
                    return self.respond({'error':'Not found'},404)
                finally: M.LOCK.release()
            with B.lock:
                if B.maintenance: return self.respond({'error':'Server is restarting.'},409)
                if B.lab_active: return self.respond({'error':'Discovery test running. Cancel it in Discovery Lab first.'},409)
                if path=='/api/connect': B.connect_and_start(j['port'],j.get('udp_port'),j.get('rpm_max'))
                elif path=='/api/disconnect': B.disconnect()
                elif path=='/api/commands': B.enqueue(j['commands'])
                elif path=='/api/sync': B.enqueue(B.clock_commands(),cancel=False)
                elif path=='/api/beam/start': B.start_beam(int(j.get('port',B.settings['udp_port'])),int(j.get('rpm_max',B.settings['rpm_max'])))
                elif path=='/api/beam/stop': B.stop_beam()
                elif path=='/api/rpm-mode': B.set_rpm_mode(j['mode'],j['source_max'])
                elif path=='/api/demo': B.start_demo()
                elif path=='/api/demo/stop':
                    with B.lock: B.cancel_demo()
                else: return self.respond({'error':'Not found'},404)
                return self.respond({'ok':True,'queued':len(B.queue)})
        except Exception as e: return self.respond({'error':str(e)},400)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8765); p.add_argument('--no-browser',action='store_true'); a=p.parse_args()
    http=ThreadingHTTPServer(('127.0.0.1',a.port),Handler); url=f'http://127.0.0.1:{a.port}/'; print('lic-znik: '+url,flush=True)
    http.exit_code=0
    B.auto_start()
    if not a.no_browser: threading.Timer(.5,lambda:webbrowser.open(url)).start()
    try: http.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        LAB.cancel.set()
        if B.maintenance: B.maintenance_disconnect()
        else: B.running=False; B.disconnect()
        http.server_close()
    return http.exit_code
if __name__=='__main__': sys.exit(main())
