import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import escape
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'migration'))
import prepare_catalog_xlsx as p


def inline(ref,value):
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'


def numeric(ref,value):
    return f'<c r="{ref}"><v>{value}</v></c>'


def sheet_xml():
    headers=''.join(inline(c+'2',v) for c,v in zip('ABCDE',
        ['SKU','Name','Category','Price A','Price B']))
    first='<c r="A3" t="s"><v>0</v></c>'+inline('B3',' DEMO-Item 1 ')+numeric('D3','42.120000')
    second=inline('A4','DEMO-SKU-002')+inline('B4','DEMO-Item 2')+inline('C4','DEMO-Category')+numeric('D4','1.2E+2')+inline('E4','0')
    return f'<worksheet xmlns="{p.MAIN}"><sheetData><row r="2">{headers}</row><row r="3">{first}</row><row r="4">{second}</row></sheetData></worksheet>'


def workbook(sheet=None,extra=None,target_mode='Internal'):
    sheet=sheet if sheet is not None else sheet_xml()
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{p.MAIN}" xmlns:r="{p.REL}"><sheets><sheet name="DEMO-Sheet" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{p.PKG}"><Relationship Id="rId1" Type="{p.REL}/worksheet" Target="worksheets/sheet1.xml" TargetMode="{target_mode}"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml',sheet)
        z.writestr('xl/sharedStrings.xml',f'<sst xmlns="{p.MAIN}"><si><t>DEMO-SKU-001</t></si></sst>')
        for name,value in (extra or {}).items():
            z.writestr(name,value)
    return buf.getvalue()


def mapping(raw):
    return {'mode':'offline_xlsx_review','workbook_sha256':hashlib.sha256(raw).hexdigest(),
            'sheet':'DEMO-Sheet','header_row':2,'first_data_row':3,'last_data_row':4,
            'sku_header':'SKU','name_header':'Name','category_header':'Category',
            'source_label':'DEMO-Review','effective_date':'2026-01-01',
            'price_unit':'major_currency_units','declared_currency':'RUB',
            'declared_vat_mode':'included','declared_vat_rate':'22',
            'prices':[{'source_column':'Price A','column_id':'1','column_revision':'2'},
                      {'source_column':'Price B','column_id':'3','column_revision':'1'}]}


class PrepareCatalogXlsxTest(unittest.TestCase):
    def test_exact_review_source_roundtrip_null_and_zero_without_legacy_values(self):
        raw=workbook();report=p.convert(raw,mapping(raw));source=report['source']
        self.assertEqual(set(source),{'source_mode','source_label','effective_date','columns','rows'})
        self.assertEqual(source['source_mode'],'real_preflight')
        self.assertEqual(source['rows'][0],{'sku':'DEMO-SKU-001','name':' DEMO-Item 1 ',
                                          'category':'','prices':['42.120000',None]})
        self.assertEqual(source['rows'][1]['prices'],['120','0'])
        self.assertEqual(report['blank_price_cells'],1)
        self.assertEqual(report['nonblank_price_cells'],3)
        self.assertEqual(report['legacy_stock_status'],'not_mapped')
        self.assertEqual(report['legacy_dealer_status'],'not_mapped')
        for flag in ('target_columns_verified','source_authority_verified','safe_to_import','network'):
            self.assertIs(report[flag],False)
        self.assertEqual(report['database_writes'],0)

    def test_hash_exact_mapping_and_ambiguous_headers_rejected(self):
        raw=workbook()
        for change in ({'workbook_sha256':'0'*64},{'mode':'synthetic'},
                       {'price_unit':'kopecks'},{'name_header':'Name '},
                       {'first_data_row':2},{'last_data_row':10}):
            with self.subTest(change=change):
                with self.assertRaises(p.ReviewError):
                    p.convert(raw,{**mapping(raw),**change})
        x=workbook(sheet_xml().replace('Price B','Price A'))
        with self.assertRaises(p.ReviewError):
            p.convert(x,mapping(x))

    def test_formula_cached_merge_hidden_numeric_sku_and_imprecise_price_rejected(self):
        normal=sheet_xml()
        variants=[
            normal.replace('<v>42.120000</v>','<f>1+1</f><v>42.120000</v>'),
            normal.replace('</worksheet>','<mergeCells><mergeCell ref="D3:E3"/></mergeCells></worksheet>'),
            normal.replace('<row r="3">','<row r="3" hidden="1">'),
            normal.replace('<c r="A3" t="s"><v>0</v></c>',numeric('A3','123')),
            normal.replace('42.120000','42.1234567'),
            normal.replace('42.120000','1E99'),
            normal.replace('DEMO-SKU-002','demo-sku-001'),
            normal.replace('<v>42.120000</v>','<v>42.120000<bad/></v>'),
        ]
        for sample in variants:
            with self.subTest(sample=variants.index(sample)):
                raw=workbook(sample)
                with self.assertRaises(p.ReviewError):
                    p.convert(raw,mapping(raw))

    def test_archive_path_external_dtd_depth_and_expansion_rejected(self):
        cases=[
            workbook(extra={'../escape.txt':'DEMO'}),
            workbook(extra={'xl/externalLinks/externalLink1.xml':'DEMO'}),
            workbook(extra={'xl/huge.txt':'X'*1000000}),
            workbook(target_mode='External'),
            workbook('<!DOCTYPE worksheet [<!ENTITY x "DEMO">]>'+sheet_xml()),
            workbook(sheet_xml().replace('</worksheet>','<x>'*70+'</x>'*70+'</worksheet>')),
        ]
        for n,raw in enumerate(cases):
            with self.subTest(n=n):
                with self.assertRaises(p.ReviewError):
                    p.convert(raw,mapping(raw))

    def test_cli_writes_new_private_review_only_and_redacts_stdout(self):
        raw=workbook()
        with tempfile.TemporaryDirectory() as tmp:
            book,manifest,out=(Path(tmp)/name for name in ('fixture.xlsx','mapping.json','review.json'))
            book.write_bytes(raw);manifest.write_text(json.dumps(mapping(raw)),encoding='utf-8')
            stdout=io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(p.main([str(book),str(manifest),'--output',str(out)]),0)
            saved=out.read_bytes()
            self.assertEqual(json.loads(stdout.getvalue())['output_sha256'],hashlib.sha256(saved).hexdigest())
            self.assertNotIn('DEMO-',stdout.getvalue())
            self.assertNotIn(tmp,stdout.getvalue())
            self.assertEqual(json.loads(saved)['source']['source_mode'],'real_preflight')
            stderr=io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(p.main([str(book),str(manifest),'--output',str(out)]),1)
            self.assertEqual(out.read_bytes(),saved)
            self.assertEqual(book.read_bytes(),raw)
            self.assertNotIn(tmp,stderr.getvalue())
            manifest.write_text('{"mode":"offline_xlsx_review","mode":"synthetic"}',encoding='utf-8')
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(p.main([str(book),str(manifest),'--output',str(Path(tmp)/'new.json')]),1)
            self.assertFalse((Path(tmp)/'new.json').exists())


if __name__=='__main__':
    unittest.main()
