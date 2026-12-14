"""Validated variable-radius pen paths for a subset of a profile's SDT entries."""
from dataclasses import dataclass
import math
from PIL import Image, ImageDraw


def _check_point(point):
    if not isinstance(point, list) or len(point) != 3 or any(type(n) != int for n in point):
        raise ValueError('笔画点应为三个整数。')
    x, y, radius = point
    if not (8 <= radius <= 42 and radius <= x <= 1023-radius and radius <= y <= 1023-radius):
        raise ValueError('笔画位置或半径越界。')


def validate(lines, generated):
    if not isinstance(lines, dict) or len(lines) > 6763 or lines.keys() - generated.keys():
        raise ValueError('变笔宽字形需要对应的 SDT 字形。')
    for group in lines.values():
        if (not isinstance(group, list) or not 1 <= len(group) <= 240
                or not all(isinstance(s, list) and s for s in group)
                or sum(map(len, group)) > 240):
            raise ValueError('笔画组无效。')
        for stroke in group:
            for point in stroke:
                _check_point(point)
    return lines


def connect(pen,u,v):
    x,y,r=u
    z,w,s=v
    length=math.hypot(z-x,w-y)
    if length<1:
        return
    a,b=(y-w)/length,(z-x)/length
    pen.polygon([(x+r*a,y+r*b),(z+s*a,w+s*b),(z-s*a,w-s*b),(x-r*a,y-r*b)],fill=255)

def curve(stroke):
    """Round polyline joints locally, retaining the pen ends and avoiding overshoot."""
    if len(stroke)<3:
        return stroke
    points=[stroke[0]]
    for a,b,c in zip(stroke,stroke[1:],stroke[2:]):
        da=max(1.,math.dist(a[:2],b[:2]))
        dc=max(1.,math.dist(c[:2],b[:2]))
        cos=((b[0]-a[0])*(c[0]-b[0])+(b[1]-a[1])*(c[1]-b[1]))/(da*dc)
        span=14.+36.*max(0.,cos)
        def near(k,length):
            return [y+(x-y)*min(.43,span/length) for x,y in zip(k,b)]
        left,right=near(a,da),near(c,dc)
        for t in (0.,.25,.5,.75,1.):
            points.append([round((1-t)**2*x+2*t*(1-t)*y+t*t*z) for x,y,z in zip(left,b,right)])
    return points+[stroke[-1]]

def raster(paths):
    surface=Image.new('L',(1024,1024),0)
    pen=ImageDraw.Draw(surface)
    for raw in paths:
        stroke=curve(raw)
        for x,y,r in stroke:
            pen.ellipse((x-r,y-r,x+r,y+r),fill=255)
        for u,v in zip(stroke,stroke[1:]):
            connect(pen,u,v)
    return surface.resize((256,256),Image.Resampling.LANCZOS)


@dataclass(frozen=True)
class PressureMark:
    paths: list
    width: int = 87
    height: int = 91
    rise: int = 79
    advance: int = 89

    @property
    def mask(self):
        return raster(self.paths)
