"""Local maintenance API; no arbitrary commands or update URLs are accepted."""
import hashlib, json, os, pathlib, secrets, threading
import setup_tool
import updater

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = os.environ.get('LICZNIK_MAINTENANCE_FILE')
STATE = pathlib.Path(STATE) if STATE else None
INSTANCE = secrets.token_hex(16)
TOKEN = secrets.token_hex(32)
VERSION = (ROOT / 'VERSION').read_text(encoding='ascii').strip()
LOCK = threading.Lock()


def write_state(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data), encoding='utf-8')
    tmp.replace(path)


def status():
    last = None
    if STATE:
        try: last = json.loads(STATE.read_text(encoding='utf-8'))
        except (OSError, ValueError): pass
    return dict(instance=INSTANCE, token=TOKEN, version=VERSION, managed=STATE is not None, last=last)


def beamng_status(folder=None):
    folder = pathlib.Path(folder).expanduser().resolve() if folder else setup_tool.beamng_folder()
    valid = folder.is_dir() and ((folder/'mods').is_dir() or (folder/'settings').is_dir())
    dest = folder/'mods/unpacked/e90control/lua/vehicle/protocols/e90control.lua'
    state = 'not detected'
    if valid:
        state = 'not installed'
        if dest.is_file():
            state = 'installed' if dest.read_bytes() == (ROOT/'lua'/'e90control.lua').read_bytes() else 'update available'
    return dict(folder=str(folder), state=state, valid=valid)


def install_integration(folder):
    if folder is not None and (not isinstance(folder,str) or len(folder)>4096):
        raise ValueError('Invalid User Folder path.')
    target = pathlib.Path(folder).expanduser().resolve() if folder else setup_tool.beamng_folder()
    dest, changed = setup_tool.install_beamng(target)
    if folder:
        setup_tool.CONFIG.mkdir(parents=True,exist_ok=True)
        (setup_tool.CONFIG/'beamng_path.txt').write_text(str(target),encoding='utf-8')
    return dict(**beamng_status(str(target)), changed=changed, message='Module installed. Reload the vehicle or restart BeamNG.' if changed else 'Module is already up to date.')


def check_update():
    sha, tree = updater.remote()
    doc = json.loads(updater.get(updater.API+'/git/trees/'+tree+'?recursive=1',4*1024*1024))
    if doc.get('truncated'): raise ValueError('Incomplete repository tree.')
    remote_version = updater.get('https://raw.githubusercontent.com/'+updater.REPO+'/'+sha+'/VERSION',1024).decode('ascii').strip()
    changed = False
    for e in doc['tree']:
        if e['type']=='tree': continue
        if e['type']!='blob' or e['mode'] not in ('100644','100755'): raise ValueError('Unsupported file type in repository.')
        p = updater.safe_path(e['path'], ROOT)
        if not p.is_file(): changed=True; continue
        data=p.read_bytes()
        if hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()!=e['sha']: changed=True
    return dict(current=VERSION, remote=remote_version, revision=sha[:8], available=changed)
