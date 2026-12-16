"""OutGauge and optional E90 supplemental protocol (localhost UDP)."""
import math, socket, struct, time
from collections import deque
from profiles import map_rpm
PACKET = struct.Struct('<I4sHBB7fII3f16s16s')
EXTRA = struct.Struct('<4s7i')
EXTRA_FIELDS = ('backlight','fog','left','right','abs_active','check_engine','engine_running')
DAMAGE_FIELDS = ('radiator_leak', 'impact_damage', 'head_gasket', 'reduced_torque', 'engine_disabled', 'hydrolocked', 'hydrolocking', 'engine_locked', 'block_melted', 'cylinder_damage', 'overrev_mild', 'overtorque_mild', 'overrev_severe', 'overtorque_severe', 'oil_starvation', 'piston_rings', 'rod_bearings', 'turbo_damage', 'coolant_hot', 'exhaust_broken')
EXTRA6_FIELDS = EXTRA_FIELDS + ('esc_active','esc_lamp','tcs_active','tcs_lamp') + DAMAGE_FIELDS
EXTRA6 = struct.Struct('<4s' + str(len(EXTRA6_FIELDS)) + 'i')
EXTRA7_FIELDS = EXTRA6_FIELDS + ('damage_api','engine_present','device_disabled','device_broken')
EXTRA7 = struct.Struct('<4s' + str(len(EXTRA7_FIELDS)) + 'i')
EXTRA8_FIELDS = EXTRA7_FIELDS + ('boost_mbar',)
EXTRA8 = struct.Struct('<4s' + str(len(EXTRA8_FIELDS)) + 'i')
EXTRA9_FIELDS = EXTRA8_FIELDS + ('fuel_10ul','odo_cm','vehicle_id','reset_seq')
EXTRA9 = struct.Struct('<4s' + str(len(EXTRA9_FIELDS)) + 'i')
# CC24: user-confirmed yellow brake symbol as an ABS intervention cue, simulator only.
ABS_CC_ID = 24
NUMERIC_EXTRA = {'boost_mbar','fuel_10ul','odo_cm','vehicle_id','reset_seq'}

def decode(data):
    if len(data) not in (PACKET.size, PACKET.size+4): return None
    a=PACKET.unpack_from(data)
    if a[1] != b'beam' or not all(math.isfinite(x) for x in (*a[5:12],*a[14:17])): return None
    return dict(speed=abs(a[5])*3.6,rpm=max(0,a[6]),boost=max(0,a[7]) if a[2]&8192 else 0.,turbo=bool(a[2]&8192),coolant=a[8],fuel=a[9],oil=a[11],available=a[12],lights=a[13],gear=a[3]-1,throttle=a[14])

def decode_extra(raw):
    if len(raw)==EXTRA9.size and raw[:4]==b'E909':
        fmt, names = EXTRA9, EXTRA9_FIELDS
    elif len(raw)==EXTRA8.size and raw[:4]==b'E908':
        fmt, names = EXTRA8, EXTRA8_FIELDS
    elif len(raw)==EXTRA7.size and raw[:4]==b'E907':
        fmt, names = EXTRA7, EXTRA7_FIELDS
    elif len(raw)==EXTRA6.size and raw[:4]==b'E906':
        fmt, names = EXTRA6, EXTRA6_FIELDS
    elif len(raw)==EXTRA.size and raw[:4]==b'E904':
        fmt, names = EXTRA, EXTRA_FIELDS
    else: return None
    _, *values = fmt.unpack(raw)
    if any(v not in (-1,0,1) for k,v in zip(names,values) if k not in NUMERIC_EXTRA): return None
    for k,v in zip(names,values):
        if k=='boost_mbar' and not -1<=v<=100000: return None
        if k in NUMERIC_EXTRA-{'boost_mbar'} and v < -1: return None
    return dict(zip(names, values), protocol=raw[:4].decode('ascii'))

