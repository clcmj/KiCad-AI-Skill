"""Read the active KiCad PCB over IPC. Selection or a single guarded move is opt-in. Never saves a board."""
import argparse
import math
import json
from pathlib import Path
import sys
from kipy import KiCad

def move_one(board,args):
    from kipy.geometry import Vector2
    ref,x,y=args.move
    coords=[float(x),float(y),*args.from_mm]
    if not all(math.isfinite(a) and abs(a)<2100 for a in coords):
        raise ValueError('坐标不合法')
    target=tuple(round(a*1e6) for a in coords[:2])
    expected=tuple(round(a*1e6) for a in coords[2:])
    def get():
        matches=[f for f in board.get_footprints() if f.reference_field.text.value==ref]
        if len(matches)!=1:
            raise ValueError('位号不唯一或未找到 '+ref)
        return matches[0]
    def pos(f):
        return f.position.x,f.position.y
    f=get()
    if pos(f)!=expected:
        raise ValueError('原坐标已改变，先重新读取实时状态')
    if f.locked or any(str(i.id)==str(f.id) for g in board.get_groups() for i in g.items):
        raise ValueError('锁定或分组的元件不可单独移动')
    if target==expected:
        raise ValueError('当前已在目标位置')
    change=dict(ref=ref,old_mm=coords[2:],new_mm=coords[:2],applied=False)
    if not args.apply:
        return change
    commit=board.begin_commit()
    try:
        f.position=Vector2.from_xy(*target)
        edited=board.update_items([f])
        if len(edited)!=1 or str(edited[0].id)!=str(f.id) or pos(edited[0])!=target:
            raise RuntimeError('编辑器未确认移动')
    except Exception:
        board.drop_commit(commit)
        raise
    try:
        board.push_commit(commit,'Move '+ref+' via KiCad skill')
    except Exception as exc:
        raise RuntimeError('提交状态未知，请回读当前位置，勿自动重试') from exc
    if pos(get())!=target:
        raise RuntimeError('已提交但回读异常，请在编辑器中检查或撤销')
    change.update(applied=True,saved=False)
    return change

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--select', nargs='+', metavar='REF')
    p.add_argument('--expect', type=Path, help='Require this full board path before selecting')
    p.add_argument('--move',nargs=3,metavar=('REF','X','Y'),help='预览单个元件的移动，坐标为绝对毫米')
    p.add_argument('--from-mm',nargs=2,type=float,help='要求当前绝对坐标与这两个值匹配')
    p.add_argument('--apply',action='store_true',help='在当前编辑器内执行已指定的移动，不保存文件')
    args = p.parse_args()
    if args.move and (not args.expect or not args.from_mm or args.select):
        p.error('移动需指定 --expect 和 --from-mm，且不能同时选择元件')
    if not args.move and (args.apply or args.from_mm):
        p.error('请先指定 --move')
    if args.expect and not args.expect.is_absolute():
        p.error('--expect 需要完整绝对路径')
    if args.select and not args.expect:
        p.error('定位元件需要 --expect 指定目标 PCB 路径')
    client = KiCad(client_name='Codex KiCad inspector', timeout_ms=4000)
    version = str(client.get_version())
    board = client.get_board()
    doc = board.document
    file = Path(doc.board_filename)
    if not file.is_absolute() and doc.project.path:
        file = Path(doc.project.path) / file
    if args.expect and (not file.is_absolute() or file.resolve() != args.expect.resolve()):
        raise ValueError('当前 PCB 与目标不符，当前为 ' + str(file))
    if args.move:
        if not file.is_file() or file.suffix!='.kicad_pcb':
            raise ValueError('不能定位已保存的板文件')
        moved=move_one(board,args)
        print(json.dumps(dict(file=str(file),move=moved),ensure_ascii=False,indent=2))
        print('走线不会跟随。请在编辑器内检查板边、间距并重新运行 DRC。')
        return
    fps = board.get_footprints()
    def ref(f):
        return f.reference_field.text.value
    result = dict(version=version, file=str(file), copper_layers=board.get_copper_layer_count(),
                  tracks=len(board.get_tracks()), nets=len(board.get_nets()),
                  footprints=[dict(ref=ref(f), value=f.value_field.text.value,
                                   x_mm=f.position.x/1e6, y_mm=f.position.y/1e6,
                                   angle=f.orientation.degrees, locked=f.locked)
                              for f in sorted(fps,key=ref)])
    if args.select:
        selected = []
        for r in dict.fromkeys(args.select):
            match = [f for f in fps if ref(f)==r]
            if len(match)!=1:
                raise ValueError(f'{r} 匹配了 {len(match)} 个封装，未更改选择')
            selected.extend(match)
        board.add_to_selection(selected)
        ids = {str(f.id) for f in board.get_selection()}
        if any(str(f.id) not in ids for f in selected):
            raise RuntimeError('编辑器未确认选中，请检查当前工具状态')
        result['selected'] = list(dict.fromkeys(args.select))
    print(json.dumps(result, ensure_ascii=False,indent=2))

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'IPC 操作失败，{exc}\n请检查 KiCad 偏好设置 → 插件 → 启用 KiCad API，打开 PCB 编辑器并关闭模态对话框。也可以用 board 读取已保存的文件。',file=sys.stderr)
        sys.exit(2)
