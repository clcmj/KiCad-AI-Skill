#!/usr/bin/env python3
"""KiCad local assistant. Python 3.9+; check and export use only the standard library."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET
import hashlib
import zipfile
import re
import shutil
import subprocess as sp
import sys
import tempfile

sys.dont_write_bytecode=True
HERE = Path(__file__).resolve().parent
IPC = Path(os.getenv('KICAD_IPC_PYTHON',Path.home()/'.local/share/codex-kicad/ipc-0.9.3/bin/python'))
TYPES = ('.kicad_pro','.kicad_sch','.kicad_pcb')
FORMATS = ('svg','bom','netlist','render','step','gerbers','drill','pos','views')

def locate():
    override = os.getenv('KICAD_CLI')
    for name in ([override] if override else ['kicad-cli',
        '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli',
        '/Applications/KiCad.app/Contents/MacOS/kicad-cli']):
        entry = shutil.which(os.path.expanduser(name))
        if entry:
            return Path(entry).resolve()
    raise ValueError('未找到 KiCad，请用 KICAD_CLI 指定可执行文件')

def inputs(path):
    src = Path(path).expanduser().resolve(strict=True)
    if src.is_dir():
        choices = sorted(p for p in src.glob('*.kicad_pro') if p.is_file())
        if not choices:
            designs = [p for p in src.iterdir() if p.is_file() and p.suffix in TYPES[1:]]
            stems = sorted({p.stem for p in designs})
            if len(stems)==1:
                return {p.suffix.split('_')[-1]:p for p in designs}
            raise ValueError('目录里没有唯一工程，请指定文件 '+str(stems))
        if len(choices)!=1:
            raise ValueError('目录里有多个工程，请指定文件 '+str([f.name for f in choices]))
        src=choices[0]
    if src.suffix not in TYPES or not src.is_file():
        raise ValueError('需要 .kicad_pro、.kicad_sch 或 .kicad_pcb 文件')
    files = {k:src.with_suffix('.kicad_'+k) for k in ['sch','pcb']}
    files = {k:v for k,v in files.items() if v.is_file() and src.suffix in ('.kicad_pro',v.suffix)}
    if not files:
        raise ValueError('没有找到同名原理图或 PCB，请指定文件')
    return files

def run(cmd, target, allowed=(0,)):
    r = sp.run(cmd,stdout=sp.PIPE,stderr=sp.STDOUT,text=True,errors='replace')
    output = [x for x in r.stdout.splitlines() if not x.startswith('Fontconfig warning:')]
    if r.returncode not in allowed:
        raise RuntimeError(f'{cmd[1:3]} 失败，退出码 {r.returncode}\n'+ '\n'.join(output[-15:]))
    if output:
        print('\n'.join(output))
    files = list(target.rglob('*')) if target.is_dir() else [target]
    valid = sorted(f for f in files if f.is_file() and f.stat().st_size)
    if not valid:
        raise RuntimeError('未生成有效文件 '+str(target))
    print('已生成', ', '.join(f.name for f in valid))
    return r.returncode

def check(cli, files, out):
    status = 0
    for kind,source in files.items():
        op = 'erc' if kind=='sch' else 'drc'
        report = out/(op+'.json')
        flags = [] if kind=='sch' else ['--refill-zones']
        parity = kind=='pcb' and 'sch' in files
        if parity:
            flags.append('--schematic-parity')
        try:
            code = run([cli,kind,op,'--format','json','--severity-all',
                        *flags,'-o',report,source],report)
            d = json.loads(report.read_text())
            if kind=='sch':
                groups = [(s['path'],s['violations']) for s in d['sheets']]
                if not groups:
                    raise ValueError('没有检查到原理图页')
            else:
                groups = [('板级规则',d['violations']),('未连接',d['unconnected_items'])]
                if parity:
                    groups.append(('图板一致性',d['schematic_parity']))
                else:
                    print('只查 PCB，未进行图板一致性检查')
            issues = [(name,v) for name,items in groups for v in items]
            counts = Counter(v['severity'] for _,v in issues)
            print(op.upper(),dict(counts) or '未报告违规', '忽略规则数',len(d.get('ignored_checks',[])))
            print('各组条数',[(k,len(v)) for k,v in groups])
            for name,v in sorted(issues,key=lambda row:row[1]['severity']!='error')[:5]:
                print(name,v['severity'],v.get('type',''),v['description'],
                      ' '.join(i.get('description','') for i in v.get('items',[])[:2]))
            if (issues or code) and not status:
                status=4
        except (RuntimeError,ValueError,KeyError,OSError,TypeError,AttributeError) as exc:
            print(op.upper(),'检查未完成',exc,file=sys.stderr)
            status=2
    if status!=2:
        write_summary(out)
        print('中文汇总',out/'检查报告.md')
    return status

def export(cli,files,out,formats,layers):
    jobs=[]
    for fmt in dict.fromkeys(formats):
        if fmt=='svg':
            if 'sch' in files:
                jobs.append(('sch','schematic',['sch','export','svg'],True))
            if 'pcb' in files:
                for side in ('F','B'):
                    jobs.append(('pcb',side+'.svg',['pcb','export','svg','--mode-single','--page-size-mode','2',
                        '--layers',side+'.Cu,'+side+'.Silkscreen,Edge.Cuts'],False))
        elif fmt=='bom':
            jobs.append(('sch','bom.csv',['sch','export','bom'],False))
        elif fmt=='netlist':
            jobs.append(('sch','netlist.xml',['sch','export','netlist','--format','kicadxml'],False))
        elif fmt=='render':
            jobs.append(('pcb','board.png',['pcb','render','--width','1920','--height','1080'],False))
        elif fmt=='step':
            jobs.append(('pcb','board.step',['pcb','export','step','--subst-models'],False))
        elif fmt=='pos':
            jobs.append(('pcb','position.csv',['pcb','export','pos','--format','csv','--units','mm','--side','both','--exclude-dnp'],False))
        elif fmt=='views':
            for side,rotate in [('top','0,0,0'),('bottom','0,0,0'),('angled','-20,8,15')]:
                jobs.append(('pcb',side+'.png',['pcb','render','--side','bottom' if side=='bottom' else 'top',
                        '--rotate',rotate,'--quality','high','--width','1920','--height','1280','--background','opaque'],False))
        elif fmt=='gerbers':
            if not layers:
                raise ValueError('请根据实际叠层和板厂要求给出 --layers，含所有铜层和板框')
            jobs.append(('pcb','gerbers',['pcb','export','gerbers','--check-zones','--layers',layers],True))
        elif fmt=='drill':
            jobs.append(('pcb','drill',['pcb','export','drill','--format','excellon'],True))
    failed=False
    for kind,name,cmd,is_dir in jobs:
        try:
            if kind not in files:
                raise ValueError('缺少 '+kind+' 输入')
            dest=out/name
            if is_dir:
                dest.mkdir()
            run([cli,*cmd,'-o',dest,files[kind]],dest)
        except (OSError,RuntimeError,ValueError) as exc:
            print(name,exc,file=sys.stderr)
            failed=True
    return 2 if failed else 0

def native(py,*args):
    if not py.is_file():
        raise ValueError('该操作需要 KiCad 自带的 Python 与 pcbnew 绑定')
    r=sp.run([py,HERE/'board.py',*args],capture_output=True,text=True,errors='replace')
    if r.returncode:
        raise ValueError('\n'.join(r.stderr.splitlines()[-2:]) or '板文件读取失败')
    return json.loads(r.stdout)

def write_summary(out):
    tips={
        'unconnected_items':'检查下方两处焊盘和走线，确认同网铜线实际相连。修改后重铺铜并复查。',
        'shorting_items':'检查不同网络相碰的位置，重点看焊盘、过孔和铺铜。',
        'clearance':'对照板厂最小间距和当前网络规则，调整走线或元件位置。',
        'pin_not_connected':'核实该引脚的用途，需要连接就补线，确实允许悬空才标记为不连接。',
        'power_pin_not_driven':'沿电源网络查供电来源和引脚类型，先确认供电路径。',
    }
    content=['# KiCad 工程检查','']
    for op in ['erc','drc']:
        path=out/(op+'.json')
        if not path.is_file():
            continue
        try:
            data=json.loads(path.read_text())
        except ValueError:
            continue
        groups=[(s['path'],s['violations']) for s in data['sheets']] if op=='erc' else [
            ('板级规则',data['violations']),('未连接',data['unconnected_items'])]
        if op=='drc' and (out/'erc.json').exists():
            groups.append(('图板一致性',data['schematic_parity']))
        content.extend(['## '+op.upper()+'　'+data['source'],''])
        if op=='drc' and not (out/'erc.json').exists():
            content.extend(['未进行原理图一致性检查。',''])
        for name,items in groups:
            content.extend([f'### {name}　{len(items)} 项',''])
            for it in items:
                label={'error':'错误','warning':'警告','exclusion':'已排除'}.get(it['severity'],it['severity'])
                content.append(f"- {label}　{it.get('type','')}　{it.get('description','')}")
                if it.get('type') in tips:
                    content.append('  - '+tips[it['type']])
                for obj in it.get('items',[]):
                    pos=obj.get('pos')
                    where=f"　({pos['x']}, {pos['y']}) {data.get('coordinate_units','')}" if pos else ''
                    content.append('  - '+obj.get('description','')+where)
            if items:
                content.append('')
        content.extend(['当前工程忽略的规则　'+('、'.join(x['key'] for x in data.get('ignored_checks',[])) or '无'),''])
    (out/'检查报告.md').write_text('\n'.join(content),encoding='utf-8')

def trace(cli,files,out,args):
    if 'sch' not in files:
        raise ValueError('trace 请指定原理图或工程')
    path=out/'netlist.xml'
    run([cli,'sch','export','netlist','--format','kicadxml','-o',path,files['sch']],path)
    try:
        nets=ET.parse(path).findall('./nets/net')
    except ET.ParseError as exc:
        raise ValueError('网表解析失败') from exc
    matches=[]
    for n in nets:
        nodes=[v.attrib for v in n.findall('node')]
        pins=[v['ref']+'.'+v['pin'] for v in nodes]
        if args.pin in pins:
            matches.append((n.get('name',''),pins,nodes))
    if len(matches)!=1:
        raise ValueError(f'{args.pin} 对应 {len(matches)} 个网络，检查位号、引脚或悬空情况')
    net,pins,nodes=matches[0]
    print('原理图网络',net,'　同一网络的引脚',', '.join(pins))
    missing=sorted(set(args.with_pins)-set(pins))
    wrong=args.expect is not None and net not in (args.expect,'/'+args.expect.lstrip('/'))
    if missing:
        print('未在该网络上的预期引脚',missing)
    if wrong:
        print('网络名与预期不符，预期',args.expect,'实际',net)
    (out/'trace.json').write_text(json.dumps(dict(net=net,nodes=nodes,missing=missing,
            expected_net=args.expect,wrong_net=wrong),ensure_ascii=False,indent=2))
    print('网表只表示设计连接，实板通断和固件引脚需另核对。')
    return 4 if missing or wrong else 0

def move_copy(cli,py,files,out,args):
    source=files['pcb']
    target=out/source.name
    for ext in ('.kicad_pro','.kicad_dru'):
        side=source.with_suffix(ext)
        if side.is_file():
            shutil.copy2(side,out/side.name)
    result=native(py,source,target,args.ref,str(args.x),str(args.y))
    print('已在副本移动并回读',result)
    print('仅生成 PCB 布局试稿，走线不会自动跟随。以下是副本 DRC，原工程未改动。')
    return check(cli,{'pcb':target},out)

def pack(out,stem,stack):
    files=list((out/'gerbers').glob('*'))+list((out/'drill').glob('*.drl'))
    files=sorted(f for f in files if f.is_file() and f.suffix!='.gbrjob')
    required={'Profile','Soldermask,Top','Soldermask,Bot','Legend,Top','Legend,Bot'}
    required.update(f'Copper,L{i+1}' for i in range(len(stack)))
    seen=set()
    hashes=[]
    drills=0
    for f in files:
        data=f.read_bytes()
        hashes.append(hashlib.sha256(data).hexdigest()+'  '+f.name)
        if f.suffix=='.drl':
            if not data.rstrip().endswith(b'M30') or not re.search(rb'(?m)^[XY]-?\d+',data):
                raise ValueError('钻孔文件没有可核实的孔位或结束标记 '+f.name)
            drills+=1
            continue
        tag=re.search(rb'%TF.FileFunction,([^*]+)\*%',data)
        if not tag or not data.rstrip().endswith(b'M02*'):
            raise ValueError('Gerber 文件头或结束标记异常 '+f.name)
        parts=tag[1].decode().split(',')
        role=','.join(parts[:1 if parts[0]=='Profile' else 2])
        if role=='Profile' and b'D01*' not in data:
            raise ValueError('未找到板框绘制记录')
        if role not in required or role in seen:
            raise ValueError('层类型重复或不符合预期 '+role)
        seen.add(role)
    if required-seen or not drills:
        raise ValueError(f'缺少必要层或钻孔数据 {required-seen}，钻孔文件 {drills} 个。无孔板请用 export 自定义导出。')
    target=out/(stem+'-bare-board.zip')
    tmp=target.with_suffix('.partial')
    with zipfile.ZipFile(tmp,'x',zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f,f.name)
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() or len(z.namelist())!=len(files):
            raise ValueError('ZIP 校验未通过')
    (out/'SHA256SUMS.txt').write_text('\n'.join(hashes)+'\n')
    tmp.rename(target)
    print('已核对生产层和 ZIP 结构',target,'请再检查实际孔位、封装尺寸及板厂工艺。')
    return 0

def fab(cli,py,files,out,args):
    if not {'pcb','sch'}<=files.keys():
        raise ValueError('fab 需要同名原理图和 PCB，请传入工程文件或目录')
    def snapshot():
        board=files['pcb']
        paths=set(files.values())|{board.with_suffix(ext) for ext in ('.kicad_pro','.kicad_dru')}
        paths.add(args.rules or board.parent/'input.json')
        return {f:hashlib.sha256(f.read_bytes()).hexdigest() for f in paths if f.is_file()}
    initial=snapshot()
    status=check(cli,files,out)
    if status:
        print('检查未完成或有待复核报告项，暂不自动打包。复核后仍可用 export 单独导出。')
        return status
    import review
    rules=review.rules_for(files,args.rules)
    if rules:
        if export(cli,files,out,['netlist'],None):
            return 2
        if review.review(out/'netlist.xml',rules,out):
            print('自定义接线要求未满足，未打包。')
            return 4
    board=native(py,files['pcb'])
    stack=board['copper_stack']
    if len(stack)!=board['copper_layers'] or len(stack)<2:
        raise ValueError('未能确定完整铜层叠层')
    layers=','.join(stack+['F.Mask','B.Mask','F.Silkscreen','B.Silkscreen','Edge.Cuts'])
    print('导出层',layers)
    status=export(cli,files,out,['gerbers','drill'],layers)
    if status:
        return status
    if args.jlc:
        path=out/'smd.csv'
        run([cli,'pcb','export','pos','--format','csv','--units','mm','--side','both',
             '--smd-only','--exclude-fp-th','--exclude-dnp','-o',path,files['pcb']],path)
        review.jlc(path,out)
        (out/'嘉立创核对.md').write_text('裸板压缩包仅含 Gerber 和钻孔。贴片草表另存，按贴片坐标筛选，手焊件、排除项和未装配项须单独复核。请检查外形尺寸、孔位、阻焊、层数、板厚、铜厚、原点、旋转和极性，核完料号再下单。未上传或订购。')
    if initial!=snapshot():
        raise ValueError('检查和导出期间工程文件发生了变化，请重新运行')
    return pack(out,files['pcb'].stem,stack)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('doctor',help='检查本机 KiCad 版本、库和接口')
    f=sub.add_parser('find',help='搜索标准符号和封装库')
    f.add_argument('keyword')
    fp=sub.add_parser('footprint',help='读取标准库封装的焊盘、中心距和孔径')
    fp.add_argument('id',help='库名:封装名，或本地 .kicad_mod 路径')
    for action,desc in [('draft','从已核实的引脚清单新建原理图或双层通孔板'),('make-footprint','由尺寸清单生成通孔封装并回读')]:
        a=sub.add_parser(action,help=desc,description=desc)
        a.add_argument('spec',type=Path)
        a.add_argument('--out',type=Path)
        if action=='draft':
            a.add_argument('--stage',choices=['sch','place','route'],default='sch')
    descriptions = {
        'review':'按要求核对接线、上拉、电压范围及空脚',
        'cost':'基于本地单价表按数量估算物料费用',
        'board':'列出板框、铜层、元件与焊盘信息',
        'check':'检查电气规则、PCB 规则与图板一致性，写出检查报告',
        'export':'导出预览、三视图、网表、物料、坐标或生产文件',
        'trace':'查原理图同网引脚，可对照预期网名和引脚',
        'move':'在副本中按绝对坐标移动元件并复查，不自动重布线',
        'fab':'检查图板并打包常规有孔裸板的 Gerber 和钻孔文件',
    }
    for name,desc in descriptions.items():
        a=sub.add_parser(name,help=desc,description=desc)
        a.add_argument('source')
        if name!='board':
            a.add_argument('--out',type=Path)
        if name in ('fab','review'):
            a.add_argument('--rules',type=Path,help='可传原始设计 JSON 或单独的接线约束')
        if name=='fab':
            a.add_argument('--jlc',action='store_true',help='附加嘉立创贴片表草稿与核对清单')
        if name=='cost':
            a.add_argument('--prices',type=Path,help='单价 CSV，缺项保留为空')
            a.add_argument('--qty',type=int,default=1)
        if name=='trace':
            a.add_argument('pin',help='位号.引脚，如 U1.2')
            a.add_argument('--expect',help='期望的网络名')
            a.add_argument('--with-pins',nargs='+',default=[],help='要核对的同网端点，如 J1.2 R1.2')
        if name=='move':
            a.add_argument('ref')
            a.add_argument('x',type=float,help='绝对 X，mm')
            a.add_argument('y',type=float,help='绝对 Y，mm')
        if name=='export':
            a.add_argument('--formats',nargs='+',choices=FORMATS,default=['svg'])
            a.add_argument('--layers')
    sub.add_parser('live',add_help=False,help='live --help 查看实时连接选项')
    sub.add_parser('cli',add_help=False,help='转发 KiCad CLI 参数')
    if sys.argv[1:2]==['live']:
        if not IPC.is_file():
            raise ValueError('缺少独立 kicad-python 环境，见 SKILL.md')
        return sp.call([IPC,HERE/'live.py',*sys.argv[2:]])
    cli=locate()
    if sys.argv[1:2]==['cli']:
        return sp.call([cli,*sys.argv[2:]])
    args=p.parse_args()
    root=cli.parent.parent
    version=sp.check_output([cli,'version'],text=True).strip()
    major=version.split('.')[0]
    def lib(kind):
        var='KICAD'+major+'_'+kind.upper()+'_DIR'
        if os.getenv(var):
            return Path(os.environ[var]).expanduser()
        roots=[root/'SharedSupport',root/'share/kicad',root/'share',Path('/usr/share/kicad')]
        return next((r/(kind+'s') for r in roots if (r/(kind+'s')).is_dir()),roots[0]/(kind+'s'))
    py=root/'Frameworks/Python.framework/Versions/Current/bin/python3'
    if args.action=='doctor':
        print('KiCad',version,cli)
        for item in (lib('symbol'),lib('footprint'),py,IPC):
            print('已找到' if item.exists() else '未找到',item)
        pref=Path(os.getenv('KICAD_CONFIG_HOME',Path.home()/'Library/Preferences/kicad'))/(major+'.0')/'kicad_common.json'
        if pref.is_file():
            print('本地配置 IPC',json.loads(pref.read_text()).get('api',{}).get('enable_server','未知'))
        return 0
    if args.action=='find':
        if not any(lib(x).is_dir() for x in ('symbol','footprint')):
            raise ValueError('未找到符号库或封装库，检查 KiCad 库路径')
        key=args.keyword.casefold()
        matches=[]
        for file in sorted(lib('symbol').glob('*.kicad_sym')):
            for symbol in re.findall(r'^\t\(symbol "([^"]+)"',file.read_text(errors='replace'),re.M):
                if key in symbol.casefold():
                    matches.append('符号 '+file.stem+':'+symbol)
        for file in sorted(lib('footprint').glob('*.pretty/*.kicad_mod')):
            if key in file.stem.casefold():
                matches.append('封装 '+file.parent.stem+':'+file.stem)
        print('标准库匹配',len(matches),'项，最多显示 60 项')
        for item in matches[:60]:
            print(item)
        return 0
    if args.action=='footprint':
        src=Path(args.id).expanduser()
        if not src.is_file() and ':' in args.id:
            name,mod=args.id.split(':',1)
            if not name or not mod or any(c in name+mod for c in ['/','\\']):
                raise ValueError('请指定库名:封装名')
            src=lib('footprint')/(name+'.pretty')/(mod+'.kicad_mod')
        if not src.is_file() or src.suffix!='.kicad_mod':
            raise ValueError('找不到封装 '+str(src))
        print(json.dumps(native(py,'--footprint',src.resolve()),ensure_ascii=False,indent=2))
        return 0
    if args.action in ('draft','make-footprint'):
        import design,review
        if major!='10' or not py.exists():
            raise ValueError('新建设计与封装需要 macOS KiCad 10 应用内置 Python')
        parent=(args.out or args.spec.resolve(strict=True).parent/'outputs').expanduser().resolve()
        parent.mkdir(exist_ok=True,parents=True)
        out=Path(tempfile.mkdtemp(prefix='kicad-'+args.action+'-',dir=parent))
        print('输出目录',out,flush=True)
        if args.action=='draft':
            return design.draft(sys.modules[__name__],cli,py,lib,args,out)
        job=design.read(args.spec)
        target=review.make_module(job,out/'Local.pretty')
        info=native(py,'--footprint',target)
        pads={a['number']:a for a in info['pads']}
        if len(pads)!=len(job['pads']):
            raise ValueError('回读的焊盘数量不符')
        for pin in job['pads']:
            pad=pads[pin['num']]
            if any(abs(a-b)>.00001 for a,b in zip(pad['center_mm']+pad['drill_mm']+pad['pad_mm'],pin['at_mm']+[pin['drill_mm']]*2+[pin['diameter_mm']]*2)):
                raise ValueError('回读尺寸不符合输入 '+pin['num'])
        (out/'measurements.json').write_text(json.dumps(info,indent=2))
        print('已回读核对焊盘中心、孔径和尺寸',target)
        return 0
    files=inputs(args.source)
    if args.action in ('board','move','fab') and 'pcb' not in files:
        raise ValueError('缺少 PCB 文件')
    if args.action=='board':
        if 'pcb' not in files or not py.exists():
            raise ValueError('需要 PCB 文件和应用内置 Python')
        print(json.dumps(native(py,files['pcb']),indent=2,ensure_ascii=False))
        return 0
    parent=args.out or next(iter(files.values())).parent/'outputs'
    parent=parent.expanduser().resolve()
    parent.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='kicad-'+args.action+'-',dir=parent))
    print('输出目录',out,flush=True)
    if args.action in ('cost','review'):
        import review
        if export(cli,files,out,['netlist'],None):
            return 2
        if args.action=='cost':
            return review.cost(out/'netlist.xml',args,out)
        return review.review(out/'netlist.xml',review.rules_for(files,args.rules),out)
    if args.action=='trace':
        return trace(cli,files,out,args)
    if args.action=='move':
        return move_copy(cli,py,files,out,args)
    if args.action=='fab':
        return fab(cli,py,files,out,args)
    if args.action=='check':
        return check(cli,files,out)
    return export(cli,files,out,args.formats,args.layers)

if __name__=='__main__':
    try:
        sys.exit(main())
    except (OSError,ValueError,RuntimeError,KeyError,IndexError,TypeError,AttributeError,StopIteration,ET.ParseError,zipfile.BadZipFile,sp.CalledProcessError) as exc:
        print(exc,file=sys.stderr)
        sys.exit(2)
