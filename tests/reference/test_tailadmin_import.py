import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

path = Path(__file__).resolve().parents[2] / 'design/references/tailadmin/import_template.py'
spec = importlib.util.spec_from_file_location('reference_import', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class ImportTests(unittest.TestCase):
    def test_zip_import_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            archive = root / 'fixture.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                for k, v in {'LICENSE.md':'MIT License\nfixture', 'package.json':'{"name":"tailadmin-react","version":"fixture"}', 'README.md':'fixture', 'src/App.tsx':'fixture'}.items():
                    z.writestr('fixture/' + k, v)
            result = m.import_template(root, archive)
            self.assertEqual(result['version'], 'fixture')
            self.assertTrue((root/'upstream/LICENSE.md').is_file())
            self.assertEqual(len(result['archive_sha256']),64)
            with self.assertRaises(FileExistsError): m.import_template(root, archive)
    def test_zip_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); archive=root/'bad.zip'
            with zipfile.ZipFile(archive,'w') as z: z.writestr('../outside','bad')
            with self.assertRaises(ValueError): m.import_template(root,archive)
            self.assertFalse((root/'upstream').exists())
    def test_missing_license(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); archive=root/'bad.zip'
            with zipfile.ZipFile(archive,'w') as z: z.writestr('fixture/package.json','{}')
            with self.assertRaises(ValueError): m.import_template(root,archive)
            self.assertFalse((root/'upstream').exists())
if __name__ == '__main__': unittest.main()
