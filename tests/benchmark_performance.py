"""Reproducible performance, latency, throughput, CPU, and memory benchmark suite."""

from __future__ import annotations
import importlib.abc, importlib.machinery, os, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parent.parent
class _DirectStatFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        rel = fullname.replace(".", "/")
        for base in (str(_ROOT / "src"), str(_ROOT)):
            p = os.path.join(base, rel, "__init__.py")
            if os.path.isfile(p):
                return importlib.machinery.ModuleSpec(fullname, importlib.machinery.SourceFileLoader(fullname, p), origin=p, is_package=True)
            m = os.path.join(base, rel + ".py")
            if os.path.isfile(m):
                return importlib.machinery.ModuleSpec(fullname, importlib.machinery.SourceFileLoader(fullname, m), origin=m, is_package=False)
        return None
sys.meta_path.insert(0, _DirectStatFinder())

import json
import os
import resource
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List

from dexflow.config import DeXFlowConfig
from dexflow.hid_reports import encode_keyboard_report, encode_mouse_report
from dexflow.hid_sidecar_protocol import FrameStreamParser, FrameType, ProtocolFrame
from dexflow.input_router import InputRouter
from dexflow.transport.mock_transport import MockHidTransport


def run_benchmarks() -> Dict[str, Any]:
    # 1. Protocol encode + CRC-16 + decode latency over 10,000 mouse & keyboard frames
    parser = FrameStreamParser()
    latencies_us: List[float] = []
    for i in range(10_000):
        t0 = time.perf_counter()
        rep = encode_mouse_report(buttons=0, dx=(i % 15) - 7, dy=(i % 11) - 5, wheel_v=0, wheel_h=0)
        frame = ProtocolFrame(msg_type=FrameType.CMD_MOUSE_REPORT, seq=i & 0xFF, payload=rep)
        wire = frame.encode()
        decoded = parser.feed(wire)
        assert len(decoded) == 1
        latencies_us.append((time.perf_counter() - t0) * 1_000_000.0)

    # 2. End-to-end InputRouter pipeline latency (1,000 events dispatched through queue & transport)
    cfg = DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=1, max_queue_size=2048)
    transport = MockHidTransport(simulated_latency_ms=0.0)
    transport.connect()
    router = InputRouter(config=cfg, transport=transport)
    router.start()
    router.trigger_toggle_hotkey(now_ms=100)

    cpu_t0 = time.process_time()
    wall_t0 = time.perf_counter()
    for i in range(1000):
        router.handle_raw_mouse_delta(3, -2, now_ms=200 + i * 2, force_flush=True)

    # Wait for dispatcher queue to drain all 1,000 reports
    deadline = time.perf_counter() + 2.0
    while transport.metrics.mouse_reports_sent < 1000 and time.perf_counter() < deadline:
        time.sleep(0.001)
    wall_elapsed_s = time.perf_counter() - wall_t0
    cpu_elapsed_s = time.process_time() - cpu_t0

    # 3. Reconnect recovery time measurement
    rec_t0 = time.perf_counter()
    transport.simulate_ble_drop()
    transport.connect()
    router.trigger_toggle_hotkey(now_ms=5000)
    reconnect_ms = (time.perf_counter() - rec_t0) * 1000.0

    router.stop()
    transport.disconnect()

    rusage = resource.getrusage(resource.RUSAGE_SELF)
    peak_rss_mb = rusage.ru_maxrss / 1024.0  # Linux ru_maxrss is in KB

    results = {
        "protocol_frame_roundtrip_us": {
            "samples": len(latencies_us),
            "mean_us": round(statistics.mean(latencies_us), 2),
            "median_us": round(statistics.median(latencies_us), 2),
            "p95_us": round( sorted(latencies_us)[int(0.95 * len(latencies_us))], 2),
            "p99_us": round(sorted(latencies_us)[int(0.99 * len(latencies_us))], 2),
        },
        "router_pipeline_1000_reports": {
            "reports_delivered": transport.metrics.mouse_reports_sent,
            "lost_reports": 1000 - transport.metrics.mouse_reports_sent,
            "wall_time_ms": round(wall_elapsed_s * 1000.0, 2),
            "avg_pipeline_latency_ms": round((wall_elapsed_s * 1000.0) / 1000.0, 4),
            "estimated_usb_serial_wire_time_921600_baud_ms": round((15 * 10) / 921.6, 3),
            "estimated_ble_connection_interval_ms": "7.5 - 11.25 (BLE 5.0 HOGP default)",
        },
        "reconnect_recovery_time_ms": round(reconnect_ms, 3),
        "resource_usage": {
            "cpu_utilization_pct_during_1000hz_burst": round((cpu_elapsed_s / max(0.001, wall_elapsed_s)) * 100.0, 2),
            "peak_memory_rss_mb": round(peak_rss_mb, 2),
        },
    }
    return results


if __name__ == "__main__":
    res = run_benchmarks()
    print(json.dumps(res, indent=2))
