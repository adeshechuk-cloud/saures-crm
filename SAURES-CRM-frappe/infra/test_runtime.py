"""Tests for the Framework JSON adapter, also run on the final image."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID

import framework_json as codec
import runtime


class JsonTests(unittest.TestCase):
    def test_request(self):
        record = {"город": "Москва", "rows": [True, False, None, 5]}
        encoded = codec.dumps(record)
        for data in (encoded, bytearray(encoded), memoryview(encoded), encoded.decode()):
            self.assertEqual(codec.loads(data), record)

    def test_reject_invalid(self):
        for data in (b"\xff", b"NaN", "-Infinity", "Infinity", "{", None):
            with self.assertRaises(codec.JSONDecodeError):
                codec.loads(data)

    def test_numeric_and_unicode_limits(self):
        for data in ('1e309', '-1e400', r'{"k":["\ud800"]}', r'{"\udc00":1}', '"\ud800"'):
            with self.subTest(data=repr(data)), self.assertRaises(codec.JSONDecodeError):
                codec.loads(data)
        self.assertEqual(codec.loads(r'"\ud83d\udc31"'), "🐱")
        self.assertEqual(codec.loads(r'"\\ud800"'), r"\ud800")

    def test_handler(self):
        stamp = datetime(2026, 12, 29, 7, 30)
        key = UUID(int=1)
        flags = codec.OPT_PASSTHROUGH_DATETIME | codec.OPT_NON_STR_KEYS
        data = codec.dumps({1: stamp, "id": key, "price": Decimal("12.00")}, str, flags)
        self.assertEqual(codec.loads(data), {"1": str(stamp), "id": str(key), "price": "12.00"})
        with self.assertRaises(codec.JSONEncodeError):
            codec.dumps(object())
        with self.assertRaises(ValueError):
            codec.dumps({}, option=128)


class FrameworkPatch(unittest.TestCase):
    def test_pin_drift_stops_build(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "pyproject.toml"
            pins = '    "orjson~=3.11.5",\n    "psycopg2-binary~=2.9.11",\n    "plutoprint~=0.23.0; linux",\n    "pypdf==6.21.4",\n'
            for entries in ("", pins.replace("6.21.4", "7.0.0"), pins.replace("3.11.5", "3.12.0"),
                            pins.replace("2.9.11", "2.9.12"), pins.replace("0.23.0", "0.23.1"), pins + pins):
                project.write_text(entries)
                with self.assertRaisesRegex(RuntimeError, "Framework dependencies"):
                    runtime.use_stdlib(root / "frappe")
                self.assertEqual(project.read_text(), entries)


if __name__ == "__main__":
    unittest.main()
