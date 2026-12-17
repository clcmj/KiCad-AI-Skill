"""Check saved schematic netlists against explicit design intent. No pricing network calls."""
import csv, re, math
from decimal import Decimal,InvalidOperation
from xml.etree import ElementTree as ET
from design import number,identifier,q,uid,read

def parse(path):
    doc=ET.parse(path)
    nets={}
    pins={}
    for net in doc.findall('./nets/net'):
        name=net.get('name').removeprefix('/')
        if name in nets:
            raise ValueError('网名归一化后不唯一 '+name)
        nets[name]=[]
        for n in net.findall('node'):
            ref=n.get('ref')+'.'+n.get('pin')
            if ref in pins:
                raise ValueError('同一引脚出现多次 '+ref)
            pins[ref]=name
            nets[name].append(ref)
    parts={c.get('ref'):c for c in doc.findall('./components/comp')}
    if not parts or not nets:
        raise ValueError('网表缺少元件或连接')
    return parts,nets,pins

def rules_for(files,path=None):
    sch=files['sch']
    spec=path or sch.parent/'input.json'
    if not spec.exists() and not path:
        return {}
    data=read(spec)
    if not path and data.get('name')!=sch.stem:
        return {}
    if 'parts' not in data:
        return data.get('rules',data)
    rules=data.get('rules',{}).copy()
    # Keep the input pin map as an independent baseline for later edits.
    expected={}
    nc=[]
    for part in data['parts']:
        for pin,net in part['pins'].items():
            endpoint=part['ref']+'.'+pin
            if net is None:
                nc.append(endpoint)
            else:
                expected.setdefault(net,[]).append(endpoint)
    for net,pins in rules.get('nets',{}).items():
        if net in expected and set(expected[net])!=set(pins):
            raise ValueError('原始引脚表和要求冲突 '+net)
        expected[net]=pins
    rules['nets']=expected
    rules['nc']=sorted(set(nc)|set(rules.get('nc',[])))
    return rules

def review(path,rules,out):
    parts,nets,pins=parse(path)
    unknown=set(rules)-{'nets','pullups','limits','voltages','nc'}
    if unknown:
        raise ValueError('不支持的校验项 '+str(unknown))
    failures=[]
    lines=[]
    def test(ok,msg):
        lines.append(('- 通过　' if ok else '- 待处理　')+msg)
        if not ok:
            failures.append(msg)
    for key,wanted in rules.get('nets',{}).items():
        if not isinstance(wanted,list) or not wanted:
            raise ValueError('需填写端点列表 '+key)
        got=nets.get(key,[])
        test(set(wanted)==set(got),f'{key}　要求 {", ".join(wanted)}，实际 {", ".join(got) or "未找到"}')
    for pin in rules.get('nc',[]):
        actual=pins.get(pin,'')
        test(actual.startswith('unconnected-') and len(nets[actual])==1,f'{pin} 应悬空，实际 {actual or "未找到"}')
    for r in rules.get('pullups',[]):
        ref=r['ref']
        val=parts[ref].findtext('value','') if ref in parts else ''
        endpoints={pins.get(ref+'.1'),pins.get(ref+'.2')}
        ok=(r['power']!=r['signal'] and endpoints=={r['power'],r['signal']} and val==r['value'])
        test(ok,f"{ref} 应以 {r['value']} 连接 {r['signal']} 与 {r['power']}，实际 {val}，{pins.get(ref+'.1')} 与 {pins.get(ref+'.2')}")
    for pin,(low,high) in rules.get('limits',{}).items():
        net=pins.get(pin)
        voltage=rules.get('voltages',{}).get(net)
        ok=voltage is not None and number(low,-1000,1000)<=number(voltage,-1000,1000)<=number(high,-1000,1000)
        test(ok,f'{pin} 允许 {low} 到 {high} V，{net} 声明为 {voltage if voltage is not None else "未知"} V')
    for ref,c in parts.items():
        if not c.findtext('footprint'):
            test(False,ref+' 未指定封装')
    for name,pts in nets.items():
        if len(pts)==1 and not name.startswith('unconnected-'):
            test(False,name+' 只连接了 '+pts[0]+'，需复核外接端或测试点')
    heading=['# 接线复核','',f'发现 {len(failures)} 项待处理。仅核对导出的网表和给定约束，电压来自输入，未做电路仿真或通电测量。','']
    if not rules:
        heading+=['没有指定电气约束，仅筛查缺封装和单端网络。','']
    (out/'接线复核.md').write_text('\n'.join(heading+lines+['','## 网表','']+[f'- {n}　{", ".join(v)}' for n,v in nets.items()]))
    print('接线复核',len(failures),'项待处理',out/'接线复核.md')
    for f in failures[:6]:
        print(f)
    return 4 if failures else 0

def safe(text):
    text=str(text)
    return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text

