"""Lightweight Windows 11 ARM64 compatible desktop GUI for DeXFlow HID (Software-Only BLE HID Primary)."""

from __future__ import annotations

import json
import logging
import platform
import time
import zipfile
from pathlib import Path
from typing import Optional

from dexflow.config import DeXFlowConfig, VALID_EDGES, VALID_TRANSPORTS, get_default_config_path
from dexflow.input_router import InputRouter
from dexflow.state_machine import TransitionEvent
from dexflow.transport.base import TransportStatus
from dexflow.transport.winrt_ble import probe_windows_ble_capabilities
from dexflow.win32_capture import Win32InputCaptureEngine

logger = logging.getLogger("dexflow.gui")


def export_support_bundle(
    output_zip: Path,
    config: DeXFlowConfig,
    router: InputRouter,
    log_dir: Optional[Path] = None,
) -> Path:
    """Create a sanitized diagnostic support ZIP containing 9-stage BLE diagnostics, metrics, config, and logs."""
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    cap = probe_windows_ble_capabilities()
    diag = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python_version": platform.python_version(),
        },
        "ble_capability_probe": cap.to_dict(),
        "config": config.to_dict(),
        "router_state": {
            "control_state": router.current_state.value,
            "generation": router.generation,
            "transport_status": router.transport.status.value,
            "transport_status_detail": router.transport.status_detail,
            "is_ready": router.transport.is_ready,
            "is_input_verified": router.transport.is_input_verified,
            "metrics": {
                "reports_sent": router.transport.metrics.reports_sent,
                "keyboard_reports_sent": router.transport.metrics.keyboard_reports_sent,
                "mouse_reports_sent": router.transport.metrics.mouse_reports_sent,
                "release_all_sent": router.transport.metrics.release_all_sent,
                "verified_notifications": router.transport.metrics.verified_notifications,
                "send_errors": router.transport.metrics.send_errors,
                "avg_rtt_ms": round(router.transport.metrics.avg_rtt_ms, 3),
                "max_rtt_ms": round(router.transport.metrics.max_rtt_ms, 3),
            },
        },
    }
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("diagnostics.json", json.dumps(diag, indent=2))
        if log_dir and (log_dir / "dexflow.log.jsonl").exists():
            zf.write(log_dir / "dexflow.log.jsonl", arcname="dexflow.log.jsonl")
    return output_zip


