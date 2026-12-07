#!/usr/bin/env python3
"""Unified test and benchmark runner compatible with standard OS filesystems and gVisor virtual mounts."""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class DirectStatFinder(importlib.abc.MetaPathFinder):
    """Fallback module finder when FUSE/gVisor mount omits getdents64 directory listings."""

    def __init__(self, search_paths: list[str]) -> None:
        self.search_paths = search_paths

    def find_spec(self, fullname: str, path=None, target=None):
        rel = fullname.replace(".", "/")
        for base in self.search_paths:
            pkg_init = os.path.join(base, rel, "__init__.py")
            if os.path.isfile(pkg_init):
                return importlib.machinery.ModuleSpec(
                    fullname,
                    importlib.machinery.SourceFileLoader(fullname, pkg_init),
                    origin=pkg_init,
                    is_package=True,
                )
            mod_file = os.path.join(base, rel + ".py")
            if os.path.isfile(mod_file):
                spec = importlib.machinery.ModuleSpec(
                    fullname,
                    importlib.machinery.SourceFileLoader(fullname, mod_file),
                    origin=mod_file,
                    is_package=False,
                )
                spec.has_location = True
                return spec
        return None


sys.meta_path.insert(0, DirectStatFinder([str(ROOT / "src"), str(ROOT)]))

from tests.test_config_validation import TestConfigAndSecurity
from tests.test_firmware_adversarial import TestEsp32FirmwareAdversarial
from tests.test_hid_reports import TestHidReportsAndUsages
from tests.test_input_router_reliability import TestInputRouterReliability
from tests.test_protocol_framing import TestProtocolFraming
from tests.test_state_machine import TestEdgeSwitchStateMachine
from tests.test_transport_recovery import TestTransportAndRecovery
from tests.test_win32_ctypes_arm64 import TestWin32CtypesArm64
from tests.test_winrt_ble_software_only import TestSoftwareOnlyWinRtBle


def main() -> int:
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    for test_cls in (
        TestHidReportsAndUsages,
        TestProtocolFraming,
        TestEdgeSwitchStateMachine,
        TestInputRouterReliability,
        TestConfigAndSecurity,
        TestTransportAndRecovery,
        TestEsp32FirmwareAdversarial,
        TestSoftwareOnlyWinRtBle,
        TestWin32CtypesArm64,
    ):
        suite.addTests(loader.loadTestsFromTestCase(test_cls))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if not result.wasSuccessful():
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