class FuelEconomy:
    """Rolling measured tank loss / odometer delta; no throttle/boost estimate."""
    def __init__(self):
        self.samples=deque(); self.key=None; self.value=None; self.reason='brak danych'; self.last_at=None
    def reset(self,reason='oczekiwanie na pomiar'):
        self.samples.clear(); self.key=None; self.value=None; self.reason=reason; self.last_at=None
    def update(self,now,e):
        f=e.get('fuel_10ul',-1); o=e.get('odo_cm',-1)
        if f<0 or o<0:
            self.reset('brak danych o litrach lub dystansie'); return
        key=(e.get('vehicle_id',-1),e.get('reset_seq',-1))
        if self.samples:
            t,pf,po=self.samples[-1]; dt=now-t
            # Reset/refuel, vehicle switch, discontinuity, or odometer wrap.
            if key!=self.key or dt>1.0 or o<po or f>pf+10 or pf-f>100000 or o-po>max(1000,dt*15000):
                self.reset('nowy pomiar po zmianie stanu')
        self.key=key; self.last_at=now
        if self.samples and now==self.samples[-1][0]: self.samples[-1]=(now,f,o)
        else: self.samples.append((now,f,o))
        while len(self.samples)>1 and self.samples[1][0]<=now-0.8: self.samples.popleft()
        t0,f0,o0=self.samples[0]; distance=o-o0
        if now-t0<0.4 or distance<300:
            self.value=None; self.reason='za krótki odcinek / postój'; return
        # 10 µL per fuel tick and cm per distance tick => 100 L/100 km per tick ratio.
        self.value=max(0.,100.*(f0-f)/distance); self.reason='pomiar paliwa i dystansu'

