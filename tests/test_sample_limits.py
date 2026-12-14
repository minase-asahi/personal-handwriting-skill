"""Selection tests use synthetic images and never acquire model weights."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1]/'skills'/'personal-handwriting'/'scripts'
sys.path.insert(0, str(SCRIPTS))
import bootstrap
import generate_sdt as gen
import onboard
import runtime


class Limits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.ink = Image.new('L',(64,64),255)
        ImageDraw.Draw(self.ink).line([(8,10),(35,42),(57,22)],fill=0,width=3)

    def test_supervision_and_distinct_valid_han(self):
        Image.new('L',(64,64),255).save(self.path/'001-5C71.png')
        (self.path/'002-5C71.png').write_bytes(b'broken')
        for stem in ('003-5C71','U5C71_02','5C71','山','A','1234','004-0041','㐀'):
            self.ink.save(self.path/(stem+'.png'))
        self.assertEqual(gen.references(self.path).shape,(1,64,64))
        self.assertEqual(gen.read_gray(self.path/'山.png').shape,(64,64))
        self.assertLess(gen.read_gray(self.path/'山.png').min(),.1)
        self.assertEqual(gen.read_gray(self.path/'山.png').dtype.name,'float32')

    def test_hard_cap_and_warning(self):
        chars = [chr(cp) for cp in range(0x4e00,0xa000) if chr(cp).encode('gb2312',errors='ignore')]
        for c in chars[:305]:
            self.ink.save(self.path/(c+'.png'))
        self.assertEqual(gen.references(self.path).shape,(300,64,64))
        self.assertTrue(runtime.reference_warnings(1))
        self.assertFalse(runtime.reference_warnings(300))
        diagnostic = runtime.diagnose(None,self.path,{})
        self.assertEqual(diagnostic['samples'],305)
        self.assertIsNone(diagnostic['references'])

    def test_doctor_does_not_reject_one_usable_image(self):
        self.ink.save(self.path/'5C71.png')
        packages = dict.fromkeys(('PIL','numpy','torch','torchvision','einops'),True)
        report = runtime.diagnose(None,self.path,packages)
        self.assertFalse(report['issues'])
        self.assertTrue(report['warnings'])
        self.assertEqual(report['references'],1)

    def test_no_han(self):
        self.assertEqual(onboard.sample_counts({'3','３','٣'},0)['digits'],1)
        self.ink.save(self.path/'A.png')
        with self.assertRaisesRegex(ValueError,'汉字'):
            gen.references(self.path)
        self.assertEqual(onboard.sample_counts({'山','2','a','ABC','+','，'},0),
                         dict(han=1,digits=1,letters=1,words=1,symbols=2,
                              selected_han=0,reference_limit=300))

    def test_bootstrap_probe(self):
        args = ['expand','--out',str(self.path/'out'),'--runtime',str(self.path),
                '--samples',str(self.path)]
        with patch.object(bootstrap,'environment',return_value=Path(sys.executable)) as env, \
             patch.object(bootstrap.subprocess,'call',return_value=0):
            self.ink.save(self.path/'A.png')
            bootstrap.main(args)
            self.assertFalse(any(c.args[0] for c in env.call_args_list))
            self.ink.save(self.path/'山.png')
            bootstrap.main(args)
            self.assertTrue(env.call_args.args[0])
