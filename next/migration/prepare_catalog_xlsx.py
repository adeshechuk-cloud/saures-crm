"""Bounded local XLSX catalog review conversion. No Excel engine, network or CRM.

Explicit sheet, rows, exact headers, units and target column bindings are
required. Output is always R25 real_preflight JSON, never synthetic apply.
Write only to an explicitly chosen NEW private review file; stdout is redacted.
"""
import argparse
from datetime import date
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import xml.etree.ElementTree as ET
import zipfile

MAX_ARCHIVE = 16 * 1024 * 1024
MAX_ENTRY = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_ENTRIES = 128
MAX_RATIO = 300
MAX_MAPPING = 128 * 1024
MAX_ROWS, MAX_PRICE_COLUMNS, MAX_PRICE_CELLS = 500, 50, 5000
MAX_SHEET_CELLS = 100000
MAX_XML_ELEMENTS, MAX_XML_DEPTH = 300000, 64
MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
SHA = re.compile(r'[0-9a-f]{64}\Z')
ID = re.compile(r'[1-9][0-9]{0,18}\Z')
PRICE = re.compile(r'(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?\Z')
NUMERIC = re.compile(r'[0-9]{1,50}(\.[0-9]{1,50})?([eE][+-]?[0-9]{1,2})?\Z')
CELL = re.compile(r'([A-Z]{1,3})([1-9][0-9]{0,6})\Z')


class ReviewError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ReviewError(message)


def exact(value, keys, label):
    require(isinstance(value, dict) and set(value) == set(keys),
            label + ': invalid fields')
    return value


def text(value, maximum, empty=False):
    require(isinstance(value,str)
            and (empty or bool(value.strip()))
            and not any(ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in value),
            'Invalid bounded source text')
    require(len(value.encode('utf-16-le'))//2<=maximum,'Invalid bounded source text')
    return value


def big_id(value, revision=False):
    require(isinstance(value,str) and ID.fullmatch(value) and
            int(value) <= (2**63-2 if revision else 2**63-1),
            'Invalid column identifier or revision')
    return value


def day(value):
    require(isinstance(value,str) and bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}',value)),
            'Invalid source date')
    try:
        require(date.fromisoformat(value).isoformat()==value,'Invalid source date')
    except ValueError:
        raise ReviewError('Invalid source date') from None
    return value


def row_number(value):
    require(type(value) is int and 1<=value<=1048576,'Invalid row range')
    return value


def unique_pairs(items):
    result={}
    for key,value in items:
        require(key not in result,'Duplicate JSON key')
        result[key]=value
    return result


def reject_number(_):
    raise ReviewError('Unsupported JSON number')


def bounded_int(value):
    require(len(value)<=10,'Mapping integer too long')
    return int(value)


def validate_mapping(mapping):
    exact(mapping,('mode','workbook_sha256','sheet','header_row','first_data_row','last_data_row',
                   'sku_header','name_header','category_header','source_label','effective_date',
                   'price_unit','declared_currency','declared_vat_mode','declared_vat_rate','prices'),'mapping')
    require(mapping['mode']=='offline_xlsx_review','Review-only mode required')
    require(isinstance(mapping['workbook_sha256'],str) and SHA.fullmatch(mapping['workbook_sha256']),
            'Workbook hash required')
    text(mapping['sheet'],31); text(mapping['source_label'],200); day(mapping['effective_date'])
    require(mapping['price_unit']=='major_currency_units','Explicit major-unit prices required')
    require(isinstance(mapping['declared_currency'],str) and re.fullmatch(r'[A-Z]{3}',mapping['declared_currency']),
            'Declared currency required')
    vat,rate=mapping['declared_vat_mode'],mapping['declared_vat_rate']
    require(vat in ('included','excluded','none','unknown'),'Invalid declared VAT')
    if rate is not None:
        require(vat in ('included','excluded') and isinstance(rate,str) and
                re.fullmatch(r'(0|[1-9][0-9]{0,2})(\.[0-9]{1,2})?',rate)
                and Decimal(rate)<=100,'Invalid declared VAT rate')
    header,first,last=(row_number(mapping[k]) for k in ('header_row','first_data_row','last_data_row'))
    require(header<first<=last and last-first+1<=MAX_ROWS,'Invalid bounded data range')
    names=[text(mapping['sku_header'],200),text(mapping['name_header'],200)]
    if mapping['category_header'] is not None:
        names.append(text(mapping['category_header'],200))
    prices=mapping['prices']
    require(isinstance(prices,list) and 1<=len(prices)<=MAX_PRICE_COLUMNS and
            len(prices)*(last-first+1)<=MAX_PRICE_CELLS,'Invalid bounded price mapping')
    ids=[]
    for p in prices:
        exact(p,('source_column','column_id','column_revision'),'price mapping')
        names.append(text(p['source_column'],200))
        ids.append(big_id(p['column_id']))
        big_id(p['column_revision'],True)
    require(len(set(names))==len(names) and len(set(ids))==len(ids),'Duplicate mapped header or column')
    return names


