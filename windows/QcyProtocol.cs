using System.Text;

namespace QcyT13Anc2Control;

public enum AncMode : byte
{
    Unknown = 0x00,
    AncOn = 0x01,
    AncOff = 0x02,
    Transparent = 0x03
}

public sealed record EqBand(ushort FrequencyHz, short GainCentiDb, ushort QCenti);

public sealed record EqPreset(byte Id, string Name, short PreGainCentiDb, IReadOnlyList<EqBand> Bands);

public sealed class EarbudState
{
    public string DeviceName { get; set; } = "QCY T13 ANC2";
    public int? LeftBattery { get; set; }
    public bool LeftCharging { get; set; }
    public int? RightBattery { get; set; }
    public bool RightCharging { get; set; }
    public int? CaseBattery { get; set; }
    public bool CaseCharging { get; set; }
    public AncMode AncMode { get; set; } = AncMode.Unknown;
    public bool? GameModeEnabled { get; set; }
    public bool? SleepModeEnabled { get; set; }
    public byte ActiveEqId { get; set; } = 0x00;
    public short ActiveEqPreGainCentiDb { get; set; } = -480;
    public List<EqBand> ActiveEqBands { get; set; } = [];
    public DateTime LastUpdated { get; set; } = DateTime.MinValue;
}

public static class QcyProtocol
{
    public static readonly Guid ServiceUuid = new("0000a002-0000-1000-8000-00805f9b34fb");
    public static readonly Guid WriteCharUuid = new("00000001-0000-1000-8000-00805f9b34fb");
    public static readonly Guid NotifyCharUuid = new("00000002-0000-1000-8000-00805f9b34fb");

    public static readonly ushort[] CustomFrequencies = [30, 60, 200, 300, 500, 1800, 2600, 6500, 12000];

    // Exact parametric DSP payloads captured from QCY T13 ANC2
    public static readonly IReadOnlyList<EqPreset> Presets =
    [
        new(0x01, "Predefinido", -480, [
            new(30, -150, 100),
            new(60, 100, 100),
            new(200, -550, 150),
            new(300, -250, 150),
            new(500, -150, 150),
            new(1800, 100, 120),
            new(2600, 370, 70),
            new(6500, 150, 70),
            new(12000, 250, 70)
        ]),
        new(0x02, "Popular", -480, [
            new(30, -150, 100),
            new(60, -200, 60),
            new(200, -800, 100),
            new(300, -250, 150),
            new(500, -150, 150),
            new(1800, 100, 120),
            new(2600, 370, 70),
            new(6500, 150, 70),
            new(12000, 250, 70)
        ]),
        new(0x03, "Bass Pesado", -480, [
            new(60, 500, 30),
            new(200, -450, 150),
            new(300, -200, 150),
            new(500, -150, 150)
        ]),
        new(0x04, "Rock", -480, [
            new(60, 500, 30),
            new(200, -600, 100),
            new(300, -200, 100),
            new(500, -300, 70),
            new(2600, 400, 60),
            new(6500, 240, 70)
        ]),
        new(0xFF, "Flat (Neutro)", 0, [
            new(30, 0, 100),
            new(60, 0, 100),
            new(200, 0, 100),
            new(300, 0, 100),
            new(500, 0, 100),
            new(1800, 0, 100),
            new(2600, 0, 100),
            new(6500, 0, 100),
            new(12000, 0, 100)
        ])
    ];

    public static byte[] BuildRcspFrame(byte flags, byte opCode, byte[] payload)
    {
        var frame = new byte[8 + payload.Length];
        frame[0] = 0xFE;
        frame[1] = 0xDC;
        frame[2] = 0xBA;
        frame[3] = flags;
        frame[4] = opCode;
        frame[5] = (byte)((payload.Length >> 8) & 0xFF);
        frame[6] = (byte)(payload.Length & 0xFF);
        Buffer.BlockCopy(payload, 0, frame, 7, payload.Length);
        frame[^1] = 0xEF;
        return frame;
    }

    public static byte[] BuildTargetInfoHandshake(byte sn)
    {
        return BuildRcspFrame(0xC0, 0x03, [sn, 0xFF, 0xFF, 0xFF, 0xFF, 0x00]);
    }

    public static byte[] BuildStatusPoll(byte sn, uint mask = 0x00000D21)
    {
        var payload = new byte[]
        {
            sn,
            (byte)((mask >> 24) & 0xFF),
            (byte)((mask >> 16) & 0xFF),
            (byte)((mask >> 8) & 0xFF),
            (byte)(mask & 0xFF)
        };
        return BuildRcspFrame(0xC0, 0xC1, payload);
    }

    public static byte[] BuildSetAncMode(byte sn, AncMode mode)
    {
        var payload = new byte[]
        {
            sn,
            0x09, // TLV length
            0x0B, // TLV type: NoiseMode / ANC
            (byte)mode,
            0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
        };
        return BuildRcspFrame(0xC0, 0xC0, payload);
    }

