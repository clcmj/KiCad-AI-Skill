"""Offline readout and explicit copy-only placement for macOS KiCad 10."""
from pathlib import Path
import json, math, sys
import wx
app = wx.App(False)
import pcbnew as pcb

def point(v):
    return [round(pcb.ToMM(x),6) for x in (v.x,v.y)]

def pads(f):
    return [dict(number=p.GetNumber(),net=p.GetNetname(),center_mm=point(p.GetPosition()),
                 pad_mm=point(p.GetSize()),drill_mm=point(p.GetDrillSize())) for p in f.Pads()]

def main():
    if sys.argv[1]=='--footprint':
        src=Path(sys.argv[2])
        f=pcb.FootprintLoad(str(src.parent),src.stem)
        if not f:
            raise ValueError('封装读取失败')
        points=pads(f)
        distances=[dict(pair=[a['number'],b['number']],mm=round(math.dist(a['center_mm'],b['center_mm']),5))
                   for a,b in zip(points,points[1:])]
        return dict(file=str(src),pads=points,successive_pad_distances=distances)
    src=Path(sys.argv[1]).resolve()
    b=pcb.LoadBoard(str(src))
    if not b:
        raise ValueError('无法读取 PCB')
    if len(sys.argv)>2:
        dest,ref,x,y=sys.argv[2:]
        target=Path(dest)
        if target.exists() or target.resolve()==src:
            raise ValueError('拒绝覆盖已有文件')
        matches=[f for f in b.GetFootprints() if f.GetReference()==ref]
        if len(matches)!=1 or matches[0].IsLocked():
            raise ValueError('找不到唯一且未锁定的元件 '+ref)
        f=matches[0]
        if f.GetParentGroup():
            raise ValueError('元件隶属分组，请在编辑器中整体调整')
        old=point(f.GetPosition())
        xy=[float(x),float(y)]
        if not all(math.isfinite(v) and abs(v)<2100 for v in xy):
            raise ValueError('坐标超出可用范围')
        v=pcb.VECTOR2I(*(round(a*1e6) for a in xy))
        if not b.GetBoardEdgesBoundingBox().Contains(v):
            raise ValueError('新锚点在板框包围盒外')
        f.SetPosition(v)
        pcb.SaveBoard(str(target),b)
        readback=pcb.LoadBoard(str(target))
        got=[point(o.GetPosition()) for o in readback.GetFootprints() if o.GetReference()==ref]
        if got!=[point(v)]:
            raise ValueError('回读坐标不一致，请丢弃此副本')
        return dict(file=str(target),ref=ref,old_mm=old,new_mm=got[0])
    box=b.GetBoardEdgesBoundingBox()
    result=dict(file=str(src),copper_layers=b.GetCopperLayerCount(),
                copper_stack=[b.GetStandardLayerName(i) for i in b.GetEnabledLayers().CuStack()],
                edge_bbox_mm=[pcb.ToMM(box.GetWidth()),pcb.ToMM(box.GetHeight())],
                tracks_and_vias=len(b.GetTracks()),footprints=[])
    for f in sorted(b.GetFootprints(),key=lambda a:a.GetReference()):
        x,y=point(f.GetPosition())
        result['footprints'].append(dict(ref=f.GetReference(),value=f.GetValue(),
            footprint=str(f.GetFPID().GetLibItemName()),layer=b.GetLayerName(f.GetLayer()),
            x_mm=x,y_mm=y,angle=f.GetOrientationDegrees(),locked=f.IsLocked(),pads=pads(f)))
    return result

try:
    print(json.dumps(main(),indent=2,ensure_ascii=False))
except Exception as exc:
    sys.exit(str(exc))