class OutGauge:
    def __init__(self):
        self.rpm_mode='direct'; self.source_rpm_max=8000; self.rpm_sent=0
        self.sock=None; self.port=4444; self.rpm_max=4000; self.last=None; self.received=0; self.latest=None
        self.last_sent={}; self.left=self.right=-100.; self.next_update=0; self.timedout=False; self.started=0
        self.extra=None; self.extra_at=-100.; self.extra_count=0; self.hot=False; self.warning_ids=set(); self.warnings=False; self.consumption_gauge=True; self.abs_lamp=True; self.abs_active=False; self.abs_event=0; self.last_abs_event=-100.; self.target_mpg=None; self.boost_source=None; self.boost_bar=None; self.next_mil_refresh=0; self.economy=FuelEconomy(); self.consumption_actual=None; self.consumption_sent=None; self.consumption_reason='brak danych'
    def start(self,port,rpm_max,warnings=False,consumption_gauge=True,abs_lamp=True):
        if self.sock: raise ValueError('BeamNG już aktywne.')
        if not 1024<=port<=65535 or rpm_max not in (4000,6000): raise ValueError('Nieprawidłowy port lub zakres RPM.')
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        try: s.bind(('127.0.0.1',port)); s.setblocking(False)
        except OSError: s.close(); raise ValueError(f'Nie można otworzyć UDP {port}. Sprawdź czy SimHub lub inny program nie używa portu.')
        self.rpm_sent=0
        self.sock=s; self.port=port; self.rpm_max=rpm_max; self.last=None; self.received=0; self.latest=None; self.last_sent={}; self.left=self.right=-100.; self.next_update=0; self.timedout=False; self.started=time.monotonic()
        self.extra=None; self.extra_at=-100.; self.extra_count=0; self.hot=False; self.warning_ids=set(); self.warnings=warnings; self.consumption_gauge=consumption_gauge; self.abs_lamp=abs_lamp; self.abs_active=False; self.abs_event=0; self.last_abs_event=-100.; self.target_mpg=None; self.boost_source=None; self.boost_bar=None; self.next_mil_refresh=0; self.economy=FuelEconomy(); self.consumption_actual=None; self.consumption_sent=None; self.consumption_reason='brak danych'
    def stop(self):
        if self.sock: self.sock.close()
        self.sock=None
    def extra_live(self,now): return self.extra if now-self.extra_at<.5 else None
    def snapshot(self):
        now=time.monotonic(); age=now-self.last if self.last is not None else None
        return dict(enabled=self.sock is not None,port=self.port,rpm_max=self.rpm_max,rpm_mode=self.rpm_mode,source_rpm_max=self.source_rpm_max,rpm_sent=self.rpm_sent,packets=self.received,age=round(age,2) if age is not None else None,live=self.sock is not None and age is not None and age<1.5,data=self.latest,extra=self.extra_live(now),extra_count=self.extra_count,hot=self.hot,warnings=self.warnings,consumption_gauge=self.consumption_gauge,warning_ids=sorted(self.warning_ids),abs_lamp=self.abs_lamp,abs_active=self.abs_active,abs_event=self.abs_event,target_mpg=self.target_mpg,boost_source=self.boost_source,boost_bar=self.boost_bar,consumption_actual=self.consumption_actual,consumption_sent=self.consumption_sent,consumption_reason=self.consumption_reason)
    def drain(self,now):
        if not self.sock: return
        for _ in range(256):
            try: raw,_=self.sock.recvfrom(1024)
            except (BlockingIOError,OSError): break
            e=decode_extra(raw)
            if e is not None:
                # A duplicate older mod must not overwrite live newer data.
                if self.extra and now-self.extra_at<.5 and e['protocol']<self.extra['protocol']:
                    continue
                self.extra=e; self.extra_at=now; self.extra_count+=1; self.economy.update(now,e); continue
            d=decode(raw)
            if d is None: continue
            self.latest=d; self.last=now; self.received+=1
            if d['lights'] & 32: self.left=now
            if d['lights'] & 64: self.right=now
    def reset_commands(self):
        cmds=['SPEED 0','RPM 0','ENGINE 0','IND OFF','LIGHTS 00','HANDBRAKE 0','CONSUMPTION 0']
        cmds.extend(f'CC {i} 0' for i in sorted(self.warning_ids)); self.warning_ids.clear(); self.hot=False; self.abs_active=False; self.target_mpg=None; self.boost_source=None; self.boost_bar=None; self.next_mil_refresh=0; self.economy=FuelEconomy(); self.consumption_actual=None; self.consumption_sent=None; self.consumption_reason='brak danych'
        return cmds
    def commands(self,now):
        if not self.sock: return []
        if self.last is None or now-self.last>=1.5:
            if self.timedout or (self.last is None and now-self.started<1.5): return []
            self.timedout=True; self.rpm_sent=0; self.last_sent={}; self.left=self.right=-100.
            return self.reset_commands()
        if now<self.next_update: return []
        self.next_update=now+1/30; self.timedout=False; d=self.latest; e=self.extra_live(now) or {}
        clamp=lambda x,lo,hi: max(lo,min(hi,x))
        l=now-self.left<.85; r=now-self.right<.85
        if e.get('left',-1)>=0: l=bool(e['left'])
        if e.get('right',-1)>=0: r=bool(e['right'])
        running=bool(e['engine_running']) if e.get('engine_running',-1)>=0 else d['rpm']>50
        self.rpm_sent=map_rpm(d['rpm'], self.rpm_max, self.rpm_mode, self.source_rpm_max)
        desired={'RPM':str(self.rpm_sent), 'SPEED':str(round(clamp(d['speed'],0,260))), 'ENGINE':str(int(running)), 'FUEL':str(round(clamp(d['fuel'],0,1)*100)), 'COOLANT':str(round(clamp(d['coolant'],0,150))), 'OILTEMP':str(round(clamp(d['oil'],0,150)))}
        high=bool(d['lights']&2) if d['available']&2 else False
        # bit 12 is an extension in some OutGauge variants; use only if advertised.
        back=bool(e['backlight']) if e.get('backlight',-1)>=0 else bool(d['lights']&4096) if d['available']&4096 else high
        fog=bool(e['fog']) if e.get('fog',-1)>=0 else bool(d['lights']&32768) if d['available']&32768 else False
        desired['LIGHTS']=f'{(4 if back or high else 0)|(2 if high else 0)|(32 if fog else 0):02X}'
        if d['available']&4: desired['HANDBRAKE']=str(int(bool(d['lights']&4)))
        if d['available']&(32|64) or e.get('left',-1)>=0 or e.get('right',-1)>=0: desired['IND']='HAZARD' if l and r else 'LEFT' if l else 'RIGHT' if r else 'OFF'
        # Direct Lua boost (documented PSI converted in Lua), otherwise standard OutGauge BAR.
        boost=e.get('boost_mbar',-1)
        self.boost_source='Lua' if boost>=0 else 'OutGauge' if d['turbo'] else 'brak danych'
        self.boost_bar=boost/1000 if boost>=0 else d['boost'] if d['turbo'] else None
        # Normal BMW consumption gauge, driven only by measured tank loss and distance.
        # Turbo is retained in diagnostics but never drives 1D0.
        self.target_mpg=None; self.consumption_actual=None; self.consumption_sent=None
        self.consumption_reason=self.economy.reason if e else 'brak aktualnych danych Lua'
        if not self.consumption_gauge:
            self.consumption_reason='wyłączone'
        elif not running or d['speed']<3:
            self.consumption_reason='postój / silnik wyłączony'
            self.economy.reset(self.consumption_reason)
        elif e and self.economy.value is not None:
            self.consumption_actual=self.economy.value
            self.consumption_sent=round(clamp(self.consumption_actual,0,30),1)
            if self.consumption_sent>0: self.target_mpg=282.481/self.consumption_sent
        desired['CONSUMPTION']=f'{self.consumption_sent if self.consumption_sent is not None else 0:.1f}'
        # ABS intervention is a simulator-only visual cue. Never disable the emulated ABS ECU.
        active=e.get('abs_active',-1)==1
        if active and not self.abs_active and now-self.last_abs_event>=.5:
            self.abs_event+=1; self.last_abs_event=now
        self.abs_active=active
        cmds=[k+' '+v for k,v in desired.items() if self.last_sent.get(k)!=v]
        self.last_sent.update(desired)
        if d['coolant']>=115: self.hot=True
        elif d['coolant']<=108: self.hot=False
        target=set()
        if self.abs_lamp and active: target.add(ABS_CC_ID)
        if self.warnings:
            # Experimental Check Control, not confirmed on physical hardware. Oil bit can mean oil temperature in some game builds; never infer oil pressure from zero placeholder.
            if self.hot: target.add(39)
            if d['available']&256 and d['lights']&256 and running: target.add(212)
            # The stock documented OutGauge does not expose Check Engine.
            # Some extended implementations advertise bit 13; do not assume it is available.
            # Lua checkengine is documented as an engine disabled by damage, not a stall.
            if d['available'] & 8192 and d['lights'] & 8192:
                target.add(34)
            # Damage tracker values are independent of electrics.checkengine.
            mild = ('radiator_leak','impact_damage','head_gasket','overrev_mild','overtorque_mild','piston_rings','rod_bearings','turbo_damage','exhaust_broken','hydrolocking')
            severe = ('reduced_torque','engine_disabled','hydrolocked','engine_locked','block_melted','cylinder_damage','overrev_severe','overtorque_severe')
            if any(e.get(k,-1)==1 for k in mild): target.add(34)
            if e.get('check_engine',-1)==1 or e.get('device_disabled',-1)==1 or e.get('device_broken',-1)==1 or any(e.get(k,-1)==1 for k in severe): target.update((29,34))
            if e.get('oil_starvation',-1)==1: target.add(212)
            if e.get('coolant_hot',-1)==1: target.add(39)
            # Mirror actual game lamp pulses. If only active is available, blink at 3 Hz.
            # Keep the existing ESC/TCS lamp mapping unchanged.
            def lamp(active_key,lamp_key):
                state=e.get(lamp_key,-1)
                if state>=0: return state==1
                return e.get(active_key,-1)==1 and int(now*6)%2==0
            esc=lamp('esc_active','esc_lamp'); tc=lamp('tcs_active','tcs_lamp')
            if esc: target.add(215)
            if tc: target.add(357)
            # Standard OutGauge TC bit conflates active/disabled; mirror lamp only when Lua has neither signal.
            if all(e.get(k,-1)<0 for k in ('esc_active','esc_lamp','tcs_active','tcs_lamp')) and d['available']&16 and d['lights']&16:
                target.add(215)
        for i in sorted(self.warning_ids-target): cmds.append(f'CC {i} 0')
        for i in sorted(target-self.warning_ids): cmds.append(f'CC {i} 1')
        # Refresh only the standalone MIL every 5 s; don't replay LCD/gong warnings.
        if now>=self.next_mil_refresh:
            if 34 in target and 34 in self.warning_ids: cmds.append('CC 34 1')
            self.next_mil_refresh=now+5
        self.warning_ids=target
        return cmds