    public static byte[] BuildSetGameMode(byte sn, bool enabled)
    {
        // TLV 0x05: 0x02 = Game Mode ON, 0x01 = Game Mode OFF
        return BuildRcspFrame(0xC0, 0xC0, [sn, 0x02, 0x05, (byte)(enabled ? 0x02 : 0x01)]);
    }

    public static byte[] BuildSetSleepMode(byte sn, bool enabled)
    {
        // TLV 0x0A: 0x01 = Sleep Mode ON, 0x02 = Sleep Mode OFF
        return BuildRcspFrame(0xC0, 0xC0, [sn, 0x02, 0x0A, (byte)(enabled ? 0x01 : 0x02)]);
    }

    public static byte[] BuildQueryEq(byte sn)
    {
        return BuildRcspFrame(0xC0, 0xFF, [sn, 0xFE, 0x01, 0x20]);
    }

    public static byte[] BuildSetEq(byte sn, byte presetId, short preGainCentiDb, IReadOnlyList<EqBand> bands)
    {
        int subLen = 3 + bands.Count * 6;
        var payload = new byte[1 + 2 + subLen];
        int p = 0;
        payload[p++] = sn;
        payload[p++] = 0x20;
        payload[p++] = (byte)subLen;
        payload[p++] = presetId;
        WriteInt16LE(payload, ref p, preGainCentiDb);

        foreach (var b in bands)
        {
            WriteUInt16LE(payload, ref p, b.FrequencyHz);
            WriteInt16LE(payload, ref p, b.GainCentiDb);
            WriteUInt16LE(payload, ref p, b.QCenti);
        }

        return BuildRcspFrame(0xC0, 0xFF, payload);
    }

    public static bool TryParseFrame(byte[] frame, EarbudState state, out string summary)
    {
        summary = string.Empty;
        if (frame.Length < 8 || frame[0] != 0xFE || frame[1] != 0xDC || frame[2] != 0xBA || frame[^1] != 0xEF)
            return false;

        byte flags = frame[3];
        byte opCode = frame[4];
        int len = (frame[5] << 8) | frame[6];
        if (frame.Length != len + 8)
            return false;

        var payload = frame.AsSpan(7, len);
        bool isResponse = (flags & 0x80) == 0;

        if (opCode == 0xC1 && isResponse && payload.Length >= 2)
        {
            // payload[0] = status (0x00 = ok), payload[1] = sn, rest = TLV records
            ParseStatusTlvs(payload[2..], state);
            state.LastUpdated = DateTime.Now;
            summary = $"Status OK | E:{FmtBat(state.LeftBattery, state.LeftCharging)} D:{FmtBat(state.RightBattery, state.RightCharging)} Case:{FmtBat(state.CaseBattery, state.CaseCharging)} | ANC:{state.AncMode} | Jogo:{FmtBool(state.GameModeEnabled)} | Sono:{FmtBool(state.SleepModeEnabled)}";
            return true;
        }

        if (opCode == 0xFF && isResponse && payload.Length >= 7 && payload[2] == 0x20)
        {
            // Response to FE 01 20 (EQ query)
            // [status][sn][0x20][subLen][presetId][preGain_i16LE][bands...]
            byte subLen = payload[3];
            if (payload.Length >= 4 + subLen && subLen >= 3)
            {
                state.ActiveEqId = payload[4];
                state.ActiveEqPreGainCentiDb = ReadInt16LE(payload, 5);
                var bands = new List<EqBand>();
                int pos = 7;
                while (pos + 6 <= 4 + subLen)
                {
                    ushort freq = ReadUInt16LE(payload, pos);
                    short gain = ReadInt16LE(payload, pos + 2);
                    ushort q = ReadUInt16LE(payload, pos + 4);
                    bands.Add(new EqBand(freq, gain, q));
                    pos += 6;
                }
                state.ActiveEqBands = bands;
                state.LastUpdated = DateTime.Now;
                summary = $"EQ lido | Preset=0x{state.ActiveEqId:X2} ({GetEqName(state.ActiveEqId)}), {bands.Count} bandas";
                return true;
            }
        }

        if (opCode == 0xC0 && isResponse)
        {
            summary = $"ACK C0 (status=0x{(payload.Length > 0 ? payload[0] : 0xFF):X2})";
            return true;
        }

        if (opCode == 0xFF && isResponse)
        {
            summary = $"ACK FF (status=0x{(payload.Length > 0 ? payload[0] : 0xFF):X2})";
            return true;
        }

        return false;
    }

