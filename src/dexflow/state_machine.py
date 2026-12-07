"""Deterministic screen-edge and hotkey control-switching state machine."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

from dexflow.config import DeXFlowConfig


class ControlState(str, Enum):
    WINDOWS_ACTIVE = "WINDOWS_ACTIVE"
    EDGE_DWELL = "EDGE_DWELL"
    PHONE_ACTIVE = "PHONE_ACTIVE"


@dataclass(frozen=True)
class MonitorRect:
    left: int
    top: int
    right: int
    bottom: int
    scale_factor: float = 1.0
    is_primary: bool = True

    @property
    def width(self) -> int:
        return max(1, self.right - self.left)

    @property
    def height(self) -> int:
        return max(1, self.bottom - self.top)


@dataclass
class TransitionEvent:
    previous_state: ControlState
    new_state: ControlState
    reason: str
    timestamp_ms: int
    emit_release_all: bool = False


class EdgeSwitchStateMachine:
    """
    Deterministic finite-state controller managing WINDOWS_ACTIVE <-> PHONE_ACTIVE transitions.
    Features:
      - Configurable edge trigger (left, right, top, bottom) across single or multi-monitor desktops
      - Corner deadzones to prevent accidental activation when clicking window close/Start buttons
      - Dwell timer (ms) before switching to PHONE_ACTIVE
      - Cooldown timer (ms) after returning to WINDOWS_ACTIVE to prevent oscillation loops
      - Virtual phone pointer tracking enabling natural reverse-edge return from Samsung DeX
      - Unconditional emergency triple-Escape recovery (works even if Bluetooth is disconnected)
      - Safe transition checks preventing stuck keys/buttons
    """

    def __init__(
        self,
        config: DeXFlowConfig,
        monitors: Optional[List[MonitorRect]] = None,
    ) -> None:
        self.config = config
        self.monitors: List[MonitorRect] = monitors or [
            MonitorRect(0, 0, 2256, 1504, scale_factor=1.5, is_primary=True)
        ]
        self.state: ControlState = ControlState.WINDOWS_ACTIVE
        self._dwell_start_ms: Optional[int] = None
        self._return_dwell_start_ms: Optional[int] = None
        self._last_switch_ms: int = -100_000
        self._esc_timestamps_ms: List[int] = []
        self._ble_connected: bool = False

        # Virtual phone cursor coordinates (in virtual phone pixels)
        self.phone_cursor_x: int = self.config.virtual_phone_width // 2
        self.phone_cursor_y: int = self.config.virtual_phone_height // 2

        # Last known Windows anchor position for restoring cursor
        self.windows_anchor_pos: Tuple[int, int] = (
            self.virtual_bounds.width // 2,
            self.virtual_bounds.height // 2,
        )

    @property
    def virtual_bounds(self) -> MonitorRect:
        """Compute the outer bounding box across all active monitors."""
        left = min(m.left for m in self.monitors)
        top = min(m.top for m in self.monitors)
        right = max(m.right for m in self.monitors)
        bottom = max(m.bottom for m in self.monitors)
        return MonitorRect(left=left, top=top, right=right, bottom=bottom)

    def set_ble_connected(self, connected: bool, now_ms: int) -> Optional[TransitionEvent]:
        """Update BLE connection state; immediately recover to WINDOWS_ACTIVE if disconnected."""
        self._ble_connected = connected
        if not connected and self.state != ControlState.WINDOWS_ACTIVE:
            return self._transition(
                ControlState.WINDOWS_ACTIVE,
                reason="ble_disconnected_auto_recovery",
                now_ms=now_ms,
                emit_release_all=True,
            )
        return None

    def on_Mouse_move_windows(
        self,
        x: int,
        y: int,
        now_ms: int,
        any_input_held: bool = False,
    ) -> Optional[TransitionEvent]:
        """Process absolute Windows cursor coordinates when in WINDOWS_ACTIVE or EDGE_DWELL."""
        if self.state == ControlState.PHONE_ACTIVE:
            return None

        # Cooldown guard to prevent immediate bounce-back loops
        if (now_ms - self._last_switch_ms) < self.config.switch_cooldown_ms:
            if self.state == ControlState.EDGE_DWELL:
                self._dwell_start_ms = None
                return self._transition(ControlState.WINDOWS_ACTIVE, "cooldown_active", now_ms)
            return None

        # Never switch while dragging or holding keys/mouse buttons
        if any_input_held or not self._ble_connected:
            if self.state == ControlState.EDGE_DWELL:
                self._dwell_start_ms = None
                return self._transition(
                    ControlState.WINDOWS_ACTIVE,
                    "input_held_or_ble_not_ready",
                    now_ms,
                )
            return None

        at_edge = self._is_at_active_edge(x, y)
        if not at_edge:
            if self.state == ControlState.EDGE_DWELL:
                self._dwell_start_ms = None
                return self._transition(ControlState.WINDOWS_ACTIVE, "left_edge_before_dwell", now_ms)
            return None

        # Cursor is inside active edge zone and outside corner deadzones
        if self.state == ControlState.WINDOWS_ACTIVE:
            self._dwell_start_ms = now_ms
            if self.config.dwell_time_ms == 0:
                self._enter_phone_cursor_from_windows(x, y)
                return self._transition(
                    ControlState.PHONE_ACTIVE,
                    "edge_trigger_instant",
                    now_ms,
                    emit_release_all=True,
                )
            return self._transition(ControlState.EDGE_DWELL, "entered_edge_zone", now_ms)

        if self.state == ControlState.EDGE_DWELL:
            assert self._dwell_start_ms is not None
            if (now_ms - self._dwell_start_ms) >= self.config.dwell_time_ms:
                self._enter_phone_cursor_from_windows(x, y)
                return self._transition(
                    ControlState.PHONE_ACTIVE,
                    "edge_dwell_completed",
                    now_ms,
                    emit_release_all=True,
                )
        return None

    def on_mouse_delta_phone(
        self,
        dx: int,
        dy: int,
        now_ms: int,
        buttons_mask: int = 0,
    ) -> Optional[TransitionEvent]:
        """
        Update virtual phone cursor during PHONE_ACTIVE mode and check for reverse-edge return
        to WINDOWS_ACTIVE when return_edge_enabled is True.
        """
        if self.state != ControlState.PHONE_ACTIVE:
            return None

        self.phone_cursor_x = max(0, min(self.config.virtual_phone_width, self.phone_cursor_x + dx))
        self.phone_cursor_y = max(0, min(self.config.virtual_phone_height, self.phone_cursor_y + dy))

        if not self.config.return_edge_enabled or buttons_mask != 0:
            self._return_dwell_start_ms = None
            return None

        if self._is_pushing_return_edge(dx, dy):
            if self._return_dwell_start_ms is None:
                self._return_dwell_start_ms = now_ms
            if (now_ms - self._return_dwell_start_ms) >= self.config.return_dwell_time_ms:
                self._return_dwell_start_ms = None
                self._update_windows_return_pos_from_phone()
                return self._transition(
                    ControlState.WINDOWS_ACTIVE,
                    "reverse_edge_return",
                    now_ms,
                    emit_release_all=True,
                )
        else:
            if not self._is_at_return_edge():
                self._return_dwell_start_ms = None
        return None

    def on_hotkey_toggle_phone(self, now_ms: int) -> Optional[TransitionEvent]:
        """Handle explicit toggle hotkey (e.g. Ctrl+Alt+I)."""
        if self.state == ControlState.PHONE_ACTIVE:
            return self._transition(
                ControlState.WINDOWS_ACTIVE,
                "hotkey_toggle_to_windows",
                now_ms,
                emit_release_all=True,
            )
        if not self._ble_connected:
            return None
        return self._transition(
            ControlState.PHONE_ACTIVE,
            "hotkey_toggle_to_phone",
            now_ms,
            emit_release_all=True,
        )

    def on_hotkey_return_windows(self, now_ms: int) -> Optional[TransitionEvent]:
        """Handle explicit return-to-Windows hotkey (e.g. Ctrl+Alt+Q)."""
        if self.state != ControlState.WINDOWS_ACTIVE:
            return self._transition(
                ControlState.WINDOWS_ACTIVE,
                "hotkey_return_windows",
                now_ms,
                emit_release_all=True,
            )
        return None

    def on_escape_pressed(self, now_ms: int) -> Optional[TransitionEvent]:
        """
        Emergency recovery detector: pressing Escape 3 times within emergency_esc_window_ms
        unconditionally returns control to WINDOWS_ACTIVE even if Bluetooth is hung or disconnected.
        """
        if not self.config.emergency_triple_esc_enabled:
            return None
        window = self.config.emergency_esc_window_ms
        self._esc_timestamps_ms = [t for t in self._esc_timestamps_ms if (now_ms - t) <= window]
        self._esc_timestamps_ms.append(now_ms)
        if len(self._esc_timestamps_ms) >= 3:
            self._esc_timestamps_ms.clear()
            if self.state != ControlState.WINDOWS_ACTIVE:
                return self._transition(
                    ControlState.WINDOWS_ACTIVE,
                    "emergency_triple_escape",
                    now_ms,
                    emit_release_all=True,
                )
        return None

    def force_windows_recovery(self, reason: str, now_ms: int) -> TransitionEvent:
        """Unconditionally restore WINDOWS_ACTIVE state (used on shutdown, queue overflow, or watchdog)."""
        return self._transition(
            ControlState.WINDOWS_ACTIVE,
            reason=reason,
            now_ms=now_ms,
            emit_release_all=True,
        )

    def _is_at_active_edge(self, x: int, y: int) -> bool:
        bounds = self.virtual_bounds
        thresh = self.config.edge_threshold_px
        dead = self.config.corner_deadzone_px
        edge = self.config.active_edge

        if edge == "right":
            in_corner = (y - bounds.top < dead) or (bounds.bottom - y < dead)
            return (not in_corner) and (x >= bounds.right - 1 - thresh)
        if edge == "left":
            in_corner = (y - bounds.top < dead) or (bounds.bottom - y < dead)
            return (not in_corner) and (x <= bounds.left + thresh)
        if edge == "top":
            in_corner = (x - bounds.left < dead) or (bounds.right - x < dead)
            return (not in_corner) and (y <= bounds.top + thresh)
        if edge == "bottom":
            in_corner = (x - bounds.left < dead) or (bounds.right - x < dead)
            return (not in_corner) and (y >= bounds.bottom - 1 - thresh)
        return False

    def _enter_phone_cursor_from_windows(self, x: int, y: int) -> None:
        bounds = self.virtual_bounds
        # Park cursor at least 64px inside the screen boundary so relative touchpad movement
        # in all 4 directions (including outward toward the active edge) is never screen-clamped by Windows
        inward = max(64, self.config.edge_threshold_px + 64)
        edge = self.config.active_edge
        if edge == "right":
            self.windows_anchor_pos = (bounds.right - inward, y)
            self.phone_cursor_x = 8
            rel_y = (y - bounds.top) / max(1, bounds.height)
            self.phone_cursor_y = int(rel_y * self.config.virtual_phone_height)
        elif edge == "left":
            self.windows_anchor_pos = (bounds.left + inward, y)
            self.phone_cursor_x = self.config.virtual_phone_width - 8
            rel_y = (y - bounds.top) / max(1, bounds.height)
            self.phone_cursor_y = int(rel_y * self.config.virtual_phone_height)
        elif edge == "top":
            self.windows_anchor_pos = (x, bounds.top + inward)
            rel_x = (x - bounds.left) / max(1, bounds.width)
            self.phone_cursor_x = int(rel_x * self.config.virtual_phone_width)
            self.phone_cursor_y = self.config.virtual_phone_height - 8
        elif edge == "bottom":
            self.windows_anchor_pos = (x, bounds.bottom - inward)
            rel_x = (x - bounds.left) / max(1, bounds.width)
            self.phone_cursor_x = int(rel_x * self.config.virtual_phone_width)
            self.phone_cursor_y = 8

    def _update_windows_return_pos_from_phone(self) -> None:
        """Map the phone cursor exit position proportionally back to the Windows screen edge (Samsung Multi Control style)."""
        bounds = self.virtual_bounds
        margin = max(4, self.config.edge_threshold_px + 2)
        edge = self.config.active_edge
        rel_y = self.phone_cursor_y / max(1, self.config.virtual_phone_height)
        rel_x = self.phone_cursor_x / max(1, self.config.virtual_phone_width)
        win_y = max(bounds.top + self.config.corner_deadzone_px, min(bounds.bottom - self.config.corner_deadzone_px, bounds.top + int(rel_y * bounds.height)))
        win_x = max(bounds.left + self.config.corner_deadzone_px, min(bounds.right - self.config.corner_deadzone_px, bounds.left + int(rel_x * bounds.width)))
        if edge == "right":
            self.windows_anchor_pos = (bounds.right - margin, win_y)
        elif edge == "left":
            self.windows_anchor_pos = (bounds.left + margin, win_y)
        elif edge == "top":
            self.windows_anchor_pos = (win_x, bounds.top + margin)
        elif edge == "bottom":
            self.windows_anchor_pos = (win_x, bounds.bottom - margin)

    def _is_at_return_edge(self) -> bool:
        edge = self.config.active_edge
        if edge == "right":
            return self.phone_cursor_x <= 0
        if edge == "left":
            return self.phone_cursor_x >= self.config.virtual_phone_width
        if edge == "top":
            return self.phone_cursor_y >= self.config.virtual_phone_height
        if edge == "bottom":
            return self.phone_cursor_y <= 0
        return False

    def _is_pushing_return_edge(self, dx: int, dy: int) -> bool:
        edge = self.config.active_edge
        if edge == "right":
            return self.phone_cursor_x <= 0 and dx < 0
        if edge == "left":
            return self.phone_cursor_x >= self.config.virtual_phone_width and dx > 0
        if edge == "top":
            return self.phone_cursor_y >= self.config.virtual_phone_height and dy > 0
        if edge == "bottom":
            return self.phone_cursor_y <= 0 and dy < 0
        return False

    def _transition(
        self,
        new_state: ControlState,
        reason: str,
        now_ms: int,
        emit_release_all: bool = False,
    ) -> TransitionEvent:
        prev = self.state
        self.state = new_state
        if new_state != ControlState.EDGE_DWELL:
            self._dwell_start_ms = None
        self._return_dwell_start_ms = None
        if prev != new_state and (prev == ControlState.PHONE_ACTIVE or new_state == ControlState.PHONE_ACTIVE):
            self._last_switch_ms = now_ms
        return TransitionEvent(
            previous_state=prev,
            new_state=new_state,
            reason=reason,
            timestamp_ms=now_ms,
            emit_release_all=emit_release_all,
        )
