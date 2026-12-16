import tempfile, unittest, time, json, pathlib
from camera_lab import CameraLab

class CameraLabTests(unittest.TestCase):
    def test_rtsp_url(self):
        path='://camera:554/user=test&password=&channel=1&stream=0.sdp?real_stream'
        self.assertEqual(CameraLab.normalize_url('rtspt'+path),'rtsp'+path)
        self.assertEqual(CameraLab.normalize_url('rtsp'+path),'rtsp'+path)
        self.assertEqual(CameraLab.normalize_url('rtsps'+path),'rtsps'+path)
        with self.assertRaises(ValueError): CameraLab.normalize_url('http'+path)

    def test_saved_history(self):
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            for key in ('20261216-110454-96daf4c1','20261216-110500-12345678'):
                folder=pathlib.Path(d)/key
                folder.mkdir()
                (folder/'result.json').write_text(json.dumps({'id':key,'state':'Done','command':'CALIBRATE'}),encoding='utf-8')
            (pathlib.Path(d)/'not-a-test').mkdir()
            self.assertEqual(len(lab.history()),2)
            self.assertEqual(lab.history(1)[0]['id'],'20261216-110500-12345678')

    def test_quiet_verification(self):
        a='READY=1 BASE_TX=0 TX_OK=10 TX_FAIL=2'
        self.assertTrue(CameraLab.quiet_verified(a,a))
        for z in ('BASE_TX=1 TX_OK=10 TX_FAIL=2','BASE_TX=0 TX_OK=11 TX_FAIL=2','BASE_TX=0 TX_OK=10 TX_FAIL=3','BASE_TX=0'):
            self.assertFalse(CameraLab.quiet_verified(a,z))

    def test_sweep_plan(self):
        plan=CameraLab.sweep_plan({'first':'0A9','last':'0AB','patterns':['00','FF','00']})
        self.assertEqual(plan,['TX 0A9 00','TX 0A9 FF','TX 0AB 00','TX 0AB FF'])
        for bad in ({'first':'700','last':'7FF','patterns':['00']},{'first':'100','last':'0FF','patterns':['00']},{'first':'000','last':'001','patterns':['GG']}):
            with self.assertRaises(ValueError): CameraLab.sweep_plan(bad)

    def test_optical_timeout_with_fresh_frame(self):
        try: import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            lab.state='Live'
            lab.frame=np.zeros((10,10,3),dtype=np.uint8)
            lab.seq=1
            lab.when=time.monotonic()
            with self.assertRaisesRegex(ValueError,'timeout'):
                lab.next_frame(0,time.monotonic()-1,lab.generation)

    def test_command_validation(self):
        for cmd in ('CALIBRATE','RPM 2000','HIGHBEAM 1','TX 335 00 48 58'):
            self.assertEqual(CameraLab.command(cmd.lower()),cmd)
        for cmd in ('RPM 6001','TX 7DF 01','TX 0AA 00','TX 335 GG','ADD 335 100 01','STOP'):
            with self.assertRaises(ValueError): CameraLab.command(cmd)

    def test_regions(self):
        good={'led':[.1,.1,.05,.05],'rpm':[.2,.2,.3,.3]}
        self.assertEqual(CameraLab.rois(good),good)
        for bad in ({},{'led':[.9,.9,.2,.2]},{'led':[0,0,0,.1]},{'led':[True,0,.1,.1]}):
            with self.assertRaises(ValueError): CameraLab.rois(bad)

    def test_camera_disconnected(self):
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            with self.assertRaises(ValueError): lab.latest()
            lab.disconnect()
            self.assertEqual(lab.snapshot()['camera'],'Disconnected')
            with self.assertRaises(ValueError): lab.connect('http://example.test/')

    def test_synthetic_led(self):
        try: import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        frame=np.zeros((100,100,3),dtype=np.uint8)
        roi=[.1,.1,.1,.1]
        self.assertEqual(CameraLab.brightness(frame,roi),0)
        frame[10:20,10:20,2]=200
        self.assertEqual(CameraLab.brightness(frame,roi),200)

    def test_stale_frame(self):
        try: import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            lab.frame=np.zeros((10,10,3),dtype=np.uint8)
            lab.when=time.monotonic()-5
            with self.assertRaises(ValueError): lab.latest()

if __name__=='__main__': unittest.main()