def q(ns,name):
    return '{'+ns+'}'+name


def load_xml(archive, name):
    with archive.open(name) as f:
        raw=f.read(MAX_ENTRY+1)
    require(len(raw)<=MAX_ENTRY and len(raw)==archive.getinfo(name).file_size,'XML size mismatch')
    xml=raw.decode('utf-8-sig')
    require('\x00' not in xml and '<!DOCTYPE' not in xml.upper() and '<!ENTITY' not in xml.upper(),
            'Unsafe XML declaration')
    decl=re.match(r'^\s*<\?xml[^?]*encoding\s*=\s*[\'"]([^\'"]+)',xml,re.I)
    require(not decl or decl.group(1).lower() in ('utf-8','utf8'),'Only UTF-8 XML is supported')
    root=None;count=depth=0
    for event,element in ET.iterparse(io.StringIO(xml),events=('start','end')):
        if event=='start':
            count+=1;depth+=1
            require(count<=MAX_XML_ELEMENTS and depth<=MAX_XML_DEPTH,'XML structure limit exceeded')
            if root is None:
                root=element
        else:
            depth-=1
    require(root is not None and depth==0,'Malformed XML structure')
    return root


def validate_zip(archive):
    entries=archive.infolist()
    require(1<=len(entries)<=MAX_ENTRIES,'Archive entry limit exceeded')
    seen=set();total=0
    for info in entries:
        name=info.filename
        parts=PurePosixPath(name).parts
        require(bool(name) and not name.startswith('/') and '\\' not in name and ':' not in name
                and not any(ord(c)<32 for c in name) and '..' not in parts
                and all(part not in ('','.','..') for part in name.rstrip('/').split('/'))
                and name.lower() not in seen,'Unsafe or duplicate archive path')
        seen.add(name.lower())
        require(not stat.S_ISLNK((info.external_attr>>16)&0xFFFF)
                and not (info.flag_bits&1)
                and info.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED),
                'Unsupported archive entry')
        total+=info.file_size
        require(info.file_size<=MAX_ENTRY and total<=MAX_TOTAL and
                info.file_size<=max(1,info.compress_size)*MAX_RATIO,'Archive expansion limit exceeded')
        lower=name.lower()
        require(not lower.startswith(('xl/externallinks/','xl/macrosheets/','xl/embeddings/'))
                and not lower.endswith('vbaproject.bin'),'External links or executable workbook parts unsupported')


def shared_text(element):
    children=list(element)
    if not children:
        return ''
    if len(children)==1 and children[0].tag==q(MAIN,'t'):
        require(not list(children[0]),'Malformed source text')
        return children[0].text or ''
    require(all(c.tag==q(MAIN,'r') for c in children),'Unsupported rich text')
    result=[]
    for run in children:
        require(all(c.tag in (q(MAIN,'rPr'),q(MAIN,'t')) for c in run),'Unsupported rich text run')
        target=run.findall(q(MAIN,'t'))
        require(len(target)==1 and not list(target[0]),'Invalid rich text run')
        result.append(target[0].text or '')
    return ''.join(result)


def coordinate(value):
    match=CELL.fullmatch(value) if isinstance(value,str) else None
    require(match,'Invalid cell coordinate')
    col=0
    for letter in match.group(1):
        col=col*26+ord(letter)-64
    row=int(match.group(2))
    require(col<=16384 and row<=1048576,'Cell outside XLSX bounds')
    return row,col


def cell_value(cell, shared):
    if cell is None:
        return None
    require(cell.find(q(MAIN,'f')) is None,'Formulas are unsupported in selected range')
    kind=cell.get('t','n')
    values,inline=cell.findall(q(MAIN,'v')),cell.findall(q(MAIN,'is'))
    require(len(values)<=1 and len(inline)<=1 and all(c.tag in (q(MAIN,'v'),q(MAIN,'is')) for c in cell)
            and (not values or not list(values[0])),'Malformed selected cell')
    value=values[0] if values else None
    if kind=='inlineStr':
        node=inline[0] if inline else None
        require(node is not None and value is None,'Malformed inline string')
        return 'text',shared_text(node)
    require(not inline,'Malformed non-inline cell')
    raw=value.text if value is not None else None
    if raw is None:
        require(kind in ('n','str'),'Unsupported blank cell type')
        return None
    if kind=='s':
        require(re.fullmatch(r'(0|[1-9][0-9]{0,5})',raw) and int(raw)<len(shared),
                'Invalid shared string index')
        return 'text',shared[int(raw)]
    if kind in ('n','str'):
        return ('number' if kind=='n' else 'text'),raw
    raise ReviewError('Unsupported selected cell type')


