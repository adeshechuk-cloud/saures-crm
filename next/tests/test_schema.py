"""Static check of the simple SQL/Prisma declarations used by this pilot.
Not a substitute for Prisma validation or execution on PostgreSQL.
"""
import re, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def columns(sql):
    out={}
    for match in re.finditer(r'CREATE TABLE (?:saures_pilot\.)?(\w+)\s*\(',sql,re.I):
        start=match.end(); level=1; quote=False; cur=''; parts=[]
        for ch in sql[start:]:
            if ch=="'":quote=not quote
            if not quote:
                if ch=='(':level+=1
                elif ch==')':level-=1
                if level==0:parts.append(cur);break
                if level==1 and ch==',':parts.append(cur);cur='';continue
            cur+=ch
        tab=out.setdefault(match.group(1),{})
        for part in parts:
            m=re.match(r'\s*(\w+)\s+(bigint|text|timestamptz|bytea)\b(.*)',part,re.I|re.S)
            if m:
                name,typ,tail=m.groups();tab[name]=(typ.lower(),not bool(re.search(r'NOT NULL|PRIMARY KEY',tail,re.I)))
    for table,name,typ in re.findall(r'ALTER TABLE (?:saures_pilot\.)?(\w+) ADD COLUMN (\w+) (bigint|text|timestamptz|bytea)\s*;',sql,re.I):
        out[table][name]=(typ.lower(),True)
    # Composite PK columns are not nullable (all are explicitly NOT NULL here).
    return out

def prisma_fields(text):
    out={}; types={'BigInt':'bigint','String':'text','DateTime':'timestamptz','Bytes':'bytea'}
    for model,body in re.findall(r'model (\w+)\s*\{(.*?)\}',text,re.S):
        table=re.search(r'@@map\("(\w+)"\)',body).group(1)
        out[table]={name:(types[typ],nullable=='?') for name,typ,nullable in re.findall(r'^\s*(\w+)\s+(BigInt|String|DateTime|Bytes)(\?)?(?:\s|$)',body,re.M)}
    return out
class Schema(unittest.TestCase):
    def test_sql_prisma_tables_and_fields(self):
        sql=(ROOT/'migration/schema.sql').read_text()+(ROOT/'migration/core.sql').read_text()
        p=prisma_fields((ROOT/'packages/database/schema.prisma').read_text())
        s=columns(sql)
        self.assertEqual(set(p),set(s))
        for t in s:
            with self.subTest(table=t):self.assertEqual(p[t],s[t])
    def test_export_fields_present(self):
        import sys
        sys.path.insert(0,str(ROOT/'migration'))
        from export_demo import TABLES
        s=columns((ROOT/'migration/schema.sql').read_text())
        self.assertEqual(set(TABLES),set(s))
        for t,cols in TABLES.items():self.assertEqual(set(cols),set(s[t]),t)
if __name__=='__main__':unittest.main(verbosity=2)
