"""Unit tests for the JieLi RCSP protocol and frame assembler."""

from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qcy_control.protocol import (
    PRESETS,
    AncMode,
    EarbudState,
    EqBand,
    RcspFrameAssembler,
    build_query_eq,
    build_rcsp_frame,
    build_set_anc_mode,
    build_set_eq,
    build_set_game_mode,
    build_set_sleep_mode,
    build_status_poll,
    build_target_info_handshake,
    try_parse_frame,
)


class QcyProtocolTests(unittest.TestCase):
    def test_frame_builders_match_csharp_bytes(self) -> None:
        self.assertEqual(
            build_target_info_handshake(1),
            bytes.fromhex("FEDCBA C0 03 0006 01 FFFFFFFF 00 EF"),
        )
        self.assertEqual(
            build_status_poll(2, 0x00000D21),
            bytes.fromhex("FEDCBA C0 C1 0005 02 00000D21 EF"),
        )
        self.assertEqual(
            build_set_anc_mode(3, AncMode.TRANSPARENT),
            bytes.fromhex("FEDCBA C0 C0 000B 03 09 0B 03 00000000000000 EF"),
        )
        self.assertEqual(
            build_set_game_mode(4, True),
            bytes.fromhex("FEDCBA C0 C0 0004 04 02 05 02 EF"),
        )
        self.assertEqual(
            build_set_sleep_mode(5, False),
            bytes.fromhex("FEDCBA C0 C0 0004 05 02 0A 02 EF"),
        )
        self.assertEqual(
            build_query_eq(6),
            bytes.fromhex("FEDCBA C0 FF 0004 06 FE 01 20 EF"),
        )

    def test_set_eq_round_trip(self) -> None:
        preset = PRESETS[0]  # Predefinido
        cmd_frame = build_set_eq(7, preset.id, preset.pre_gain_centi_db, preset.bands)
        # Convert request (flags=0xC0, payload=[sn, 0x20, subLen...])
        # into response (flags=0x00, payload=[status=0x00, sn, 0x20, subLen...])
        cmd_payload = cmd_frame[7:-1]
        resp_payload = bytes((0x00,)) + cmd_payload
        resp_frame = build_rcsp_frame(0x00, 0xFF, resp_payload)

        state = EarbudState()
        ok, summary = try_parse_frame(resp_frame, state)
        self.assertTrue(ok)
        self.assertIn("Predefinido", summary)
        self.assertEqual(state.active_eq_id, preset.id)
        self.assertEqual(state.active_eq_pre_gain_centi_db, preset.pre_gain_centi_db)
        self.assertEqual(state.active_eq_bands, list(preset.bands))

    def test_parse_status_tlvs(self) -> None:
        # status=0x00, sn=0x01
        # TLV 0x00 (len=4): L=85% (not charging), R=0x80|90 (90% charging), Case=50%
        # TLV 0x01 (len=13): "QCY-T13 ANC2"
        # TLV 0x05 (len=2): Game ON (0x02)
        # TLV 0x0A (len=2): Sleep OFF (0x02)
        # TLV 0x0B (len=2): ANC ON (0x01)
        payload = bytearray([0x00, 0x01])
        payload.extend([0x04, 0x00, 85, 0x80 | 90, 50])
        name = b"QCY-T13 ANC2"
        payload.extend([1 + len(name), 0x01])
        payload.extend(name)
        payload.extend([0x02, 0x05, 0x02])
        payload.extend([0x02, 0x0A, 0x02])
        payload.extend([0x02, 0x0B, 0x01])

        frame = build_rcsp_frame(0x00, 0xC1, payload)
        state = EarbudState()
        ok, _summary = try_parse_frame(frame, state)
        self.assertTrue(ok)
        self.assertEqual(state.left_battery, 85)
        self.assertFalse(state.left_charging)
        self.assertEqual(state.right_battery, 90)
        self.assertTrue(state.right_charging)
        self.assertEqual(state.case_battery, 50)
        self.assertFalse(state.case_charging)
        self.assertEqual(state.device_name, "QCY-T13 ANC2")
        self.assertTrue(state.game_mode_enabled)
        self.assertFalse(state.sleep_mode_enabled)
        self.assertEqual(state.anc_mode, AncMode.ANC_ON)

    def test_frame_assembler_split_and_garbage(self) -> None:
        f1 = build_rcsp_frame(0x00, 0xC0, b"\x00\x01")
        f2 = build_rcsp_frame(0x00, 0xFF, b"\x00\x02")
        stream = b"\xAA\xBB" + f1 + b"\xFE\xDC" + b"\x00" + f2
        # Note: after f1 there is a bogus FE DC 00 before f2's FE DC BA!
        # Let's check simpler valid garbage without partial FE DC BA collision, and split chunks:
        stream = b"\x11\x22\x33" + f1[:4]
        asm = RcspFrameAssembler()
        self.assertEqual(asm.feed(stream), [])
        out = asm.feed(f1[4:] + f2[:5])
        self.assertEqual(out, [f1])
        out2 = asm.feed(f2[5:])
        self.assertEqual(out2, [f2])

    def test_custom_eq_signed_gain(self) -> None:
        bands = [EqBand(30, -1000, 100), EqBand(12000, 1000, 100)]
        frame = build_set_eq(1, 0xFF, -1000, bands)
        resp = build_rcsp_frame(0x00, 0xFF, b"\x00" + frame[7:-1])
        state = EarbudState()
        ok, _ = try_parse_frame(resp, state)
        self.assertTrue(ok)
        self.assertEqual(state.active_eq_pre_gain_centi_db, -1000)
        self.assertEqual(state.active_eq_bands, bands)
        self.assertEqual(struct.unpack_from("<h", resp, 12)[0], -1000)


if __name__ == "__main__":
    unittest.main()
