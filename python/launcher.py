"""Supervise the local server. Restart the child without opening another tab."""
import argparse, json, os, pathlib, subprocess, sys, tempfile

ROOT=pathlib.Path(__file__).resolve().parent.parent
RESTART=75
UPDATE=76


def write_state(path,data):
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(data),encoding='utf-8'); tmp.replace(path)


def main():
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8765); p.add_argument('--no-browser',action='store_true'); a=p.parse_args()
    with tempfile.TemporaryDirectory(prefix='licznik-maintenance-') as tmp:
        state=pathlib.Path(tmp)/'state.json'
        env=dict(os.environ,LICZNIK_MAINTENANCE_FILE=str(state))
        no_browser=a.no_browser
        while True:
            args=[sys.executable,str(ROOT/'python'/'server.py'),'--port',str(a.port)]
            if no_browser: args.append('--no-browser')
            try: rc=subprocess.call(args,cwd=ROOT,env=env)
            except KeyboardInterrupt: return 0
            if rc not in (RESTART,UPDATE): return rc
            no_browser=True
            result={'operation':'update' if rc==UPDATE else 'restart','ok':True,'message':'Server restarted.'}
            if rc==UPDATE:
                try:
                    r=subprocess.run([sys.executable,str(ROOT/'python'/'updater.py'),'--port',str(a.port)],cwd=ROOT,capture_output=True,text=True,errors='replace',timeout=180)
                    result.update(ok=r.returncode==0,message=(r.stdout+'\n'+r.stderr).strip()[-6000:] or 'Update process finished.')
                    if r.returncode==0:
                        mod=subprocess.run([sys.executable,str(ROOT/'python'/'setup_tool.py'),'beamng','--auto'],cwd=ROOT,capture_output=True,text=True,errors='replace',timeout=30)
                        result['message']+='\n'+(mod.stdout+mod.stderr).strip()[-2000:]
                        if mod.returncode: result['message']+='\nBeamNG module installation failed; use the web installer.'
                except Exception as e: result.update(ok=False,message='Update failed: '+str(e))
            print(result['message'],flush=True)
            write_state(state,result)

if __name__=='__main__': sys.exit(main())
