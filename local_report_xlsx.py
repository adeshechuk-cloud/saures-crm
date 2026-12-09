"""Minimal dependency-free XLSX writer for the fixed, scoped sales report.
All text is inline string (never a formula); money stored as exact decimal rubles.
"""
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape
import re

MIME='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG='http://schemas.openxmlformats.org/package/2006/relationships'
CT='http://schemas.openxmlformats.org/package/2006/content-types'

def clean(x):
    return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '\ufffd', str(x)))

def rubles(x):
    # Excel's precision is 15 significant decimal digits; fail rather than silently round.
    if type(x) is not int or abs(x)>999999999999999:raise ValueError('Сумма превышает точность Excel')
    sign='-' if x<0 else '';x=abs(x)
    return sign+str(x//100)+'.'+str(x%100).zfill(2)

def sheet(rows, monetary=(), widths=()):
    parts=[f'<worksheet xmlns="{NS}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>']
    if widths:parts.append('<cols>'+''.join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i,w in enumerate(widths,1))+'</cols>')
    parts.append('<sheetData>')
    for i,rs in enumerate(rows,1):
        parts.append(f'<row r="{i}">')
        for j,x in enumerate(rs):
            ref=chr(65+j)+str(i)
            if i>1 and j in monetary:parts.append(f'<c r="{ref}" s="2"><v>{rubles(x)}</v></c>')
            elif i>1 and type(x) is int:
                if abs(x)>999999999999999:raise ValueError('Число превышает точность Excel')
                parts.append(f'<c r="{ref}"><v>{x}</v></c>')
            else:parts.append(f'<c r="{ref}" t="inlineStr" s="{1 if i==1 else 0}"><is><t xml:space="preserve">{clean(x)}</t></is></c>')
        parts.append('</row>')
    return ''.join(parts)+'</sheetData></worksheet>'

def build(d):
    specs=[('Период',[['Параметр','Значение'],['Начало UTC',d['period']['from']],['Конец UTC',d['period']['to']],['Область','Мои записи' if d['scope']=='own' else 'Все сотрудники'],['Методика',d['basis']]],(),(24,110)),('Заказы',[['Источник','Количество','Сумма, ₽','Доставка, ₽']]+[[x[k] for k in ('source','count','amount','delivery')] for x in d['orders']],(2,3),(30,16,24,24)),('Сделки',[['Направление','Стадия','Количество','Сумма, ₽']]+[[x[k] for k in ('pipeline','stage','count','amount')] for x in d['deals']],(3,),(24,30,16,24)),('Проекты',[['Направление','Стадия','Количество','План объектов']]+[[x[k] for k in ('direction','stage','count','sites')] for x in d['projects']],(),(24,30,16,20))]
    content=f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'+''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1,5))+'</Types>'
    rootrels=f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    wb=f'<workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>'+''.join(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i,(name,*_) in enumerate(specs,1))+'</sheets></workbook>'
    rels=f'<Relationships xmlns="{PKG}">'+''.join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1,5))+f'<Relationship Id="rId5" Type="{REL}/styles" Target="styles.xml"/></Relationships>'
    styles=f'''<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF0066BF"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    out=BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as z:
        for name,value in [('[Content_Types].xml',content),('_rels/.rels',rootrels),('xl/workbook.xml',wb),('xl/_rels/workbook.xml.rels',rels),('xl/styles.xml',styles)]:z.writestr(name,value)
        for i,(_,rows,money,widths) in enumerate(specs,1):z.writestr(f'xl/worksheets/sheet{i}.xml',sheet(rows,money,widths))
    return out.getvalue()