def cell_text(cell, shared, maximum, empty=False):
    value=cell_value(cell,shared)
    if value is None:
        require(empty,'Required source text missing')
        return ''
    require(value[0]=='text','Source text must be explicitly stored as text')
    return text(value[1],maximum,empty)


def cell_price(cell, shared):
    value=cell_value(cell,shared)
    if value is None or value==('text',''):
        return None
    kind,raw=value
    if kind=='number':
        require(len(raw)<=100 and NUMERIC.fullmatch(raw),'Invalid numeric price')
        number=Decimal(raw)
        require(number.is_finite() and number>=0 and abs(number.as_tuple().exponent)<=60
                and number.adjusted()<12,'Numeric price outside exact range')
        raw=format(number,'f')
    require(PRICE.fullmatch(raw),'Price outside exact preflight decimal contract')
    return raw


def worksheet(archive,name):
    workbook=load_xml(archive,'xl/workbook.xml')
    require(workbook.tag==q(MAIN,'workbook'),'Unsupported workbook XML')
    sheets=workbook.find(q(MAIN,'sheets'))
    require(sheets is not None,'Missing sheets')
    matched=[s for s in sheets if s.tag==q(MAIN,'sheet') and s.get('name')==name]
    require(len(matched)==1 and matched[0].get('state','visible')=='visible',
            'Missing or hidden exact worksheet')
    rid=matched[0].get(q(REL,'id'))
    require(bool(rid),'Missing worksheet relationship')
    rels=load_xml(archive,'xl/_rels/workbook.xml.rels')
    require(rels.tag==q(PKG,'Relationships'),'Unsupported relationship XML')
    require(all(x.get('TargetMode','Internal')=='Internal' for x in rels),
            'External workbook relationship unsupported')
    matches=[x for x in rels if x.tag==q(PKG,'Relationship') and x.get('Id')==rid]
    require(len(matches)==1 and matches[0].get('Type')==REL+'/worksheet','Invalid sheet relationship')
    target=matches[0].get('Target','')
    if target.startswith('/xl/'):
        target=target[1:]
    else:
        target='xl/'+target
    require(re.fullmatch(r'xl/worksheets/[A-Za-z0-9_.-]+\.xml',target),
            'Unsafe worksheet target')
    sheet=load_xml(archive,target)
    require(sheet.tag==q(MAIN,'worksheet'),'Unsupported worksheet XML')
    shared=[]
    if 'xl/sharedStrings.xml' in archive.namelist():
        root=load_xml(archive,'xl/sharedStrings.xml')
        require(root.tag==q(MAIN,'sst'),'Unsupported shared strings')
        entries=root.findall(q(MAIN,'si'))
        require(len(entries)<=MAX_SHEET_CELLS,'Shared string limit exceeded')
        shared=[shared_text(s) for s in entries]
    return sheet,shared


def extract(sheet,shared,mapping,mapped_headers):
    header,first,last=(mapping[k] for k in ('header_row','first_data_row','last_data_row'))
    data=sheet.find(q(MAIN,'sheetData'))
    require(data is not None,'Missing worksheet data')
    selected={};seen=set();count=0
    for row in data:
        require(row.tag==q(MAIN,'row') and row.get('r','').isdigit(),'Malformed worksheet row')
        n=row_number(int(row.get('r')))
        require(n not in seen,'Duplicate worksheet row')
        seen.add(n)
        relevant=n==header or first<=n<=last
        if relevant:
            require(row.get('hidden','0') not in ('1','true'),'Hidden source row unsupported')
        cells={}
        for cell in row:
            if cell.tag!=q(MAIN,'c'):
                continue
            count+=1
            require(count<=MAX_SHEET_CELLS,'Worksheet cell limit exceeded')
            r,c=coordinate(cell.get('r'))
            require(r==n and c not in cells,'Duplicate or inconsistent cell')
            cells[c]=cell
            if relevant:
                require(cell.find(q(MAIN,'f')) is None,'Formulas are unsupported in selected range')
        if relevant:
            selected[n]=cells
    require(header in selected and all(n in selected for n in range(first,last+1)),
            'Missing explicit source row')
    header_cells=selected[header];found={}
    for col,cell in header_cells.items():
        value=cell_value(cell,shared)
        if value is not None and value[0]=='text' and value[1] in mapped_headers:
            require(value[1] not in found,'Ambiguous exact header')
            found[value[1]]=col
    require(set(found)==set(mapped_headers),'Exact mapped header missing')
    mapped_cols=set(found.values())
    cols=sheet.find(q(MAIN,'cols'))
    if cols is not None:
        for col in cols:
            if col.get('hidden','0') in ('1','true'):
                require(col.get('min','').isdigit() and col.get('max','').isdigit(),'Malformed hidden column')
                require(not any(int(col.get('min'))<=c<=int(col.get('max')) for c in mapped_cols),
                        'Hidden mapped column unsupported')
    merges=sheet.find(q(MAIN,'mergeCells'))
    if merges is not None:
        for merge in merges:
            parts=merge.get('ref','').split(':')
            require(len(parts)==2,'Malformed merged range')
            r1,c1=coordinate(parts[0]);r2,c2=coordinate(parts[1])
            require(r1<=r2 and c1<=c2,'Malformed merged range')
            require(not (any(c1<=c<=c2 for c in mapped_cols) and
                         (r1<=header<=r2 or max(r1,first)<=min(r2,last))),
                    'Merged mapped range unsupported')
    rows=[];skus=set()
    for n in range(first,last+1):
        cells=selected[n]
        sku=cell_text(cells.get(found[mapping['sku_header']]),shared,100)
        require(sku==sku.strip() and sku.casefold() not in skus,'Duplicate or whitespace SKU')
        skus.add(sku.casefold())
        name=cell_text(cells.get(found[mapping['name_header']]),shared,800)
        category='' if mapping['category_header'] is None else cell_text(
            cells.get(found[mapping['category_header']]),shared,250,True)
        prices=[cell_price(cells.get(found[p['source_column']]),shared) for p in mapping['prices']]
        rows.append({'sku':sku,'name':name,'category':category,'prices':prices})
    return rows


