"""Update from an immutable main-branch snapshot; preserve local config and back up changed files."""
import argparse, hashlib, io, json, os, pathlib, re, shutil, socket, subprocess, sys, tempfile, time, urllib.request, zipfile
ROOT=pathlib.Path(__file__).resolve().parent
REPO='vejinnovem/lic-znik'
API='https://api.github.com/repos/'+REPO
CONFIG=pathlib.Path(os.environ.get('LOCALAPPDATA') or pathlib.Path.home()/'.config')/'E90Control'
MARKER=ROOT/'.licznik-commit'

def get(url,limit=16*1024*1024):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'lic-znik-updater','Accept':'application/vnd.github+json'}),timeout=15) as r:
        data=r.read(limit+1)
    if len(data)>limit: raise ValueError('Przekroczono limit rozmiaru pobrania.')
    return data

def remote():
    doc=json.loads(get(API+'/commits/main',1024*1024)); sha=doc['sha']; tree=doc['commit']['tree']['sha']
    if not all(re.fullmatch(r'[0-9a-f]{40}',x) for x in (sha,tree)): raise ValueError('Nieprawidłowy identyfikator Git.')
    return sha,tree

def safe_path(name,root):
    p=pathlib.PurePosixPath(name)
    if not p.parts or p.is_absolute() or any(x in ('.','..','.git') or ':' in x or '\\' in x for x in p.parts): raise ValueError('Niebezpieczna ścieżka: '+name)
    if p.parts[0] in ('settings.json','.licznik-commit') or p.parts[0].startswith('.licznik-update-'): raise ValueError('Aktualizacja zawiera plik lokalny: '+name)
    out=root.joinpath(*p.parts)
    if not out.resolve().is_relative_to(root.resolve()) or out.is_symlink(): raise ValueError('Ścieżka poza katalogiem projektu: '+name)
    return out

def verified_files(raw,tree_doc):
    if tree_doc.get('truncated'): raise ValueError('Niekompletne drzewo repozytorium.')
    entries={e['path']:e['sha'] for e in tree_doc['tree'] if e['type']=='blob' and e['mode'] in ('100644','100755')}
    if any(e['type'] not in ('blob','tree') or (e['type']=='blob' and e['mode'] not in ('100644','100755')) for e in tree_doc['tree']): raise ValueError('Nieobsługiwany typ pliku w repozytorium.')
    result={}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        total=0
        for i in z.infolist():
            if i.is_dir(): continue
            parts=i.filename.split('/',1)
            if len(parts)!=2 or parts[1] not in entries: raise ValueError('Nieoczekiwany plik archiwum: '+i.filename)
            name=parts[1]; safe_path(name,ROOT)
            total+=i.file_size
            if total>32*1024*1024 or name in result: raise ValueError('Za duże lub powtórzone pliki archiwum.')
            data=z.read(i); actual=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
            if actual!=entries[name]: raise ValueError('Niezgodność Git SHA: '+name)
            result[name]=data
    if result.keys()!=entries.keys() or not {'VERSION','server.py','START.bat','updater.py'}.issubset(result): raise ValueError('Niekompletna aktualizacja.')
    return result

def ensure_stopped():
    with socket.socket() as s:
        s.settimeout(.3)
        if s.connect_ex(('127.0.0.1',8765))==0: raise ValueError('Zamknij lic-znik przed aktualizacją.')

def install(files,sha,root=ROOT,config=CONFIG):
    root=pathlib.Path(root); backup=pathlib.Path(config)/'updates'/str(time.time_ns()); changed=[]
    # Stage all bytes before touching existing files.
    with tempfile.TemporaryDirectory(prefix='.licznik-update-',dir=root) as td:
        stage=pathlib.Path(td)
        for name,data in files.items():
            dest=safe_path(name,root)
            if dest.is_file() and dest.read_bytes()==data: continue
            if dest.exists() and not dest.is_file(): raise ValueError('Konflikt pliku: '+name)
            prepared=safe_path(name,stage); prepared.parent.mkdir(parents=True,exist_ok=True); prepared.write_bytes(data)
            changed.append((name,dest,prepared,dest.exists()))
        for name,dest,_,existed in changed:
            if existed:
                b=safe_path(name,backup); b.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(dest,b)
        applied=[]; marker=root/'.licznik-commit'
        try:
            for name,dest,prepared,existed in changed:
                dest.parent.mkdir(parents=True,exist_ok=True); prepared.replace(dest); applied.append((name,dest,existed))
            marker_stage=stage/'commit.tmp'; marker_stage.write_text(sha+'\n',encoding='ascii'); marker_stage.replace(marker)
        except Exception:
            for name,dest,existed in reversed(applied):
                if existed: shutil.copy2(safe_path(name,backup),dest)
                else: dest.unlink(missing_ok=True)
            raise
    return len(changed),backup

def main():
    p=argparse.ArgumentParser(); p.add_argument('--check',action='store_true'); a=p.parse_args()
    try:
        sha,tree=remote()
        if MARKER.is_file() and MARKER.read_text(encoding='ascii').strip()==sha:
            print('lic-znik: aktualny ('+sha[:8]+').'); return 0
        print('Dostępny stan repozytorium:',sha[:8])
        if a.check: return 0
        ensure_stopped()
        if (ROOT/'.git').exists():
            def git(*args): return subprocess.check_output(['git','-C',str(ROOT),*args],text=True).strip()
            origin=git('remote','get-url','origin')
            if origin not in ('https://github.com/'+REPO, 'https://github.com/'+REPO+'.git','git@github.com:'+REPO+'.git'): raise ValueError('Nieoczekiwany origin Git.')
            if git('branch','--show-current')!='main' or git('status','--porcelain'): raise ValueError('Klon musi być na main, bez lokalnych zmian. Zapisz zmiany przed aktualizacją.')
            subprocess.run(['git','-C',str(ROOT),'pull','--ff-only','origin','main'],check=True)
            print('Klon Git zaktualizowany. Uruchom START.bat.'); return 0
        tree_doc=json.loads(get(API+'/git/trees/'+tree+'?recursive=1',4*1024*1024))
        files=verified_files(get('https://codeload.github.com/'+REPO+'/zip/'+sha),tree_doc)
        count,backup=install(files,sha)
        print(f'Zaktualizowano {count} plików. Wersja {files["VERSION"].decode().strip()}. Kopie zmienionych plików: {backup}')
        print('Ustawienia COM zachowane. Uruchom START.bat. Firmware nie jest aktualizowany automatycznie.')
        return 0
    except Exception as e: print('Aktualizacja nieudana:',e); return 1
if __name__=='__main__': sys.exit(main())
