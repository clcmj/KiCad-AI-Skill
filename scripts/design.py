"""New, isolated KiCad 10 single-sheet drafts from explicit pin maps."""
import json, math, re, uuid
from pathlib import Path
from xml.etree import ElementTree as ET

def uid():
    return str(uuid.uuid4())

def q(value):
    if not isinstance(value,str) or any(ord(c)<32 for c in value):
        raise ValueError('文本字段须为单行字符串')
    return json.dumps(value,ensure_ascii=False)

def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_+.-]+',value) or value in ('.','..'):
        raise ValueError('请给出不含路径的名称 '+str(value))
    return value

def number(x,low,high):
    if type(x) not in (int,float) or not math.isfinite(x) or not low<=x<=high:
        raise ValueError(f'数值 {x} 超出适用范围 {low} 到 {high}')
    return x

def read(path):
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d:
                raise ValueError('JSON 键重复 '+k)
            d[k]=v
        return d
    return json.loads(Path(path).read_text(encoding='utf-8-sig'),object_pairs_hook=unique)

def expr(text,i):
    depth=0
    for match in re.finditer(r'"(?:\\.|[^"\\])*"|[()]',text[i:]):
        if match[0]=='(':
            depth+=1
        if match[0]==')':
            depth-=1
            if depth==0:
                return text[i:i+match.end()]
    raise ValueError('未读到完整的 KiCad 表达式')

def symbol(lib,key):
    group,name=map(identifier,key.split(':'))
    raw=(lib/(group+'.kicad_sym')).read_text()
    start=raw.find('(symbol "'+name+'"')
    if start<0:
        raise ValueError('标准库未找到符号 '+key)
    body=expr(raw,start)
    if '(extends ' in body or re.search(r'\(symbol "[^"]+_(?:[2-9]|\d{2,})_\d+"',body):
        raise ValueError('暂不展开继承或多单元符号 '+key)
    pins={}
    for m in re.finditer(r'\(pin\s+(\w+)\s+\w+\s+\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)',body):
        pin=expr(body,m.start())
        num=re.search(r'\(number\s+"([^"]+)"',pin)[1]
        if num in pins or ('(hide yes)' in pin and m[1]!='no_connect') or int(m[4]) not in (0,90,180,270):
            raise ValueError('暂不支持堆叠、隐藏或特殊方向的引脚 '+key)
        fn=re.search(r'\(name\s+"([^"]*)"',pin)
        pins[num]=dict(x=float(m[2]),y=float(m[3]),angle=int(m[4]),kind=m[1],fn=fn[1] if fn else '')
    if not pins:
        raise ValueError('未解析到引脚 '+key)
    return body.replace('"'+name+'"',q(key),1),pins

