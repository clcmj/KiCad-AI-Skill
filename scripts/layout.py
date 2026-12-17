"""KiCad 10 Python only. New rectangular two-layer plated-through-hole drafts."""
import math,json,sys,heapq,collections
from pathlib import Path
import wx
app=wx.App(False)
import pcbnew as p

def xy(x,y):
    return p.VECTOR2I(p.FromMM(100+x),p.FromMM(70+y))

def position(v):
    return (round(p.ToMM(v.x)-100,5),round(p.ToMM(v.y)-70,5))

def place(board,spec,lib,target_dir):
    w,h=spec['board_mm']
    used=[]
    known={}
    components=[]
    nets={}
    pads=[]
    for part in spec['parts']:
        group,model=part['footprint'].split(':')
        folder=Path(target_dir)/'Local.pretty' if group=='Local' else lib/(group+'.pretty')
        f=p.FootprintLoad(str(folder),model)
        if not f:
            raise ValueError('找不到封装 '+part['footprint'])
        f.SetFPID(p.LIB_ID(group,model))
        f.SetReference(part['ref'])
        f.SetValue(part['value'])
        f.SetPath(p.KIID_PATH('/'+spec['root']+'/'+part['uuid']))
        f.SetPosition(xy(0,0))
        box=f.GetBoundingBox(False,False)
        left,top=position(box.GetOrigin())
        right,bottom=position(box.GetEnd())
        width=max((len(part['ref'])+1)*1.2,right-left)
        mid=(left+right)/2
        components.append((part,f,(mid-width/2,top-2.1,mid+width/2,bottom)))
    def priority(row):
        part,f,(l,t,r,b)=row
        return ('at_mm' not in part,-(r-l)*(b-t))
    for part,f,(l,t,r,b) in sorted(components,key=priority):
        pinmap=part['contacts']
        related=[v for n,v in known.values() if set(n)&set(part['pins'].values())]
        def evaluate(x,y):
            rect=(l+x,t+y,r+x,b+y)
            a,c,d,e=rect
            if a<1 or c<1 or d>w-1 or e>h-1:
                return None
            if any(d+0.8>L and R+0.8>a and e+0.8>T and B+0.8>c for L,T,R,B in used):
                return None
            center=((a+d)/2,(c+e)/2)
            score=sum(math.dist(center,pt) for pt in related)+.4*math.dist(center,(w/2,h/2))
            return score,x,y,rect,center
        if 'at_mm' in part:
            result=evaluate(*part['at_mm'])
        else:
            candidates=(evaluate(x/2,y/2) for x in range(math.ceil(2*(1-l)),math.floor(2*(w-1-r))+1)
                        for y in range(math.ceil(2*(1-t)),math.floor(2*(h-1-b))+1))
            result=min((v for v in candidates if v),default=None)
        if result is None:
            raise ValueError('元件越界、重叠或空间不足，请调整尺寸或位置 '+part['ref'])
        _,x,y,rect,center=result
        used.append(rect)
        known[part['ref']]=(list(part['pins'].values()),center)
        f.SetPosition(xy(x,y))
        f.Reference().SetPosition(xy(center[0],rect[1]+.85))
        board.Add(f)
        if {pad.GetNumber() for pad in f.Pads()}!=set(pinmap):
            raise ValueError('封装与符号引脚不一致 '+part['ref'])
        for pad in f.Pads():
            if pad.GetAttribute()!=p.PAD_ATTRIB_PTH:
                raise ValueError('此布局器只支持电镀通孔元件 '+part['ref'])
            c=pinmap[pad.GetNumber()]
            key=c['net']
            if key not in nets:
                nets[key]=p.NETINFO_ITEM(board,key)
                board.Add(nets[key])
            pad.SetNet(nets[key])
            pad.SetPinType(c['kind'])
            if c['fn'] not in ('','~'):
                pad.SetPinFunction(c['fn'])
            size=pad.GetBoundingBox()
            pads.append((key,position(pad.GetPosition()),p.ToMM(size.GetWidth())/2,p.ToMM(size.GetHeight())/2))
    return nets,pads