class DeXFlowDesktopApp:
    """Tkinter/ttk Desktop Controller for DeXFlow HID on Windows 11 ARM64."""

    def __init__(
        self,
        config: DeXFlowConfig,
        config_path: Optional[Path] = None,
        engine: Optional[Win32InputCaptureEngine] = None,
        log_dir: Optional[Path] = None,
    ) -> None:
        self.config = config
        self.config_path = config_path or get_default_config_path()
        self.engine = engine
        self.log_dir = log_dir

    def run(self) -> None:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        root = tk.Tk()
        root.title("DeXFlow HID v1.1.0 — Surface Laptop 7 Software-Only BLE HID Controller")
        root.geometry("740x640")
        root.minsize(680, 560)

        main_frame = ttk.Frame(root, padding=14)
        main_frame.pack(fill=tk.BOTH, expand=True)

        status_frame = ttk.LabelFrame(main_frame, text="Live Bluetooth HID & Control State", padding=10)
        status_frame.pack(fill=tk.X, pady=(0, 10))

        initial_status = self.engine.router.transport.status.value if self.engine else TransportStatus.DISCONNECTED.value
        ble_status_var = tk.StringVar(value=f"BLE Bridge State: {initial_status}")
        ble_detail_var = tk.StringVar(
            value=f"Detail: {self.engine.router.transport.status_detail if self.engine else 'Click Start Bridge to advertise BLE HID (0x1812)'}"
        )
        target_var = tk.StringVar(
            value=f"Active Input Target: {self.engine.router.current_state.value if self.engine else 'WINDOWS_ACTIVE'}"
        )

        ttk.Label(status_frame, textvariable=ble_status_var, font=("Segoe UI", 11, "bold")).pack(anchor=tk.W)
        ttk.Label(status_frame, textvariable=ble_detail_var, font=("Segoe UI", 9)).pack(anchor=tk.W, pady=(2, 2))
        ttk.Label(status_frame, textvariable=target_var, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(4, 0))

        cfg_frame = ttk.LabelFrame(main_frame, text="Screen-Edge & Switching Configuration", padding=10)
        cfg_frame.pack(fill=tk.X, pady=(0, 10))

        edge_var = tk.StringVar(value=self.config.active_edge)
        thresh_var = tk.IntVar(value=self.config.edge_threshold_px)
        dwell_var = tk.IntVar(value=self.config.dwell_time_ms)
        sens_var = tk.DoubleVar(value=self.config.mouse_sensitivity)
        toggle_hk_var = tk.StringVar(value=self.config.hotkey_toggle_phone)
        return_hk_var = tk.StringVar(value=self.config.hotkey_return_windows)
        backend_var = tk.StringVar(value=self.config.transport_backend)
        login_var = tk.BooleanVar(value=self.config.launch_at_login)

        ttk.Label(cfg_frame, text="Active Screen Edge:").grid(row=0, column=0, sticky=tk.W, pady=3)
        ttk.Combobox(cfg_frame, textvariable=edge_var, values=list(VALID_EDGES), state="readonly", width=15).grid(
            row=0, column=1, sticky=tk.W, padx=8, pady=3
        )

        ttk.Label(cfg_frame, text="Edge Threshold (px):").grid(row=0, column=2, sticky=tk.W, pady=3)
        ttk.Spinbox(cfg_frame, from_=0, to=50, textvariable=thresh_var, width=8).grid(
            row=0, column=3, sticky=tk.W, padx=8, pady=3
        )

        ttk.Label(cfg_frame, text="Dwell Time (ms):").grid(row=1, column=0, sticky=tk.W, pady=3)
        ttk.Spinbox(cfg_frame, from_=0, to=1000, increment=10, textvariable=dwell_var, width=10).grid(
            row=1, column=1, sticky=tk.W, padx=8, pady=3
        )

        ttk.Label(cfg_frame, text="Touchpad Sensitivity:").grid(row=1, column=2, sticky=tk.W, pady=3)
        ttk.Spinbox(cfg_frame, from_=0.2, to=5.0, increment=0.1, textvariable=sens_var, width=8).grid(
            row=1, column=3, sticky=tk.W, padx=8, pady=3
        )

        ttk.Label(cfg_frame, text="Toggle Phone Hotkey:").grid(row=2, column=0, sticky=tk.W, pady=3)
        ttk.Entry(cfg_frame, textvariable=toggle_hk_var, width=16).grid(row=2, column=1, sticky=tk.W, padx=8, pady=3)

        ttk.Label(cfg_frame, text="Return Windows Hotkey:").grid(row=2, column=2, sticky=tk.W, pady=3)
        ttk.Entry(cfg_frame, textvariable=return_hk_var, width=16).grid(row=2, column=3, sticky=tk.W, padx=8, pady=3)

        ttk.Label(cfg_frame, text="Transport Backend:").grid(row=3, column=0, sticky=tk.W, pady=3)
        ttk.Combobox(
            cfg_frame, textvariable=backend_var, values=list(VALID_TRANSPORTS), state="readonly", width=15
        ).grid(row=3, column=1, sticky=tk.W, padx=8, pady=3)
        ttk.Checkbutton(cfg_frame, text="Launch at Windows Login", variable=login_var).grid(
            row=3, column=2, columnspan=2, sticky=tk.W, padx=8, pady=3
        )

        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=(0, 10))

        info_frame = ttk.LabelFrame(main_frame, text="Software-Only Pairing Guide & 9-Stage Diagnostics", padding=10)
        info_frame.pack(fill=tk.BOTH, expand=True)

        log_text = tk.Text(info_frame, height=14, wrap=tk.WORD, font=("Consolas", 9))
        log_text.pack(fill=tk.BOTH, expand=True)

        def append_log(line: str) -> None:
            log_text.configure(state=tk.NORMAL)
            log_text.insert(tk.END, line + "\n")
            log_text.see(tk.END)
            log_text.configure(state=tk.DISABLED)

        if self.engine is not None:
            def _on_status_change(new_status: TransportStatus, detail: str) -> None:
                root.after(0, lambda: ble_status_var.set(f"BLE Bridge State: {new_status.value}"))
                root.after(0, lambda: ble_detail_var.set(f"Detail: {detail}"))
                root.after(0, lambda: append_log(f"[BLE State] {new_status.value} — {detail}"))

            self.engine.router.transport.add_status_listener(_on_status_change)

            orig_trans = self.engine.router.on_transition

            def _on_mode_change(ev: TransitionEvent) -> None:
                if orig_trans:
                    orig_trans(ev)
                root.after(0, lambda: target_var.set(f"Active Input Target: {ev.new_state.value} ({ev.reason})"))
                root.after(0, lambda: append_log(f"[Target Switch] {ev.previous_state.value} -> {ev.new_state.value} ({ev.reason})"))

            self.engine.router.on_transition = _on_mode_change

        def on_start_bridge() -> None:
            if not self.engine:
                return
            append_log("Starting software-only BLE HID bridge and Win32 input capture...")
            self.engine.router.transport.connect()
            self.engine.start()

        def on_stop_bridge() -> None:
            if not self.engine:
                return
            append_log("Stopping bridge and restoring normal Windows cursor...")
            self.engine.stop()
            self.engine.router.transport.disconnect()

        def on_run_diagnostics() -> None:
            append_log("Running 9-stage Windows 11 BLE HID capability & GATT probe...")
            cap = probe_windows_ble_capabilities()
            append_log(f"Verdict: {cap.verdict} — {cap.details}")
            for st in cap.stages:
                append_log(f"  Stage {st.stage} [{st.status}] ({st.status_code}): {st.name} — {st.detail}")

        def on_save_config() -> None:
            try:
                self.config.active_edge = edge_var.get()
                self.config.edge_threshold_px = int(thresh_var.get())
                self.config.dwell_time_ms = int(dwell_var.get())
                self.config.mouse_sensitivity = float(sens_var.get())
                self.config.hotkey_toggle_phone = toggle_hk_var.get().strip()
                self.config.hotkey_return_windows = return_hk_var.get().strip()
                self.config.transport_backend = backend_var.get()
                self.config.launch_at_login = bool(login_var.get())
                self.config.save(self.config_path)
                messagebox.showinfo("DeXFlow HID", f"Configuration saved to {self.config_path}")
            except Exception as exc:
                messagebox.showerror("Validation Error", str(exc))

        def on_export_support() -> None:
            if not self.engine:
                return
            out = filedialog.asksaveasfilename(
                defaultextension=".zip",
                initialfile="dexflow_support_bundle.zip",
                title="Export Diagnostic Support Bundle",
            )
            if out:
                export_support_bundle(Path(out), self.config, self.engine.router, self.log_dir)
                messagebox.showinfo("Support Bundle", f"Exported diagnostic bundle to {out}")

        ttk.Button(btn_frame, text="Start BLE HID Bridge", command=on_start_bridge).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_frame, text="Stop Bridge", command=on_stop_bridge).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_frame, text="Run 9-Stage BLE Check", command=on_run_diagnostics).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_frame, text="Save Config", command=on_save_config).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_frame, text="Export Support ZIP", command=on_export_support).pack(side=tk.LEFT, padx=(0, 6))

        instructions = "\n".join([
            "=== Software-Only Surface Laptop 7 -> Galaxy S23 FE (Samsung DeX) Setup ===",
            "1. Click 'Start BLE HID Bridge' above. Wait for state to show 'Advertising'.",
            "2. On your Samsung Galaxy S23 FE, open Settings -> Connections -> Bluetooth.",
            "3. Look under Available Devices for your Surface Laptop's computer name and tap it.",
            "4. Accept the pairing prompt on BOTH Windows and your Galaxy S23 FE.",
            "5. Once state shows 'Connected' (or 'HID input verified' after first move), move cursor to the right screen edge (or press Ctrl+Alt+I) to control Samsung DeX.",
            "6. Press Ctrl+Alt+Q or press Esc 3 times rapidly at any time to return control to Windows.",
            "---------------------------------------------------------------------------",
        ])
        append_log(instructions)

        def on_close() -> None:
            if self.engine:
                self.engine.stop()
                self.engine.router.transport.disconnect()
            root.destroy()

        root.protocol("WM_DELETE_WINDOW", on_close)
        root.mainloop()
