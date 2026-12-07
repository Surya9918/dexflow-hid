"""Compiles and executes the C++ ESP32-S3 firmware serial parser adversarial test suite under ASan/UBSan."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestEsp32FirmwareAdversarial(unittest.TestCase):
    def test_compile_and_run_cpp_firmware_adversarial_harness(self) -> None:
        gpp = shutil.which("g++")
        self.assertIsNotNone(gpp, "g++ compiler is required for native firmware parser verification")
        cpp_src = ROOT / "tests" / "firmware_adversarial_test.cpp"
        self.assertTrue(cpp_src.is_file())

        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "firmware_adversarial_test"
            compile_cmd = [
                gpp,
                "-std=c++17",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                str(cpp_src),
                "-o",
                str(bin_path),
            ]
            c_res = subprocess.run(compile_cmd, capture_output=True, text=True, check=False)
            self.assertEqual(
                c_res.returncode,
                0,
                f"C++ compilation failed:\nSTDOUT: {c_res.stdout}\nSTDERR: {c_res.stderr}",
            )

            run_res = subprocess.run([str(bin_path)], capture_output=True, text=True, timeout=15, check=False)
            self.assertEqual(
                run_res.returncode,
                0,
                f"Adversarial firmware test failed:\nSTDOUT: {run_res.stdout}\nSTDERR: {run_res.stderr}",
            )
            self.assertIn("PASSED", run_res.stdout)


if __name__ == "__main__":
    unittest.main()
