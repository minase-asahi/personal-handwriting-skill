"""Synthetic explicit word-box and existing character capture checks."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'personal-handwriting' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import capture
import handwriting
import profiles
import typeset


class WordCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        image = Image.new('L', (500, 100), 255)
        for x in range(10, 490, 40):
            ImageDraw.Draw(image).line([(x, 74), (x+13, 22), (x+25, 74)], fill=0, width=5)
        self.photo = self.root / 'sample.png'
        image.save(self.photo)

    @staticmethod
    def plan(labels):
        return {'boxes':[{'char':c, 'box':[0, 0, 400, 100]} for c in labels]}

    def read(self, plan):
        spec = self.root/'plan.json'
        spec.write_text(json.dumps(plan), encoding='utf-8')
        return capture._read_plan(spec)

    def test_count_by_box_and_reject_bad_tokens(self):
        plan = self.plan(['AA']*64 + ["it's"]*64 + ['AB']*64 + ['OK']*64)
        self.assertEqual(self.read(plan), plan)
        for labels in (['aa']*257, ['x'*33], [''], ['two words'], ['汉字'], ['a1'], [' '],
                       ["'a"], ["a'"], ["a''b"], ['éa'], ['a\nb'], ['\u0301'], [42]):
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                self.read(self.plan(labels))
        for kind, value in [('rows',['ab']), ('sheet','ab')]:
            self.assertEqual(capture._labels({kind:value}), 'ab')
        self.assertEqual(self.read({'rows':['A'*65]}),{'rows':['A'*65]})
        with self.assertRaises(ValueError):
            self.read({'rows':['A'*257]})

    def test_repeated_variants_are_capped_after_review(self):
        from unittest.mock import patch
        self.read(self.plan(['aa']*65 + ['山']*66))
        out = self.root/'repeated'
        pairs = [('aa',Image.new('L',(60,24),k)) for k in range(100,165)]
        pairs += [('山',Image.new('L',(40,50),k)) for k in range(100,166)]
        with patch.object(capture,'_boxed',return_value=pairs):
            info = capture.capture(self.photo,self.root/'plan.json',out)
        self.assertEqual((info['captured'],info['kept_variants'],info['dropped_variants']),(131,128,3))
        self.assertTrue(info['warnings'])
        self.assertEqual(len(list((out/'samples').glob('*.png'))),66)
        ink = profiles.checked(typeset.load(out/'ink.json'))
        self.assertEqual([len(ink[k]) for k in ('aa','山')],[64,64])
        self.assertEqual(ink['aa'][0],capture._record(*pairs[0]))
        self.assertEqual(ink['aa'][-1],capture._record(*pairs[64]))
        with Image.open(info['review']) as sheet:
            self.assertEqual(sheet.height,capture.REVIEW_CELL[1]*33)

    def test_word_and_han_capture(self):
        plan = self.plan(["can't", '山'])
        plan['boxes'][1]['box'] = [400,0,500,100]
        self.read(plan)
        out = self.root/'capture'
        info = capture.capture(self.photo, self.root/'plan.json', out)
        self.assertEqual((info['captured'],info['distinct'],info['samples']), (2,2,1))
        self.assertEqual([p.name for p in (out/'samples').iterdir()], ['001-5C71.png'])
        library = profiles.checked(typeset.load(out/'ink.json'))
        self.assertEqual(typeset.tokens("can't山", library), ["can't", '山'])
        word = typeset.decode(library["can't"][0])
        self.assertGreater(word.width,68)
        self.assertGreater(word.mask.width,180)
        self.assertGreater(word.advance,word.width)
        with Image.open(info['review']) as sheet:
            self.assertGreaterEqual(sheet.width, 500)

    def test_full_capture_repeated_boxes_still_select_one_han(self):
        import selection
        page = Image.new('L',(10*64,7*64),255)
        boxes = []
        for i in range(65):
            x,y = 64*(i%10), 64*(i//10)
            ImageDraw.Draw(page).line([(x+10,y+15),(x+30,y+50),(x+52,y+15)],fill=0,width=5)
            boxes.append({'char':'水','box':[x,y,x+64,y+64]})
        page.save(self.photo)
        self.read({'boxes':boxes})
        out = self.root/'repeated-crops'
        info = capture.capture(self.photo,self.root/'plan.json',out)
        picked = selection.select([out])
        self.assertEqual(info['captured'],65)
        self.assertEqual(info['dropped_variants'],1)
        self.assertEqual(len(profiles.checked(typeset.load(out/'ink.json'))['水']),64)
        self.assertEqual(set(picked.refs),{'水'})
        self.assertFalse(picked.validation or picked.test)

    def test_width_and_descenders(self):
        mask = Image.new('L',(1800,35),255)
        word = typeset.decode(capture._record('play',mask))
        self.assertLessEqual(word.width,800)
        self.assertLessEqual(word.mask.width,500)
        self.assertGreater(word.height,word.rise)
        self.assertLessEqual(typeset.decode(capture._record('p',mask)).width,68)

    def test_extreme_ratio_review_is_bounded(self):
        capture._review([('box',Image.new('L',(2000,1),255))], self.root)
        with Image.open(self.root/'review.png') as sheet:
            self.assertEqual(sheet.height,capture.REVIEW_CELL[1])

    def test_workspace_approval_and_no_word_reference(self):
        def command(*flags):
            args=handwriting.parser().parse_args(['workspace','--root',str(self.root),*flags])
            return handwriting.execute(args)
        spec=Path(command()['pages'][0]['spec'])
        key='W'*32
        spec.write_text(json.dumps(self.plan([key])), encoding='utf-8')
        result=command('--capture','1')
        self.assertNotIn('error',result)
        review=Path(result['pages'][0]['review'])
        self.assertFalse(list((review.parent/'samples').iterdir()))
        self.assertTrue(command('--approve','1')['ready'])
        with Image.open(review) as sheet:
            self.assertGreater(sheet.width, capture.sheets.load_ui_font(16).getlength(key))


if __name__=='__main__':
    unittest.main()
