"""Install the BeamNG protocol into the active user folder, or flash a selected Leonardo."""
import argparse, os, pathlib, re, shutil, socket, subprocess, sys, json, time
from profiles import PROFILES, DEFAULT_PROFILE
ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = pathlib.Path(os.environ.get('LOCALAPPDATA') or pathlib.Path.home()/'.config')/'E90Control'

def confirm(prompt):
    while True:
        answer=input(prompt+' [y/N]: ').strip().lower()
        if answer in ('y','yes'): return True
        if answer in ('','n','no'): return False
        print('Please enter y or n.')

def beamng_folder(base=None):
    base = pathlib.Path(base or pathlib.Path(os.environ.get('LOCALAPPDATA', str(pathlib.Path.home()/'.local/share')))/'BeamNG')
    ini=base/'BeamNG.drive.ini'
    if ini.is_file():
        for line in ini.read_text(encoding='utf-8-sig',errors='replace').splitlines():
            m=re.match(r'\s*userFolder\s*=\s*(.*?)\s*$',line,re.I)
            if m and m[1]:
                raw=m[1].strip('"'); path=pathlib.Path(os.path.expandvars(raw)).expanduser()
                return (path if path.is_absolute() else base/path).resolve()
    default=base/'BeamNG.drive'/'current'
    if default.is_dir(): return default.resolve()
    if ini.is_file():
        m=re.search(r'^\s*version\s*=\s*(\d+\.\d+)(?:\.\d+)*\s*$',ini.read_text(encoding='utf-8-sig',errors='replace'),re.M)
        if m and (base/'BeamNG.drive'/m[1]).is_dir(): return (base/'BeamNG.drive'/m[1]).resolve()
    saved=CONFIG/'beamng_path.txt'
    if saved.is_file(): return pathlib.Path(saved.read_text(encoding='utf-8').strip()).expanduser().resolve()
    return default

def install_beamng(folder):
    folder=pathlib.Path(folder).resolve()
    if not folder.is_dir() or not (folder/'mods').is_dir() and not (folder/'settings').is_dir():
        raise ValueError('No active User Folder with a mods or settings directory found. Select the folder in the BeamNG launcher.')
    dest=folder/'mods/unpacked/e90control/lua/vehicle/protocols/e90control.lua'
    data=(ROOT/'lua'/'e90control.lua').read_bytes()
    if dest.exists() and dest.read_bytes()==data: return dest,False
    if dest.exists():
        backup=CONFIG/'backups'/f'e90control-{time.time_ns()}.lua'; backup.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(dest,backup)
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_suffix('.tmp'); tmp.write_bytes(data); tmp.replace(dest)
    return dest,True

def ensure_stopped():
    # Standard lic-znik server. User must also close any nonstandard server / serial monitor.
    with socket.socket() as s:
        s.settimeout(.3)
        if s.connect_ex(('127.0.0.1',8765))==0: raise ValueError('Close the lic-znik server before flashing firmware.')

def cli_path():
    found=shutil.which('arduino-cli')
    if found: return found
    for p in (pathlib.Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Arduino CLI'/'arduino-cli.exe', pathlib.Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft/WinGet/Links/arduino-cli.exe'):
        if p.is_file(): return str(p)
    raise ValueError('Arduino CLI is missing. Install it with: winget install --id ArduinoSA.CLI --exact; then run FLASH.bat again.')

def flash(port):
    ensure_stopped()
    try: cli=cli_path()
    except ValueError:
        if not shutil.which('winget') or not confirm('Arduino CLI is missing. Install via winget?'): raise
        subprocess.run(['winget','install','--id','ArduinoSA.CLI','--exact'],check=True)
        cli=cli_path()
    profile=PROFILES[DEFAULT_PROFILE]; fqbn=profile['fqbn']
    from serial.tools import list_ports
    ports={p.device:p.description for p in list_ports.comports()}
    print('Available ports:',ports)
    if not port:
        try: port=json.loads((CONFIG/'settings.json').read_text(encoding='utf-8')).get('com','')
        except (OSError,ValueError): port=''
        port=input(f'Arduino Leonardo port [{port or "none"}]: ').strip() or port
    if port not in ports or not re.fullmatch(r'COM[1-9][0-9]*',port,re.I): raise ValueError('Select an available Leonardo COM port.')
    if not confirm(f'Flash E90 firmware v0.4.3 to Leonardo {port} ({ports[port]})?'):
        print('Flash cancelled.'); return
    def run(*args): subprocess.run([cli,*args],check=True)
    run('core','update-index'); run('core','install','arduino:avr'); run('lib','update-index'); run('lib','install','mcp_can@1.5.1')
    sketch=ROOT/profile['firmware']
    run('compile','--fqbn',fqbn,'--upload','--port',port,str(sketch.parent))
    print('Firmware uploaded. Run START.bat; select the new COM port if it changed.')

def main():
    p=argparse.ArgumentParser(); p.add_argument('action',choices=['beamng','flash']);p.add_argument('--auto',action='store_true');p.add_argument('--folder');p.add_argument('--port');a=p.parse_args()
    try:
        if a.action=='flash': flash(a.port); return 0
        folder=pathlib.Path(a.folder) if a.folder else beamng_folder()
        try: dest,changed=install_beamng(folder)
        except ValueError:
            if a.auto: print('BeamNG: User Folder not detected. Run INSTALL.bat.'); return 0
            folder=pathlib.Path(input('Paste the User Folder path from the BeamNG launcher: ').strip().strip('"')); dest,changed=install_beamng(folder)
            CONFIG.mkdir(parents=True,exist_ok=True); (CONFIG/'beamng_path.txt').write_text(str(folder.resolve()),encoding='utf-8')
        print('BeamNG:', 'installed / restart the game' if changed else 'mod is up to date', dest)
        return 0
    except (OSError,ValueError,subprocess.CalledProcessError) as e: print('Error:',e); return 1
if __name__=='__main__': sys.exit(main())