def cost(path,args,out):
    parts,_,_=parse(path)
    offers={}
    if args.prices:
        with args.prices.open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                value,fp=row['value'],row['footprint']
                try:
                    price=Decimal(row['unit_cny'])
                except InvalidOperation:
                    raise ValueError('无效报价 '+value)
                if not price.is_finite() or not 0<=price<=10000000:
                    raise ValueError('无效报价 '+value)
                offers.setdefault((value,fp),[]).append((price,row['part_no']))
    groups={}
    for ref,c in parts.items():
        if any(e.get('name','').lower() in ('dnp','exclude_from_bom','exclude_from_board') for e in c.findall('property')):
            continue
        key=(c.findtext('value',''),c.findtext('footprint',''))
        groups.setdefault(key,[]).append(ref)
    number(args.qty,1,1000000)
    total=Decimal(0)
    missing=0
    with (out/'元件估价.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['位号','值','封装','总数量','候选料号','单价下限_元','小计下限_元','状态'])
        for (value,fp),refs in groups.items():
            options=sorted(offers.get((value,fp),[])) if fp else []
            qty=len(refs)*args.qty
            price=sub=''
            if options:
                price=options[0][0]
                sub=price*qty
                total+=sub
            else:
                missing+=1
            writer.writerow([safe(','.join(refs)),safe(value),safe(fp),qty,safe(' | '.join(f'{m} @ {p}' for p,m in options)),price,sub,'待核规格' if options else '缺报价'])
    msg=f'{args.qty} 块板，已报价元件按最低候选价合计 {total:.2f} 元，缺报价 {missing} 组。仅按值与封装匹配，需核料号、功率、耐压、起订量及库存。未计制板、贴装与运费。'
    (out/'估价说明.md').write_text(msg+'\n')
    print(msg)
    return 4 if missing else 0

def jlc(csvfile,out):
    bom=[]
    cpl=[]
    seen=set()
    with csvfile.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            ref=row['Ref']
            if not ref or ref in seen or row['Side'] not in ('top','bottom'):
                raise ValueError('核对位号和层 '+ref)
            seen.add(ref)
            if not all(math.isfinite(float(row[k])) for k in ['PosX','PosY','Rot']):
                raise ValueError('坐标异常 '+ref)
            bom.append([safe(row['Val']),safe(ref),safe(row['Package']),''])
            cpl.append([safe(ref),row['PosX'],row['PosY'],row['Rot'],row['Side'].title()])
    if not seen:
        print('没有待贴装的 SMD 元件，跳过贴片表')
        return
    for filename,header,rows in [('BOM',['Comment','Designator','Footprint','LCSC Part #'],bom),('CPL',['Designator','Mid X','Mid Y','Rotation','Layer'],cpl)]:
        with (out/('JLC-'+filename+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
    print('贴片表草稿',len(seen),'个元件。仅包含贴片坐标清单内的元件，需核对料号、旋转、板面与坐标原点。')

def make_module(job,folder):
    if set(job)!={'name','body_mm','pads'}:
        raise ValueError('仅支持 name、body_mm、pads，不自动忽略其他机械要求')
    name=identifier(job['name'])
    pads=job['pads']
    if not 1<=len(pads)<=100:
        raise ValueError('请提供 1 到 100 个通孔')
    x,y,w,h=job['body_mm']
    for v in (x,y):
        number(v,-200,200)
    for v in (w,h):
        number(v,.1,200)
    left,top,right,bottom=x,y,x+w,y+h
    items=[f'(footprint {q(name)} (version 20240108) (generator "kicad-skill") (layer "F.Cu") (attr through_hole)']
    done=[]
    for pad in pads:
        if set(pad)!={'num','at_mm','drill_mm','diameter_mm'}:
            raise ValueError('只支持指定编号、坐标、圆孔直径与焊盘直径')
        n=identifier(pad['num'])
        a,b=pad['at_mm']
        for v in (a,b):
            number(v,-200,200)
        d=number(pad['drill_mm'],.2,10)
        size=number(pad['diameter_mm'],d+.3,20)
        for prev,px,py,ps in done:
            if n==prev or math.hypot(px-a,py-b)<(size+ps)/2+.2:
                raise ValueError('孔号重复或焊盘间距过小 '+n)
        for prev,px,py,ps in done:
            if '1' in (n,prev):
                rect,disc=(size,ps) if n=='1' else (ps,size)
                if math.hypot(max(0,abs(px-a)-rect/2),max(0,abs(py-b)-rect/2))<disc/2+.2:
                    raise ValueError('方焊盘与圆焊盘间距过小 '+n)
        done.append((n,a,b,size))
        shape='rect' if n=='1' else 'circle'
        left,top,right,bottom=min(left,a-size/2),min(top,b-size/2),max(right,a+size/2),max(bottom,b+size/2)
        items.append(f'(pad {q(n)} thru_hole {shape} (at {a} {b}) (size {size} {size}) (drill {d}) (layers "*.Cu" "*.Mask"))')
    for layer,a,b,c,d in [('F.Fab',x,y,x+w,y+h),('F.CrtYd',left-.5,top-.5,right+.5,bottom+.5)]:
        items.append(f'(fp_rect (start {a:.5f} {b:.5f}) (end {c:.5f} {d:.5f}) (stroke (width 0.05) (type default)) (fill none) (layer "{layer}"))')
    items.append(f'(fp_text reference "REF**" (at {(left+right)/2} {top-1.6}) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))')
    items.append(f'(fp_text value {q(name)} (at {(left+right)/2} {bottom+1.6}) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15)))))')
    folder.mkdir(exist_ok=True)
    target=folder/(name+'.kicad_mod')
    with target.open('x') as f:
        f.write('\n'.join(items))
    return target
