import tempfile, unittest, time
from camera_lab import CameraLab

class CameraLabTests(unittest.TestCase):
    def test_rtsp_url(self):
        path='://camera:554/user=test&password=&channel=1&stream=0.sdp?real_stream'
        self.assertEqual(CameraLab.normalize_url('rtspt'+path),'rtsp'+path)
        self.assertEqual(CameraLab.normalize_url('rtsp'+path),'rtsp'+path)
        self.assertEqual(CameraLab.normalize_url('rtsps'+path),'rtsps'+path)
        with self.assertRaises(ValueError): CameraLab.normalize_url('http'+path)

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
