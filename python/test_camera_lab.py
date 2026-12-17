import tempfile, unittest, time, json, pathlib
from camera_lab import CameraLab, PeakCapture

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

    def test_session_journal(self):
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            session='a'*32
            folder=lab.run_folder(session)
            good=dict(id='20261216-110500-12345678',state='Done',session=session,images_saved=True)
            bad=dict(id='20261216-110501-12345678',state='Error',session=session,images_saved=False)
            lab.append_result(good)
            lab.append_result(bad)
            (folder/(good['id']+'-heat.png')).write_bytes(b'test')
            self.assertEqual(len(list(pathlib.Path(d).iterdir())),1)
            self.assertEqual(len((folder/'results.jsonl').read_text().splitlines()),2)
            self.assertEqual(lab.history(),[good])
            self.assertEqual(lab.image(good['id'],'heat'),b'test')

    def test_compact_evidence(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        rng=np.random.default_rng(42)
        image=rng.integers(0,256,(60,80,3),dtype=np.uint8)
        gray=image[:,:,0].copy()
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            folder=lab.run_folder('a'*32)
            key='20261216-110500-12345678'
            for name,img in [('before',image),('after',image),('heat',image),('diff',gray)]:
                ext,data=lab.encode_evidence(name,img)
                (folder/(key+'-'+name+ext)).write_bytes(data)
                self.assertEqual(lab.image(key,name),data)
                flags=cv2.IMREAD_GRAYSCALE if img.ndim==2 else cv2.IMREAD_COLOR
                decoded=cv2.imdecode(np.frombuffer(data,dtype=np.uint8),flags)
                self.assertEqual(decoded.shape,img.shape)
                if name in ('heat','diff'):
                    self.assertIn(ext,('.webp','.png'))
                    self.assertTrue(np.array_equal(decoded,img))
                else: self.assertEqual(ext,'.jpg')
            old=lab.root/'20261216-110454-96daf4c1'
            old.mkdir()
            (old/'before.png').write_bytes(b'legacy')
            self.assertEqual(lab.image(old.name,'before'),b'legacy')

    def test_falling_edge_with_exposure_drift(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        base=np.full((100,100,3),60,dtype=np.uint8)
        cap=PeakCapture(base,{'led':[0,0,.1,.1],'rpm':[.1,.1,.8,.8]},60,20,10)
        lit=base.copy();lit[:10,:10]=160
        cap.observe(lit,11)
        cap.mark_off()
        drift=base.copy();drift[:10,:10]=80
        cap.observe(drift,12)
        self.assertIsNone(cap.state()[1])
        cap.observe(drift,12.1)
        self.assertIsNotNone(cap.state()[1])
        self.assertEqual(cap.diagnostics()['fall_min'],80)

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

    def test_payload_templates(self):
        patterns=['EMPTY','00*','FF*','55*','AA*','01+','80+']
        payloads=CameraLab.expand_patterns(patterns)
        self.assertEqual(len(payloads),49)
        self.assertEqual({len(p.split()) for p in payloads},set(range(9)))
        self.assertIn('01 00 00 00 00',payloads)
        self.assertIn('80 00',payloads)
        self.assertEqual(CameraLab.expand_patterns(['EMPTY','EMPTY','00*','00']),['']+[' '.join(['00']*n) for n in range(1,9)])
        for bad in (['GG*'],['00 00*'],[''],['00 00 00 00 00 00 00 00 00']):
            with self.assertRaises(ValueError): CameraLab.expand_patterns(bad)
        plan=CameraLab.sweep_plan(dict(first='130',last='130',mode='cold',patterns=patterns))
        self.assertEqual(len(plan),49)
        self.assertEqual(plan[0],'TX 130')
        self.assertIn('TX 130 01 00 00 00 00',plan)
        with self.assertRaises(ValueError): CameraLab.sweep_plan(dict(first='130',last='130',mode='profile',patterns=patterns))
        self.assertEqual(CameraLab.command('TX 130 45 40 21 8F E2',cold=True),'TX 130 45 40 21 8F E2')
        self.assertEqual(CameraLab.command('TX 001'),'TX 001')

    def test_targeted_payloads_and_ranges(self):
        self.assertEqual(len(CameraLab.expand_patterns(['WALK'])),576)
        self.assertEqual(len(CameraLab.expand_patterns(['WALK 3'])),48)
        self.assertIn('00 04 00',CameraLab.expand_patterns(['WALK 3']))
        self.assertIn('FF FB FF',CameraLab.expand_patterns(['WALK 3']))
        scan=CameraLab.expand_patterns(['BYTE 5 1'])
        self.assertEqual(len(scan),256)
        self.assertIn('45 00 00 00 00',scan)
        with self.assertRaises(ValueError): CameraLab.expand_patterns(['BYTE 3 4'])
        data=dict(mode='cold',ranges='12E-131,130,21A-21B',patterns=['00','FF','55'])
        plan=CameraLab.sweep_plan(data)
        self.assertEqual(len(plan),18)
        blocks=CameraLab.rapid_groups(plan,2,align_ids=True)
        self.assertEqual(len(blocks),12)
        self.assertTrue(all(len({c.split()[1] for c in block})==1 for block in blocks))
        self.assertEqual(CameraLab.sweep_ids(data),[0x12E,0x12F,0x130,0x131,0x21A,0x21B])
        with self.assertRaises(ValueError): CameraLab.sweep_ids(dict(ranges='6FF-700'))
        with self.assertRaises(ValueError): CameraLab.sweep_ids(dict(ranges='131-12E'))

    def test_profile_modes(self):
        plan={'first':'21A','last':'21B','patterns':['00']}
        self.assertEqual(CameraLab.sweep_plan(dict(plan,mode='profile')),['TX 21B 00'])
        self.assertEqual(CameraLab.sweep_plan(dict(plan,mode='cold')),['TX 21A 00','TX 21B 00'])
        self.assertEqual(CameraLab.sweep_plan({'mode':'control-profile','controls':3}),['CALIBRATE']*3)
        self.assertEqual(CameraLab.sweep_plan({'mode':'control-cold','controls':2}),['CALIBRATE']*2)
        with self.assertRaises(ValueError): CameraLab.sweep_plan({'mode':'control-cold','controls':0})

    def test_rapid_groups(self):
        commands=['TX 000 00','TX 000 FF','TX 001 00','TX 001 FF','TX 002 00']
        self.assertEqual(CameraLab.rapid_groups(commands,2),[commands[:2],commands[2:4],commands[4:]])
        self.assertEqual(CameraLab.rapid_groups(commands,32),[commands])
        with self.assertRaises(ValueError): CameraLab.rapid_groups(commands,33)
        with self.assertRaises(ValueError): CameraLab.rapid_groups(commands,1)

    def test_cold_tx_tolerance(self):
        good=dict(READY='1',FW='0.4.4',CANCTRL='0F',CANSTAT='00',TEC='0',REC='0',EFLG='00',TX_FAIL='0')
        fail=dict(good,TEC='8',TX_FAIL='1')
        self.assertTrue(CameraLab.can_health(fail))
        self.assertEqual(CameraLab.can_health(fail,True),'')
        self.assertEqual(CameraLab.can_trial_warning(good,fail,1,True),'')
        self.assertTrue(CameraLab.can_trial_warning(good,fail,0,True))
        self.assertTrue(CameraLab.can_health(dict(fail,TEC='96'),True))
        self.assertTrue(CameraLab.can_health(dict(fail,EFLG='20'),True))
        self.assertTrue(CameraLab.can_health(dict(fail,REC='1'),True))

    def test_analysis_queue_is_bounded(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            lab=CameraLab(d)
            cap=SimpleNamespace(input_frames=0,dropped_frames=0)
            lab.analysis_queue_limit=2
            with lab.condition:
                for i in range(5): lab.offer_analysis(cap,i,i)
            self.assertEqual(cap.input_frames,5)
            self.assertEqual(cap.dropped_frames,3)
            self.assertEqual(lab.analysis_dropped,3)
            self.assertEqual([x[1] for x in lab.analysis_queue],[3,4])

    def test_optimized_difference(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        rng=np.random.default_rng(42)
        a=rng.integers(0,256,(50,60,3),dtype=np.uint8)
        b=rng.integers(0,256,(50,60,3),dtype=np.uint8)
        expected=cv2.absdiff(a,b).max(axis=2)
        actual=CameraLab.max_diff(a,b)
        self.assertTrue(np.array_equal(actual,expected))
        self.assertEqual(CameraLab.changed_pct(actual),round(float((expected>=25).mean()*100),2))

    def test_partial_capture(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        base=np.zeros((100,100,3),dtype=np.uint8)
        cap=PeakCapture(base,{'led':[0,0,.1,.1],'rpm':[.1,.1,.8,.8]},0,20,10)
        lit=base.copy();lit[:10,:10]=255;lit[30:45,30:45]=255
        cap.observe(lit,11);cap.seal()
        cap.observe(base,12)
        with self.assertRaises(ValueError): cap.result()
        self.assertGreater(cap.result(allow_partial=True)[7]['rpm'],1)

    def test_pulse_capture(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        base=np.zeros((100,100,3),dtype=np.uint8)
        cap=PeakCapture(base,{'led':[0,0,.1,.1],'rpm':[.1,.1,.8,.8]},0,20,10,True)
        cap.event_threshold=1
        lit=base.copy();lit[:10,:10]=255
        cap.observe(lit,11)
        cap.observe(base,11.3)
        changed=lit.copy();changed[30:45,30:45]=255
        cap.observe(changed,11.5)
        cap.mark_off(1)
        cap.observe(base,11.7)
        self.assertIsNone(cap.state()[1])
        cap.observe(base,12.4);cap.observe(base,12.5)
        self.assertIsNotNone(cap.state()[1])
        data=cap.pulse_diagnostics()
        self.assertEqual(sum(e['on'] for e in data['led_edges']),2)
        self.assertTrue(data['change_events'])
        self.assertTrue(cap.event_images)
        self.assertGreater(cap.result()[7]['rpm'],1)

    def test_control_advisory(self):
        sweep=dict(mode='profile',minimum_pct=3.5,control_hits=1,control_max_pct=27.18,control_region_max={'temperature':27.18,'rpm':0.38},strict_controls=False)
        warning,stop=CameraLab.control_assessment(sweep)
        self.assertIn('temperature 27.18%',warning)
        self.assertNotIn('rpm',warning)
        self.assertFalse(stop)
        self.assertTrue(CameraLab.control_assessment(dict(sweep,strict_controls=True))[1])
        self.assertFalse(CameraLab.control_assessment(dict(sweep,mode='control-profile',strict_controls=True))[1])
        self.assertEqual(CameraLab.control_assessment(dict(sweep,control_hits=0)),('',False))

    def test_can_health(self):
        good=dict(READY='1',FW='0.4.4',CANCTRL='08',CANSTAT='00',TEC='0',REC='0',EFLG='00',TX_FAIL='0')
        self.assertEqual(CameraLab.can_health(good),'')
        self.assertEqual(CameraLab.can_trial_warning(good,good),'')
        for bad in (dict(good,CANCTRL='18'),dict(good,TEC='23'),dict(good,EFLG='20'),dict(good,CANSTAT='40'),dict(good,FW='0.4.2')):
            self.assertTrue(CameraLab.can_health(bad))
        self.assertTrue(CameraLab.can_trial_warning(good,dict(good,TX_FAIL='1')))
        for flag in ('40','80','C0'):
            overflow=dict(good,EFLG=flag)
            self.assertEqual(CameraLab.can_health(overflow),'')
            self.assertEqual(CameraLab.can_trial_warning(good,overflow),'')
            self.assertTrue(CameraLab.rx_overflow(overflow))
        self.assertFalse(CameraLab.rx_overflow(good))
        self.assertTrue(CameraLab.can_health(dict(good,EFLG='60')))
        self.assertTrue(CameraLab.can_health(dict(good,EFLG='40',TEC='1')))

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

    def test_transient_exposure(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        base=np.zeros((100,100,3),dtype=np.uint8)
        regions={'led':[0,0,.1,.1],'rpm':[.1,.1,.8,.8]}
        cap=PeakCapture(base,regions,0,20,10)
        before=base.copy()
        before[30:40,30:40]=255
        cap.observe(before,10.5)  # Before marker: excluded.
        lit=base.copy();lit[:10,:10]=255
        cap.observe(lit,11)
        transient=lit.copy();transient[40:50,40:50]=255
        cap.observe(transient,11.1)
        cap.observe(lit,11.2)  # Returns to baseline.
        cap.mark_off();cap.observe(base,11.3);cap.observe(base,11.4)
        peak,scores,region_peaks,frames,lag,bright,offset,exposure,heat=cap.result()
        self.assertEqual(frames,3)
        self.assertEqual(lag,1000)
        self.assertEqual(offset,100)
        self.assertGreater(exposure['rpm'],1)
        self.assertTrue((peak[40:50,40:50]==255).all())
        self.assertTrue(heat[40:50,40:50].any())
        self.assertFalse(heat[:10,:10].any())
        self.assertFalse(heat[30:40,30:40].any())

    def test_exposure_union(self):
        try:
            import cv2
            import numpy as np
        except ImportError: self.skipTest('Optional camera dependency not installed')
        base=np.zeros((100,100,3),dtype=np.uint8)
        cap=PeakCapture(base,{'led':[0,0,.1,.1],'rpm':[.1,.1,.8,.8]},0,20,10)
        for i in range(3):
            frame=base.copy();frame[:10,:10]=255
            frame[20:25,20+i*10:25+i*10]=255
            cap.observe(frame,11+i*.1)
        cap.mark_off();cap.observe(base,12);cap.observe(base,12.1)
        _,scores,_,_,_,_,_,exposure,_=cap.result()
        self.assertGreater(exposure['rpm'],scores['rpm']['changed_pct'])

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