    private static void ParseStatusTlvs(ReadOnlySpan<byte> data, EarbudState state)
    {
        int i = 0;
        while (i + 2 <= data.Length)
        {
            int tlvLen = data[i];
            if (tlvLen < 1 || i + 1 + tlvLen > data.Length)
                break;

            byte type = data[i + 1];
            var val = data.Slice(i + 2, tlvLen - 1);

            switch (type)
            {
                case 0x00 when val.Length >= 3:
                    // Battery bytes: bit7 = charging, bits0..6 = percentage (0..100)
                    DecodeBatteryByte(val[0], out var lPct, out var lChg);
                    DecodeBatteryByte(val[1], out var rPct, out var rChg);
                    DecodeBatteryByte(val[2], out var cPct, out var cChg);
                    state.LeftBattery = lPct;
                    state.LeftCharging = lChg;
                    state.RightBattery = rPct;
                    state.RightCharging = rChg;
                    state.CaseBattery = cPct > 0 || cChg ? cPct : null;
                    state.CaseCharging = cChg;
                    break;

                case 0x01 when val.Length > 0:
                    var name = Encoding.UTF8.GetString(val).Trim('\0', ' ');
                    if (!string.IsNullOrWhiteSpace(name))
                        state.DeviceName = name;
                    break;

                case 0x05 when val.Length >= 1:
                    // 0x02 = Game Mode ON, 0x01 = OFF
                    state.GameModeEnabled = val[0] == 0x02;
                    break;

                case 0x0A when val.Length >= 1:
                    // 0x01 = Sleep Mode ON, 0x02 = OFF
                    state.SleepModeEnabled = val[0] == 0x01;
                    break;

                case 0x0B when val.Length >= 1:
                    state.AncMode = val[0] switch
                    {
                        0x01 => AncMode.AncOn,
                        0x02 => AncMode.AncOff,
                        0x03 => AncMode.Transparent,
                        _ => AncMode.Unknown
                    };
                    break;
            }

            i += 1 + tlvLen;
        }
    }

    private static void DecodeBatteryByte(byte raw, out int? pct, out bool charging)
    {
        charging = (raw & 0x80) != 0;
        int val = raw & 0x7F;
        pct = val is >= 0 and <= 100 ? val : null;
    }

    public static string GetEqName(byte id) => id switch
    {
        0x01 => "Predefinido",
        0x02 => "Popular",
        0x03 => "Bass Pesado",
        0x04 => "Rock",
        0xFF => "Personalizado",
        _ => $"Preset 0x{id:X2}"
    };

    private static string FmtBat(int? pct, bool chg) =>
        pct is null ? "--" : $"{pct}%{(chg ? "⚡" : "")}";

    private static string FmtBool(bool? val) =>
        val is null ? "--" : (val.Value ? "ON" : "OFF");

    private static void WriteUInt16LE(byte[] buf, ref int pos, ushort value)
    {
        buf[pos++] = (byte)(value & 0xFF);
        buf[pos++] = (byte)((value >> 8) & 0xFF);
    }

    private static void WriteInt16LE(byte[] buf, ref int pos, short value)
    {
        buf[pos++] = (byte)(value & 0xFF);
        buf[pos++] = (byte)((value >> 8) & 0xFF);
    }

    private static ushort ReadUInt16LE(ReadOnlySpan<byte> buf, int pos) =>
        (ushort)(buf[pos] | (buf[pos + 1] << 8));

    private static short ReadInt16LE(ReadOnlySpan<byte> buf, int pos) =>
        (short)(buf[pos] | (buf[pos + 1] << 8));

    public static string ToHex(ReadOnlySpan<byte> data) =>
        Convert.ToHexString(data);
}

public sealed class RcspFrameAssembler
{
    private readonly List<byte> _buf = new(128);

    public IEnumerable<byte[]> Feed(byte[] chunk)
    {
        _buf.AddRange(chunk);
        var results = new List<byte[]>();

        while (_buf.Count >= 8)
        {
            int start = FindHeader();
            if (start < 0)
            {
                // Keep last 2 bytes in case header spans chunks
                if (_buf.Count > 2)
                    _buf.RemoveRange(0, _buf.Count - 2);
                break;
            }
            if (start > 0)
                _buf.RemoveRange(0, start);

            if (_buf.Count < 7)
                break;

            int payloadLen = (_buf[5] << 8) | _buf[6];
            int totalLen = payloadLen + 8;

            if (payloadLen > 512)
            {
                // Corrupt header, skip 3 bytes
                _buf.RemoveRange(0, 3);
                continue;
            }

            if (_buf.Count < totalLen)
                break;

            if (_buf[totalLen - 1] == 0xEF)
            {
                var frame = _buf.GetRange(0, totalLen).ToArray();
                _buf.RemoveRange(0, totalLen);
                results.Add(frame);
            }
            else
            {
                _buf.RemoveRange(0, 3);
            }
        }

        return results;
    }

    public void Reset() => _buf.Clear();

    private int FindHeader()
    {
        for (int i = 0; i <= _buf.Count - 3; i++)
        {
            if (_buf[i] == 0xFE && _buf[i + 1] == 0xDC && _buf[i + 2] == 0xBA)
                return i;
        }
        return -1;
    }
}
