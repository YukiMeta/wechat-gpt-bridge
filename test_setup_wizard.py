import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from setup_wizard import HELP, doctor, wizard


def host(ok=True):
    return {"checks": {name: ok for name in HELP}}


class WizardTests(unittest.TestCase):
    def run_wizard(self, answers, *, ready=True, failing=None, report=None, **options):
        outputs, calls = [], []
        answers = iter(answers)
        def run(args, capture=False):
            calls.append((args, capture))
            body = report if report is not None else {"ready_for_start": True, "mcp_channels": 1, "expected_tools": 24}
            return SimpleNamespace(returncode=2 if failing == len(calls) else 0,
                                   stdout=json.dumps(body))
        result = wizard(lambda _: next(answers), outputs.append, run, lambda: host(ready), **options)
        return result, outputs, calls

    def test_cancel_before_any_command(self):
        result, out, calls = self.run_wizard(["n"])
        self.assertEqual((result, calls), (2, []))

    def test_host_failure_before_download(self):
        result, out, calls = self.run_wizard(["y"], ready=False)
        self.assertEqual((result, calls), (2, []))
        self.assertTrue(any("需处理" in line for line in out))

    def test_prepare_failed(self):
        result, out, calls = self.run_wizard(["y", "y"], failing=1)
        self.assertEqual(result, 2)
        self.assertEqual(len(calls), 1)

    def test_valid_bundle_and_check(self):
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "test-key"
            key.write_text("synthetic test data")
            key.chmod(0o600)
            answers = ["y", "y", "y", "/fake/binary", "tunnel_" + "a"*32, str(key), "/fake/archive", "y"]
            code, out, calls = self.run_wizard(answers)
            self.assertEqual(code, 0)
            self.assertEqual(calls[0][0], ["prepare_runtime.py", "--fetch", "--test"])
            self.assertEqual(calls[1][0], calls[2][0][:-1])
            self.assertEqual(calls[2][0][-1], "--check-only")
            self.assertTrue(calls[1][1] and calls[2][1])
            self.assertFalse(any("synthetic test data" in line or str(key) in line for line in out))
            self.assertTrue(any("还没有接通微信" in line for line in out))

            code, out, calls = self.run_wizard(answers, report={"ready_for_start": False})
            self.assertEqual(code, 2)
            self.assertFalse(any("启动前检查通过" in line for line in out))

    def test_proxy_and_mac_login_consent(self):
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "test-key"
            key.write_text("fixture")
            key.chmod(0o600)
            common = ["y", "y", "y", "/fake/binary", "tunnel_"+"a"*32, str(key), "/fake/archive"]
            options = {"host": "Darwin", "proxy": "http://127.0.0.1:7890", "callback_proxy": "http://127.0.0.1:7891", "callback_dns": "system", "run_at_login": True}
            code, _, calls = self.run_wizard(common + ["y", "y"], **options)
            self.assertEqual(code, 0)
            args = calls[1][0]
            self.assertEqual(args[args.index("--proxy") + 1], options["proxy"])
            self.assertEqual(args[args.index("--callback-proxy") + 1], options["callback_proxy"])
            self.assertEqual(args[args.index("--callback-dns") + 1], "system")
            self.assertIn("--run-at-login", args)
            code, _, calls = self.run_wizard(common + ["n"], **options)
            self.assertEqual((code, len(calls)), (2, 1))

    def test_reject_invalid_proxy_dns_and_linux_login(self):
        for opts in ({"proxy": "http://bad.example:1234"}, {"callback_proxy": "http://127.0.0.1:65536"}, {"callback_dns": "invalid"}, {"host": "Linux", "run_at_login": True}):
            code, _, calls = self.run_wizard([], **opts)
            self.assertEqual((code, calls), (2, []))

    def test_scheduler_opt_in(self):
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "test-key"
            key.write_text("fixture")
            key.chmod(0o600)
            common = ["y", "y", "y", "/fake/binary", "tunnel_"+"a"*32, str(key), "/fake/archive"]
            options = {"enable_scheduler": True, "enable_idle_warning": True}
            code, _, calls = self.run_wizard(common + ["y", "y", "y"], **options)
            self.assertEqual(code, 0)
            self.assertIn("--enable-scheduler", calls[1][0])
            self.assertIn("--enable-idle-warning", calls[1][0])
            self.assertEqual(calls[1][0], calls[2][0][:-1])
            code, _, calls = self.run_wizard(common + ["y", "n"], **options)
            self.assertEqual((code, len(calls)), (2, 1))
            code, _, calls = self.run_wizard([], enable_idle_warning=True)
            self.assertEqual((code, calls), (2, []))

    def test_check_rejects_bool_zero_and_nonobject(self):
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "test-key"
            key.write_text("fixture")
            key.chmod(0o600)
            answers = ["y", "y", "y", "/fake/binary", "tunnel_"+"a"*32, str(key), "/fake/archive", "y"]
            for report in ([], {"ready_for_start": True, "mcp_channels": 1, "expected_tools": True}, {"ready_for_start": True, "mcp_channels": 1, "expected_tools": 0}):
                code, _, _ = self.run_wizard(answers, report=report)
                self.assertEqual(code, 2)

    def test_missing_key_no_install(self):
        code, _, calls = self.run_wizard(["y","y","y","/fake/binary","tunnel_"+"a"*32,"/missing/key","/fake/archive"])
        self.assertEqual(code, 2)
        self.assertEqual(len(calls), 1)

    def test_doctor_fails_unknown_check(self):
        self.assertFalse(doctor({"checks": {}}, lambda _: None))


if __name__ == "__main__":
    unittest.main()
