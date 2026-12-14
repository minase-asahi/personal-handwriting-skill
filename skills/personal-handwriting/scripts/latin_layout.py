"""Compose new English words from model glyphs, using only Pillow at runtime."""
import math
import random
import re

from PIL import Image, ImageChops

import typeset

_SCALE = 3
_EDGE = tuple(255 if p >= 54 else 0 for p in range(256))


def eligible(word):
    return (isinstance(word,str) and 2 <= len(word) <= 18
            and bool(re.fullmatch("[A-Za-z]+(?:'[A-Za-z]+)*",word)))


def _dimensions(ch, mark, rng):
    if ch == "'":
        return 8., 15., 51.
    if ch.isupper():
        up, down = 53, (7 if ch in "JQ" else 2)
    elif ch in "bdfhklt":
        up, down = (46 if ch == "t" else 52), (25 if ch == "f" else 2)
    elif ch in "ij":
        up, down = 45, (24 if ch == "j" else 2)
    elif ch in "gpqy":
        up, down = 30, (18 if ch == "q" else 25)
    else:
        up, down = 30, 2
    height = (up+down)*rng.uniform(.954,1.048)
    # Capped optical scaling keeps short bowls open, without broadening stems.
    width = mark.width * max(.73,min(1.03,height/mark.height))
    width = min(width,{'i':13, 'j':25, 'g':31, 'E':39, 'r':23}.get(ch,46))
    return width*rng.uniform(.93,1.),height,up*height/(up+down)


def _tile(ch, mark, rng, lean, baseline):
    w,h,rise = _dimensions(ch,mark,rng)
    width, height = max(3,round(w*_SCALE)),round(h*_SCALE)
    mask = typeset.resize_ink(mark.mask,(width,height))
    slant = lean + rng.uniform(-.04,.04)
    pad = math.ceil(abs(slant)*height)+3
    inv = (1,slant,-pad-.5*height*slant,0,1,-2)
    out = mask.transform((width+2*pad,height+4), Image.Transform.AFFINE, inv,
                         resample=Image.Resampling.BICUBIC)
    box = out.point(_EDGE).getbbox()
    if box is None:
        raise ValueError('Blank English model glyph')
    x,y,right,bottom = box
    cropped = out.crop((x-2,y-2,right+2,bottom+2))
    top = round((baseline-rise)*_SCALE)+y-4
    return cropped,top


def _silhouette(mask,top):
    data = mask.point(_EDGE).tobytes()
    for y in range(mask.height):
        row = data[y*mask.width:(y+1)*mask.width]
        left = row.find(b'\xff')
        if left >= 0:
            yield top+y,left,row.rfind(b'\xff')


def _positions(tiles,rng):
    frontier = {}
    right = 0
    for mask,top in tiles:
        edges = list(_silhouette(mask,top))
        gap = round(_SCALE*rng.uniform(1.65,2.55))
        # Honour pen thickness even where neighbouring diagonals approach.
        collision = max(frontier.get(y,0)-left+gap for y,left,_ in edges)
        x = max(right-round(.4*mask.width),collision) if right else 0
        right = max(right,x+mask.width)
        for y,_,r in edges:
            for k in range(y-4,y+5):
                frontier[k] = max(frontier.get(k,0),x+r)
        yield mask,x,top


def _word_tiles(word,marks,rng):
    lean = rng.uniform(.072,.162)
    slope = rng.uniform(-.62,.38)
    phase = rng.uniform(0,math.tau)
    last = {}
    for i,ch in enumerate(word):
        options = marks.get(ch)
        if not options:
            raise ValueError('Missing model glyph for '+ch)
        choices = [j for j in range(len(options)) if j!=last.get(ch)] or [0]
        j = rng.choice(choices)
        last[ch] = j
        dx = i-(len(word)-1)/2
        level = slope*dx+1.25*math.sin(.9*dx+phase)+rng.uniform(-.67,.67)
        yield _tile(ch,options[j],rng,lean,level)


def compose(word,marks,variant=0):
    """Return a whole-word Mark, respecting the layout baseline and page width."""
    if not eligible(word) or type(variant)!=int or variant<0:
        raise ValueError('Invalid word or variant')
    rng = random.Random(f"latin-v1/{word}/{variant}")
    tiles = list(_positions(_word_tiles(word,marks,rng),rng))
    top = min(0,*(y for _,_,y in tiles))-4
    bottom = max(0,*(y+mask.height for mask,_,y in tiles))+4
    width = max(x+mask.width for mask,x,_ in tiles)+8
    canvas = Image.new('L',(width,bottom-top))
    for mask,x,y in tiles:
        box = x+4,y-top,x+4+mask.width,y-top+mask.height
        canvas.paste(ImageChops.lighter(canvas.crop(box),mask),box)
    w = min(800,round(canvas.width/_SCALE))
    h = min(98,round(canvas.height/_SCALE))
    rise = min(87,round(-top*h/canvas.height))
    ink = canvas.resize((w*2,h*2),Image.Resampling.LANCZOS)
    return typeset.Mark(ink,w,h,rise,w+3)



def spacing(items):
    def word(token):
        return token.isascii() and token[0].isalnum() and token[-1].isalnum()
    for i,(key,mark,advance) in enumerate(items):
        if (key==' ' and i>0 and i+1<len(items)
                and word(items[i-1][0]) and word(items[i+1][0])):
            yield key,mark,21
        else:
            yield key,mark,advance
