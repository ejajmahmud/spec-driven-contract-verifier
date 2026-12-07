import contextlib
import io
import json
import os
import tempfile
import unittest
from spec_driven_contract_verifier import SpecContractVerifier
from spec_driven_contract_verifier.cli import main


class TestSpecDrivenContractVerifier(unittest.TestCase):
    def test_valid_function_and_class_pass(self):
        src = (
            '"""Inventory module."""\n\n\n'
            'class Store:\n'
            '    """In-memory store."""\n'
            '    capacity: int = 10\n\n'
            '    def get_item(self, key: str) -> str:\n'
            '        """Fetch an item."""\n'
            '        if not key:\n'
            '            raise KeyError(key)\n'
            '        return key\n'
        )
        spec = {
            "require_module_docstring": True,
            "classes": [
                {
                    "name": "Store",
                    "require_docstring": True,
                    "attributes": ["capacity"],
                    "methods": [
                        {
                            "name": "get_item",
                            "params": [{"name": "key", "annotation": "str"}],
                            "return_annotation": "str",
                            "require_docstring": True,
                            "raises": ["KeyError"],
                        }
                    ],
                }
            ],
        }
        report = SpecContractVerifier().verify_source(src, spec)
        self.assertTrue(report.passed)
        self.assertEqual(report.compliance_score, 100.0)

    def test_detects_param_rename_and_return_type_mismatch(self):
        src = """
def score(text: str) -> int:
    return len(text)
"""
        spec = {
            "functions": [
                {
                    "name": "score",
                    "params": [{"name": "prompt", "annotation": "str"}],
                    "return_annotation": "float",
                }
            ]
        }
        report = SpecContractVerifier().verify_source(src, spec)
        self.assertFalse(report.passed)
        codes = {v.code for v in report.violations}
        self.assertIn("MISSING_PARAM", codes)
        self.assertIn("RETURN_TYPE_MISMATCH", codes)

    def test_detects_missing_raise_and_forbidden_call(self):
        src = (
            'def run_cmd(cmd: str) -> int:\n'
            '    """Run command."""\n'
            '    return eval(cmd)\n'
        )
        spec = {
            "functions": [
                {
                    "name": "run_cmd",
                    "params": [{"name": "cmd", "annotation": "str"}],
                    "return_annotation": "int",
                    "raises": ["ValueError"],
                    "forbidden_calls": ["eval"],
                }
            ]
        }
        report = SpecContractVerifier().verify_source(src, spec)
        codes = {v.code for v in report.violations}
        self.assertIn("MISSING_RAISE_INVARIANT", codes)
        self.assertIn("FORBIDDEN_CALL", codes)

    def test_async_and_default_checks(self):
        src = """
async def fetch(url: str, timeout: int) -> bytes:
    return b""
"""
        spec = {
            "functions": [
                {
                    "name": "fetch",
                    "async_required": False,
                    "params": [
                        {"name": "url", "annotation": "str"},
                        {"name": "timeout", "annotation": "int", "default_required": True},
                    ],
                }
            ]
        }
        report = SpecContractVerifier().verify_source(src, spec)
        codes = {v.code for v in report.violations}
        self.assertIn("ASYNC_MISMATCH", codes)
        self.assertIn("PARAM_DEFAULT_MISMATCH", codes)

    def test_syntax_error_handled_gracefully(self):
        report = SpecContractVerifier().verify_source("def broken(:", {"functions": []})
        self.assertFalse(report.passed)
        self.assertEqual(report.violations[0].code, "SYNTAX_ERROR")

    def test_cli_with_files_and_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_path = os.path.join(tmp, "mod.py")
            spec_path = os.path.join(tmp, "spec.json")
            with open(src_path, "w", encoding="utf-8") as fh:
                fh.write("def ping() -> str:\n    return 'pong'\n")
            with open(spec_path, "w", encoding="utf-8") as fh:
                json.dump({"functions": [{"name": "ping", "return_annotation": "str"}]}, fh)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["--source", src_path, "--contract", spec_path])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["passed"])

            demo_buf = io.StringIO()
            with contextlib.redirect_stdout(demo_buf):
                rc_demo = main([])
            self.assertEqual(rc_demo, 0)
            self.assertTrue(json.loads(demo_buf.getvalue())["passed"])


if __name__ == "__main__":
    unittest.main()