def convert(workbook_bytes,mapping):
    require(isinstance(workbook_bytes,bytes) and len(workbook_bytes)<=MAX_ARCHIVE,'Workbook size limit exceeded')
    headers=validate_mapping(mapping)
    workbook_hash=hashlib.sha256(workbook_bytes).hexdigest()
    require(workbook_hash==mapping['workbook_sha256'],'Workbook hash mismatch')
    with zipfile.ZipFile(io.BytesIO(workbook_bytes)) as archive:
        validate_zip(archive)
        sheet,shared=worksheet(archive,mapping['sheet'])
        rows=extract(sheet,shared,mapping,headers)
    source={'source_mode':'real_preflight','source_label':mapping['source_label'],
            'effective_date':mapping['effective_date'],'columns':mapping['prices'],'rows':rows}
    blank=sum(v is None for r in rows for v in r['prices'])
    digest=hashlib.sha256(json.dumps(mapping,ensure_ascii=False,sort_keys=True,
                                    separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()
    return {'mode':'offline_xlsx_review','source_sha256':workbook_hash,'mapping_sha256':digest,
            'source':source,'rows':len(rows),'price_columns':len(mapping['prices']),
            'blank_price_cells':blank,'nonblank_price_cells':len(rows)*len(mapping['prices'])-blank,
            'declared_currency':mapping['declared_currency'],'declared_vat_mode':mapping['declared_vat_mode'],
            'declared_vat_rate':mapping['declared_vat_rate'],'price_unit':mapping['price_unit'],
            'legacy_stock_status':'not_mapped','legacy_dealer_status':'not_mapped',
            'target_columns_verified':False,'source_authority_verified':False,
            'safe_to_import':False,'database_writes':0,'network':False}


def read_bounded(path,limit):
    with Path(path).open('rb') as f:
        value=f.read(limit+1)
    require(len(value)<=limit,'Input size limit exceeded')
    return value


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook',type=Path);parser.add_argument('mapping',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        require(args.workbook.suffix.lower()=='.xlsx' and args.output.suffix.lower()=='.json',
                'XLSX input and new JSON output required')
        mapping=json.loads(read_bounded(args.mapping,MAX_MAPPING).decode('utf-8'),
                           object_pairs_hook=unique_pairs,parse_float=reject_number,
                           parse_constant=reject_number,parse_int=bounded_int)
        report=convert(read_bounded(args.workbook,MAX_ARCHIVE),mapping)
        payload=json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False).encode('utf-8')
        # Exclusive destination; never overwrite source, mapping or prior review.
        with args.output.open('xb') as f:
            f.write(payload)
        redacted={k:v for k,v in report.items() if k not in ('source','declared_currency','declared_vat_mode','declared_vat_rate')}
        print(json.dumps({**redacted,'output_sha256':hashlib.sha256(payload).hexdigest()},ensure_ascii=False))
        return 0
    except (OSError,ValueError,TypeError,KeyError,RecursionError,ET.ParseError,zipfile.BadZipFile) as error:
        print('BLOCKED: '+(str(error) if isinstance(error,ReviewError) else 'Invalid or unsupported input'),file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main())