def schematic(spec,lib,base,template):
    name=base.name
    parts=spec['parts']
    if not 1<=len(parts)<=12:
        raise ValueError('单页模式支持 1 到 12 个小元件')
    root=uid()
    cache={}
    refs={}
    items=[]
    nets={}
    for i,part in enumerate(parts):
        ref=part['ref']
        if ref in refs or not re.fullmatch('[A-Z]+[1-9][0-9]*',ref):
            raise ValueError('位号重复或格式错误 '+ref)
        refs[ref]=uid()
        key=part['symbol']
        if key not in cache:
            cache[key]=symbol(lib,key)
        pins=cache[key][1]
        if set(part['pins'])!=set(pins):
            raise ValueError(f'{ref} 需要明确每个引脚，真正悬空写 null。库引脚 {list(pins)}')
        x,y=40.64+68.58*(i%4),35.56+55.88*(i//4)
        if any(abs(p['x'])>17 or abs(p['y'])>14 for p in pins.values()):
            raise ValueError('符号超出小器件排版范围 '+ref)
        fp=part['footprint']
        a,b=map(identifier,fp.split(':'))
        items.append(f'(symbol (lib_id {q(key)}) (at {x:g} {y:g} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "{refs[ref]}")')
        for j,(k,val) in enumerate([('Reference',ref),('Value',part['value']),('Footprint',fp)]):
            hidden='(hide yes)' if j==2 else ''
            items.append(f'(property "{k}" {q(val)} (at {x:g} {y-23+2.8*j:g} 0) (effects (font (size 1.27 1.27)) {hidden}))')
        items.extend(f'(pin {q(n)} (uuid "{uid()}"))' for n in pins)
        items.append(f'(instances (project {q(name)} (path "/{root}" (reference "{ref}") (unit 1)))))')
        for n,p in pins.items():
            net=part['pins'][n]
            px,py=x+p['x'],y-p['y']
            if net is None:
                items.append(f'(no_connect (at {px:g} {py:g}) (uuid "{uid()}"))')
                continue
            if not re.fullmatch('[A-Za-z0-9_+.-]{1,15}',net) or p['kind']=='no_connect':
                raise ValueError('网络名或 NC 脚不符合要求 '+ref+'.'+n)
            nets.setdefault(net,[]).append(ref+'.'+n)
            dx,dy={0:(-1,0),90:(0,1),180:(1,0),270:(0,-1)}[p['angle']]
            ex,ey=px+dx*5.08,py+dy*5.08
            items.append(f'(wire (pts (xy {px:g} {py:g}) (xy {ex:g} {ey:g})) (stroke (width 0) (type default)) (uuid "{uid()}"))')
            align='right' if dx<0 else 'left'
            items.append(f'(label {q(net)} (at {ex:g} {ey:g} 0) (effects (font (size 1.27 1.27)) (justify {align} bottom)) (uuid "{uid()}"))')
    for i,net in enumerate(spec.get('external_power',[])):
        if net not in nets or i>3:
            raise ValueError('需确认外部供电网络，最多四个')
        key='power:PWR_FLAG'
        if key not in cache:
            cache[key]=symbol(lib,key)
        ref=f'#FLG0{i+1}'
        x=33.02+i*48.26
        items.append(f'(symbol (lib_id "power:PWR_FLAG") (at {x:g} 173.99 0) (unit 1) (in_bom no) (on_board no) (dnp no) (uuid "{uid()}") (property "Reference" "{ref}" (at {x:g} 170 0) (effects (font (size 1.27 1.27)) (hide yes))) (property "Value" "PWR_FLAG" (at {x:g} 168 0) (effects (font (size 1.27 1.27)))) (pin "1" (uuid "{uid()}")) (instances (project "{name}" (path "/{root}" (reference "{ref}") (unit 1)))))')
        items.append(f'(label {q(net)} (at {x:g} 173.99 0) (effects (font (size 1.27 1.27)) (justify left bottom)) (uuid "{uid()}"))')
    libs='\n'.join(x[0] for x in cache.values())
    text=f'(kicad_sch (version 20250114) (generator "kicad-skill") (uuid "{root}") (paper "A4") (lib_symbols {libs})\n'+'\n'.join(items)+'\n(sheet_instances (path "/" (page "1"))))'
    base.with_suffix('.kicad_sch').write_text(text)
    prj=read(next((template/'EuroCard160mmX100mm').glob('*.kicad_pro')))
    prj['sheets']=[[root,'Root']]
    prj['meta']['filename']=name+'.kicad_pro'
    dr=prj['board']['design_settings']
    dr['rules'].update(min_clearance=spec['clearance_mm'],min_copper_edge_clearance=0.5,min_silk_clearance=0.1,min_track_width=0.2)
    for k in ('drc_exclusions','drc_exclusions_legacy'):
        dr.pop(k,None)
    prj['erc'].pop('erc_exclusions',None)
    prj['net_settings']['classes'][0].update(clearance=spec['clearance_mm'],track_width=spec['track_mm'])
    base.with_suffix('.kicad_pro').write_text(json.dumps(prj,indent=2))
    return root,refs,cache

def readback(path,spec,cache):
    nets={}
    for net in ET.parse(path).findall('./nets/net'):
        for n in net.findall('node'):
            ident=n.get('ref')+'.'+n.get('pin')
            if ident in nets:
                raise ValueError('同一引脚出现多个网络 '+ident)
            nets[ident]=net.get('name')
    for part in spec['parts']:
        part['contacts']={}
        for pin,expected in part['pins'].items():
            ident=part['ref']+'.'+pin
            name=nets.get(ident)
            if (expected and name!='/'+expected) or (not expected and (not name or not name.startswith('unconnected-'))):
                raise ValueError(f'回读原理图不符 {ident} 预期 {expected} 实际 {name}')
            part['contacts'][pin]=dict(cache[part['symbol']][1][pin],net=name)

def draft(k,cli,py,lib,args,out):
    spec=read(args.spec)
    unknown=set(spec)-{'name','parts','board_mm','track_mm','clearance_mm','external_power','rules','modules'}
    if unknown:
        raise ValueError('以下约束无法自动处理，先逐项核实 '+str(unknown))
    name=identifier(spec['name'])
    if '.' in name or name.startswith('-'):
        raise ValueError('工程名只用字母、数字、下划线或连接号')
    base=out/name
    if args.stage=='sch':
        # No board geometry is generated. KiCad project defaults only.
        spec.setdefault('board_mm',[10,10])
        spec.setdefault('track_mm',.25)
        spec.setdefault('clearance_mm',.2)
    w,h=spec['board_mm']
    for v in (w,h):
        number(v,10,100)
    number(spec['track_mm'],.2,1)
    number(spec['clearance_mm'],.2,1)
    for part in spec['parts']:
        unknown=set(part)-{'ref','symbol','value','footprint','at_mm','pins'}
        if unknown:
            raise ValueError('此布局器不支持的器件属性 '+str(unknown))
        if 'at_mm' in part and args.stage!='sch':
            x,y=part['at_mm']
            number(x,0,w)
            number(y,0,h)
    (out/'input.json').write_text(json.dumps(read(args.spec),ensure_ascii=False,indent=2))
    if spec.get('modules'):
        from review import make_module
        for mod in spec['modules']:
            make_module(mod,out/'Local.pretty')
        (out/'fp-lib-table').write_text('(fp_lib_table (version 7) (lib (name "Local")(type "KiCad")(uri "${KIPRJMOD}/Local.pretty")(options "")(descr "")))')
    root,refs,cache=schematic(spec,lib('symbol'),base,cli.parent.parent/'SharedSupport/template')
    files={'sch':base.with_suffix('.kicad_sch')}
    if k.export(cli,files,out,['netlist'],None):
        raise ValueError('原理图无法回读')
    readback(out/'netlist.xml',spec,cache)
    print('全部引脚已与原理图网表核对')
    if args.stage!='sch':
        for part in spec['parts']:
            part['uuid']=refs[part['ref']]
        spec.update(root=root,route=args.stage=='route')
        job=out/'placement-input.json'
        job.write_text(json.dumps(spec))
        pcb=base.with_suffix('.kicad_pcb')
        result=k.sp.run([py,'-B',k.HERE/'layout.py',job,lib('footprint'),pcb],text=True,capture_output=True)
        if result.returncode:
            raise ValueError('布局失败，保留已生成的原理图。'+result.stderr.strip().splitlines()[-1])
        info=json.loads(result.stdout)
        print('布局与布线结果',info)
        (out/'placement.json').write_text(json.dumps(info,indent=2))
        files['pcb']=pcb
    status=k.check(cli,files,out)
    if 'pcb' in files and info['unrouted'] and not status:
        status=4
    from review import review,rules_for
    issues=review(out/'netlist.xml',rules_for(files),out)
    status=status or issues
    print('工程草稿',base.with_suffix('.kicad_pro'),'请核实尺寸、极性、供电和走线。')
    return status
