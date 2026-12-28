"""JieLi RCSP BLE protocol definitions, frame builder, and parser for QCY T13 ANC2."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
import struct


SERVICE_UUID = "0000a002-0000-1000-8000-00805f9b34fb"
WRITE_CHAR_UUID = "00000001-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID = "00000002-0000-1000-8000-00805f9b34fb"

CUSTOM_FREQUENCIES: tuple[int, ...] = (30, 60, 200, 300, 500, 1800, 2600, 6500, 12000)


class AncMode(IntEnum):
    UNKNOWN = 0x00
    ANC_ON = 0x01
    ANC_OFF = 0x02
    TRANSPARENT = 0x03


@dataclass(frozen=True, slots=True)
class EqBand:
    frequency_hz: int
    gain_centi_db: int
    q_centi: int


@dataclass(frozen=True, slots=True)
class EqPreset:
    id: int
    name: str
    pre_gain_centi_db: int
    bands: tuple[EqBand, ...]


@dataclass
class EarbudState:
    device_name: str = "QCY T13 ANC2"
    left_battery: int | None = None
    left_charging: bool = False
    right_battery: int | None = None
    right_charging: bool = False
    case_battery: int | None = None
    case_charging: bool = False
    anc_mode: AncMode = AncMode.UNKNOWN
    game_mode_enabled: bool | None = None
    sleep_mode_enabled: bool | None = None
    active_eq_id: int = 0x00
    active_eq_pre_gain_centi_db: int = -480
    active_eq_bands: list[EqBand] = field(default_factory=list)
    last_updated: datetime | None = None


# Exact parametric DSP payloads captured from QCY T13 ANC2
PRESETS: tuple[EqPreset, ...] = (
    EqPreset(
        0x01,
        "Predefinido",
        -480,
        (
            EqBand(30, -150, 100),
            EqBand(60, 100, 100),
            EqBand(200, -550, 150),
            EqBand(300, -250, 150),
            EqBand(500, -150, 150),
            EqBand(1800, 100, 120),
            EqBand(2600, 370, 70),
            EqBand(6500, 150, 70),
            EqBand(12000, 250, 70),
        ),
    ),
    EqPreset(
        0x02,
        "Popular",
        -480,
        (
            EqBand(30, -150, 100),
            EqBand(60, -200, 60),
            EqBand(200, -800, 100),
            EqBand(300, -250, 150),
            EqBand(500, -150, 150),
            EqBand(1800, 100, 120),
            EqBand(2600, 370, 70),
            EqBand(6500, 150, 70),
            EqBand(12000, 250, 70),
        ),
    ),
    EqPreset(
        0x03,
        "Bass Pesado",
        -480,
        (
            EqBand(60, 500, 30),
            EqBand(200, -450, 150),
            EqBand(300, -200, 150),
            EqBand(500, -150, 150),
        ),
    ),
    EqPreset(
        0x04,
        "Rock",
        -480,
        (
            EqBand(60, 500, 30),
            EqBand(200, -600, 100),
            EqBand(300, -200, 100),
            EqBand(500, -300, 70),
            EqBand(2600, 400, 60),
            EqBand(6500, 240, 70),
        ),
    ),
    EqPreset(
        0xFF,
        "Flat (Neutro)",
        0,
        tuple(EqBand(freq, 0, 100) for freq in CUSTOM_FREQUENCIES),
    ),
)

_EQ_NAMES: dict[int, str] = {
    0x01: "Predefinido",
    0x02: "Popular",
    0x03: "Bass Pesado",
    0x04: "Rock",
    0xFF: "Personalizado",
}


def get_eq_name(preset_id: int) -> str:
    return _EQ_NAMES.get(preset_id, f"Preset 0x{preset_id:02X}")


def format_anc_short(mode: AncMode) -> str:
    if mode == AncMode.ANC_ON:
        return "ANC ON"
    if mode == AncMode.TRANSPARENT:
        return "Transparente"
    if mode == AncMode.ANC_OFF:
        return "ANC OFF"
    return "--"


def build_rcsp_frame(flags: int, op_code: int, payload: bytes | bytearray) -> bytes:
    """Wrap an RCSP payload into a FE DC BA ... EF frame."""
    length = len(payload)
    header = bytes((0xFE, 0xDC, 0xBA, flags & 0xFF, op_code & 0xFF, (length >> 8) & 0xFF, length & 0xFF))
    return header + bytes(payload) + b"\xEF"


def build_target_info_handshake(sn: int) -> bytes:
    return build_rcsp_frame(0xC0, 0x03, bytes((sn & 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00)))


def build_status_poll(sn: int, mask: int = 0x00000D21) -> bytes:
    payload = struct.pack(">BI", sn & 0xFF, mask & 0xFFFFFFFF)
    return build_rcsp_frame(0xC0, 0xC1, payload)


def build_set_anc_mode(sn: int, mode: AncMode) -> bytes:
    payload = bytes((sn & 0xFF, 0x09, 0x0B, int(mode) & 0xFF, 0, 0, 0, 0, 0, 0, 0))
    return build_rcsp_frame(0xC0, 0xC0, payload)


def build_set_game_mode(sn: int, enabled: bool) -> bytes:
    # TLV 0x05: 0x02 = Game Mode ON, 0x01 = Game Mode OFF
    return build_rcsp_frame(0xC0, 0xC0, bytes((sn & 0xFF, 0x02, 0x05, 0x02 if enabled else 0x01)))


def build_set_sleep_mode(sn: int, enabled: bool) -> bytes:
    # TLV 0x0A: 0x01 = Sleep Mode ON, 0x02 = Sleep Mode OFF
    return build_rcsp_frame(0xC0, 0xC0, bytes((sn & 0xFF, 0x02, 0x0A, 0x01 if enabled else 0x02)))


def build_query_eq(sn: int) -> bytes:
    return build_rcsp_frame(0xC0, 0xFF, bytes((sn & 0xFF, 0xFE, 0x01, 0x20)))


def build_set_eq(sn: int, preset_id: int, pre_gain_centi_db: int, bands: list[EqBand] | tuple[EqBand, ...]) -> bytes:
    sub_len = 3 + len(bands) * 6
    parts = [struct.pack("<BBBBh", sn & 0xFF, 0x20, sub_len & 0xFF, preset_id & 0xFF, pre_gain_centi_db)]
    for band in bands:
        parts.append(struct.pack("<HhH", band.frequency_hz, band.gain_centi_db, band.q_centi))
    return build_rcsp_frame(0xC0, 0xFF, b"".join(parts))


def _decode_battery_byte(raw: int) -> tuple[int | None, bool]:
    charging = (raw & 0x80) != 0
    val = raw & 0x7F
    pct = val if 0 <= val <= 100 else None
    return pct, charging


def _fmt_bat(pct: int | None, chg: bool) -> str:
    if pct is None:
        return "--"
    return f"{pct}%{'⚡' if chg else ''}"


def _fmt_bool(val: bool | None) -> str:
    if val is None:
        return "--"
    return "ON" if val else "OFF"


def _parse_status_tlvs(data: bytes, state: EarbudState) -> None:
    i = 0
    n = len(data)
    while i + 2 <= n:
        tlv_len = data[i]
        if tlv_len < 1 or i + 1 + tlv_len > n:
            break

        tlv_type = data[i + 1]
        val = data[i + 2 : i + 1 + tlv_len]

        if tlv_type == 0x00 and len(val) >= 3:
            l_pct, l_chg = _decode_battery_byte(val[0])
            r_pct, r_chg = _decode_battery_byte(val[1])
            c_pct, c_chg = _decode_battery_byte(val[2])
            state.left_battery = l_pct
            state.left_charging = l_chg
            state.right_battery = r_pct
            state.right_charging = r_chg
            state.case_battery = c_pct if (c_pct is not None and (c_pct > 0 or c_chg)) else None
            state.case_charging = c_chg
        elif tlv_type == 0x01 and len(val) > 0:
            name = val.decode("utf-8", errors="replace").strip("\x00 ")
            if name:
                state.device_name = name
        elif tlv_type == 0x05 and len(val) >= 1:
            state.game_mode_enabled = val[0] == 0x02
        elif tlv_type == 0x0A and len(val) >= 1:
            state.sleep_mode_enabled = val[0] == 0x01
        elif tlv_type == 0x0B and len(val) >= 1:
            try:
                state.anc_mode = AncMode(val[0])
            except ValueError:
                state.anc_mode = AncMode.UNKNOWN

        i += 1 + tlv_len


def try_parse_frame(frame: bytes, state: EarbudState) -> tuple[bool, str]:
    """Parse a complete RCSP frame and update ``state`` in place."""
    if len(frame) < 8 or frame[:3] != b"\xFE\xDC\xBA" or frame[-1] != 0xEF:
        return False, ""

    flags = frame[3]
    op_code = frame[4]
    length = (frame[5] << 8) | frame[6]
    if len(frame) != length + 8:
        return False, ""

    payload = frame[7 : 7 + length]
    is_response = (flags & 0x80) == 0

    if op_code == 0xC1 and is_response and len(payload) >= 2:
        _parse_status_tlvs(payload[2:], state)
        state.last_updated = datetime.now()
        summary = (
            f"Status OK | E:{_fmt_bat(state.left_battery, state.left_charging)} "
            f"D:{_fmt_bat(state.right_battery, state.right_charging)} "
            f"Case:{_fmt_bat(state.case_battery, state.case_charging)} | "
            f"ANC:{state.anc_mode.name} | Jogo:{_fmt_bool(state.game_mode_enabled)} | "
            f"Sono:{_fmt_bool(state.sleep_mode_enabled)}"
        )
        return True, summary

    if op_code == 0xFF and is_response and len(payload) >= 7 and payload[2] == 0x20:
        sub_len = payload[3]
        if len(payload) >= 4 + sub_len and sub_len >= 3:
            state.active_eq_id = payload[4]
            (state.active_eq_pre_gain_centi_db,) = struct.unpack_from("<h", payload, 5)
            bands: list[EqBand] = []
            pos = 7
            end = 4 + sub_len
            while pos + 6 <= end:
                freq, gain, q = struct.unpack_from("<HhH", payload, pos)
                bands.append(EqBand(freq, gain, q))
                pos += 6
            state.active_eq_bands = bands
            state.last_updated = datetime.now()
            summary = (
                f"EQ lido | Preset=0x{state.active_eq_id:02X} ({get_eq_name(state.active_eq_id)}), "
                f"{len(bands)} bandas"
            )
            return True, summary

    if op_code in (0xC0, 0xFF) and is_response:
        status = payload[0] if len(payload) > 0 else 0xFF
        return True, f"ACK {op_code:02X} (status=0x{status:02X})"

    return False, ""


def to_hex(data: bytes | bytearray) -> str:
    return data.hex().upper()


class RcspFrameAssembler:
    """Reassembles streamed BLE GATT notification chunks into complete RCSP frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes | bytearray) -> list[bytes]:
        self._buf.extend(chunk)
        results: list[bytes] = []

        while len(self._buf) >= 8:
            start = self._buf.find(b"\xFE\xDC\xBA")
            if start < 0:
                if len(self._buf) > 2:
                    del self._buf[:-2]
                break
            if start > 0:
                del self._buf[:start]

            if len(self._buf) < 7:
                break

            payload_len = (self._buf[5] << 8) | self._buf[6]
            total_len = payload_len + 8

            if payload_len > 512:
                del self._buf[:3]
                continue

            if len(self._buf) < total_len:
                break

            if self._buf[total_len - 1] == 0xEF:
                frame = bytes(self._buf[:total_len])
                del self._buf[:total_len]
                results.append(frame)
            else:
                del self._buf[:3]

        return results
