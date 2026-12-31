"""Parametric board-edge geometry. All input lengths are millimetres."""
from src.project.geometry import finite
from src.project.outline import profile, MM

# Normal clearance drill. Head/tool envelope is a project allowance, not a fastener spec.
DRILLS = {'M1.6':1.8,'M2':2.2}
DEFAULT_MECHANICAL = {'cornerRadiusMm':2.0,'screw':'M2'}


def mechanical(spec,size):
    if not isinstance(spec,dict) or spec.keys()-{'cornerRadiusMm','screw','insetMm','headDiameterMm','holeDiameterMm','padDiameterMm'}:
        raise ValueError('mechanical 仅支持 cornerRadiusMm、screw、insetMm、headDiameterMm、holeDiameterMm、padDiameterMm')
    w,h = size
    r = finite(spec.get('cornerRadiusMm',0),'cornerRadiusMm')
    if not 0<=r<min(size)/2:
        raise ValueError('板框圆角超出尺寸')
    screw = spec.get('screw')
    holes = []
    if screw is not None:
        if not isinstance(screw,str) or screw not in DRILLS:
            raise ValueError('screw 请选择 M1.6 或 M2')
        hole = finite(spec.get('holeDiameterMm',DRILLS[screw]),'holeDiameterMm')
        head = finite(spec.get('headDiameterMm',3.4 if screw=='M1.6' else 4.2),'headDiameterMm')
        inset = finite(spec.get('insetMm',round(head/2+.2,5)),'insetMm')
        pad = finite(spec.get('padDiameterMm',round(hole+.7,5)),'padDiameterMm')
        if not (float(screw[1:])<hole<pad<=head and head/2<inset and 2*inset+head<min(size)):
            raise ValueError('安装孔尺寸、螺钉头部空间或边距不合适')
        if r>inset and (r-inset)*2**.5+head/2>=r:
            raise ValueError('圆角与螺钉头部空间冲突')
        for x,y in [(inset,inset),(w-inset,inset),(w-inset,h-inset),(inset,h-inset)]:
            holes.append(dict(centerMm=[x,y],diameterMm=hole,padDiameterMm=pad,headDiameterMm=head,screw=screw))
    elif not r or spec.keys()-{'cornerRadiusMm'}:
        raise ValueError('请提供正圆角半径或指定 screw')
    paths = [[r,0,'L',w-r,0,'ARC',-90,w,-r,'L',w,r-h,'ARC',-90,w-r,-h,
              'L',r,-h,'ARC',-90,0,r-h,'L',0,-r,'ARC',-90,r,0] if r else ['R',0,0,w,h,0,0]]
    keepouts = []
    for item in holes:
        x,y = item['centerMm']
        a = item['headDiameterMm']/2
        keepouts.append((x-a,y-a,x+a,y+a))
    paths = [[round(v/MM,5) if isinstance(v,(int,float)) and not (i and p[i-1]=='ARC')
              and not (p[0]=='R' and i>4) else v for i,v in enumerate(p)] for p in paths]
    shape = profile([('POLY',dict(path=p)) for p in paths],dict(width=w,height=h,minX=0,maxY=0))
    return dict(paths=paths,profile=shape,holes=holes,keepouts=keepouts,cornerRadiusMm=r)


def mounting_pad(item):
    """An isolated plated through pad in native PCB coordinates, dimensions in mil."""
    x,y = item['centerMm']
    hole,pad = [round(item[k]/MM,5) for k in ('diameterMm','padDiameterMm')]
    return dict(groupId=0,netName='',layerId=12,num='',centerX=round(x/MM,5),centerY=round(-y/MM,5),
                padAngle=0,hole=dict(holeType='ROUND',width=hole,height=hole),
                defaultPad=dict(padType='ELLIPSE',width=pad,height=pad),specialPad=[],
                padOffsetX=0,padOffsetY=0,relativeAngle=0,plated=True,padType='NORMAL',
                topSolderExpansion=None,bottomSolderExpansion=None,topPasteExpansion=None,
                bottomPasteExpansion=None,locked=True,zIndex=-1,connectMode=None,spokeSpace=None,
                spokeWidth=None,spokeAngle=None,padLen=0)
