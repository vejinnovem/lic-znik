import hashlib,io,os,pathlib,tempfile,unittest,zipfile
from profiles import map_rpm
from setup_tool import beamng_folder,install_beamng,confirm
from unittest.mock import patch
from updater import verified_files,install
class Tests(unittest.TestCase):
    def test_scale(self):
        self.assertEqual(map_rpm(4500,6000,'direct'),4500)
        self.assertEqual(map_rpm(7000,6000,'direct'),6000)
        self.assertEqual(map_rpm(4000,6000,'scaled',8000),3000)
        self.assertEqual(map_rpm(8000,6000,'scaled',8000),6000)
        self.assertEqual(map_rpm(0,6000,'scaled',8000),0)
    def test_mod(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d); target=base/'custom'; (target/'mods').mkdir(parents=True)
            (base/'BeamNG.drive.ini').write_text('userFolder = custom\n')
            self.assertEqual(beamng_folder(base),target)
            dst,changed=install_beamng(target);self.assertTrue(changed);self.assertTrue(dst.is_file());self.assertFalse(install_beamng(target)[1])
    def test_confirm(self):
        for answer in ('y','Y',' yes ','YES'):
            with patch('builtins.input',return_value=answer): self.assertTrue(confirm('Flash?'))
        for answer in ('n','N','no',''):
            with patch('builtins.input',return_value=answer): self.assertFalse(confirm('Flash?'))
        with patch('builtins.input',side_effect=['maybe','Y']): self.assertTrue(confirm('Flash?'))
    def test_update(self):
        files={'VERSION':b'0.13.0\n','python/server.py':b'# test','START.bat':b'rem','python/updater.py':b'# test','web/index.html':b'<html>'}
        tree={'tree':[{'path':p,'type':'blob','mode':'100644','sha':hashlib.sha1(b'blob '+str(len(v)).encode()+b'\0'+v).hexdigest()} for p,v in files.items()]}
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            for p,v in files.items(): z.writestr('repo/'+p,v)
        self.assertEqual(verified_files(buf.getvalue(),tree),files)
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)/'app';root.mkdir();(root/'python').mkdir();(root/'python/server.py').write_bytes(b'old');(root/'local.txt').write_text('keep')
            count,backup=install(files,'a'*40,root,pathlib.Path(d)/'cfg');self.assertEqual(count,5);self.assertEqual((backup/'python/server.py').read_bytes(),b'old');self.assertEqual((root/'local.txt').read_text(),'keep')
if __name__=='__main__': unittest.main()