def route(b,spec,nets,pads):
    # Conservative grid keepouts. Switch layers only at plated pads.
    unit=.25
    w,h=spec['board_mm']
    width=spec['track_mm']
    margin=spec['clearance_mm']
    edge=math.ceil((.55+width/2)/unit)
    xmax,ymax=math.floor(w/unit)-edge,math.floor(h/unit)-edge
    def grid(pt):
        return tuple(round(v/unit) for v in pt)
    def block(at,a,c):
        x,y=at
        return {(i,j) for i in range(math.floor((x-a)/unit),math.ceil((x+a)/unit)+1)
                   for j in range(math.floor((y-c)/unit),math.ceil((y+c)/unit)+1)}
    grouped=collections.defaultdict(list)
    for n,pt,a,c in pads:
        grouped[n].append(pt)
    tracks={p.F_Cu:[],p.B_Cu:[]}
    missed=[]
    def search(start,goal,blocked):
        if start in blocked or goal in blocked:
            return None
        prev={start:None}
        costs={start:0}
        heap=[(0,0,start)]
        while heap:
            _,cost,u=heapq.heappop(heap)
            if cost!=costs[u]:
                continue
            if u==goal:
                points=[]
                while u is not None:
                    points.append(u)
                    u=prev[u]
                return points[::-1]
            x,y=u
            for dx,dy in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
                v=(x+dx,y+dy)
                if not (edge<=v[0]<=xmax and edge<=v[1]<=ymax) or v in blocked:
                    continue
                if dx and dy and ((x+dx,y) in blocked or (x,y+dy) in blocked):
                    continue
                bend=prev[u] and (x-dx,y-dy)!=prev[u]
                g=cost+(14 if dx and dy else 10)+(7 if bend else 0)
                if g<costs.get(v,math.inf):
                    prev[v]=u
                    costs[v]=g
                    ax,ay=sorted([abs(goal[i]-v[i]) for i in (0,1)])
                    heapq.heappush(heap,(g+10*ay+4*ax,g,v))
    for n,pts in sorted(grouped.items(),key=lambda kv:-len(kv[1])):
        if len(pts)<2:
            continue
        blocked=set()
        for other,at,a,c in pads:
            if other!=n:
                d=margin+width/2+.05
                blocked.update(block(at,a+d,c+d))
        keep={layer:blocked.copy() for layer in tracks}
        for layer,points in tracks.items():
            d=width+margin+.05
            for point in points:
                keep[layer].update(block(point,d,d))
        done=[pts[0]]
        pending=pts[1:]
        while pending:
            _,start,end=min((math.dist(a,c),a,c) for a in done for c in pending)
            pending.remove(end)
            paths=[]
            for layer in tracks:
                path=search(grid(start),grid(end),keep[layer])
                if path and len(path)>1:
                    paths.append((len(path),layer,path))
            if not paths:
                missed.append((n,start,end))
                continue
            _,layer,path=min(paths)
            done.append(end)
            tracks[layer].extend((a*unit,c*unit) for a,c in path)
            points=[start]
            for (ax,ay),(x,y),(cx,cy) in zip(path,path[1:],path[2:]):
                if x-ax!=cx-x or y-ay!=cy-y:
                    points.append((x*unit,y*unit))
            points.append(end)
            for a,c in zip(points,points[1:]):
                tr=p.PCB_TRACK(b)
                tr.SetStart(xy(*a))
                tr.SetEnd(xy(*c))
                tr.SetWidth(p.FromMM(width))
                tr.SetLayer(layer)
                tr.SetNet(nets[n])
                b.Add(tr)
    return missed

def main():
    job,lib,target=sys.argv[1:]
    spec=json.loads(Path(job).read_text())
    target=Path(target)
    if target.exists():
        raise ValueError('拒绝覆盖原板')
    b=p.BOARD()
    b.SetCopperLayerCount(2)
    w,h=spec['board_mm']
    corners=[(0,0),(w,0),(w,h),(0,h),(0,0)]
    for a,c in zip(corners,corners[1:]):
        edge=p.PCB_SHAPE(b)
        edge.SetLayer(p.Edge_Cuts)
        edge.SetWidth(p.FromMM(.05))
        edge.SetShape(p.SHAPE_T_SEGMENT)
        edge.SetStart(xy(*a))
        edge.SetEnd(xy(*c))
        b.Add(edge)
    nets,pads=place(b,spec,Path(lib),target.parent)
    missed=route(b,spec,nets,pads) if spec['route'] else []
    p.SaveBoard(str(target),b)
    out=p.LoadBoard(str(target))
    print(json.dumps(dict(tracks=len(out.GetTracks()),unrouted=missed,
        anchors_mm={f.GetReference():position(f.GetPosition()) for f in out.GetFootprints()})))
try:
    main()
except Exception as exc:
    sys.exit(str(exc))
