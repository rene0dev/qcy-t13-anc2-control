using System.IO;
using System.Runtime.InteropServices.WindowsRuntime;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.Advertisement;
using Windows.Devices.Bluetooth.GenericAttributeProfile;
using Windows.Devices.Enumeration;

namespace QcyT13Anc2Control;

public sealed class QcyBleClient : IAsyncDisposable
{
    private readonly SemaphoreSlim _ioLock = new(1, 1);
    private readonly RcspFrameAssembler _assembler = new();
    private readonly EarbudState _state = new();

    private BluetoothLEDevice? _device;
    private GattDeviceService? _service;
    private GattCharacteristic? _writeChar;
    private GattCharacteristic? _notifyChar;
    private GattSession? _session;
    private System.Threading.Timer? _pollTimer;
    private byte _sn = 1;
    private bool _disposed;

    private static readonly string LastMacFile = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "QcyT13Anc2Control",
        "last_mac.txt");

    public bool IsConnected => _device?.ConnectionStatus == BluetoothConnectionStatus.Connected && _writeChar is not null;
    public EarbudState State => _state;
    public ulong? CurrentAddress { get; private set; } = LoadSavedAddress();

    public event Action<bool, string>? ConnectionChanged;
    public event Action<EarbudState>? StateUpdated;
    public event Action<string>? LogMessage;

    public async Task<bool> ConnectAsync(ulong? targetAddress = null, CancellationToken ct = default)
    {
        await DisconnectAsync();
        _assembler.Reset();

        ulong? address = targetAddress ?? CurrentAddress;
        if (address is not null)
        {
            Log($"Tentando conectar diretamente em {FormatMac(address.Value)}...");
            if (await TryConnectAddressAsync(address.Value, ct))
                return true;
        }

        // Check paired/cached BLE devices in Windows matching QCY or service A002
        Log("Verificando dispositivos BLE conhecidos no Windows...");
        var knownCandidates = await FindKnownQcyAddressesAsync(ct);
        foreach (var cand in knownCandidates)
        {
            if (cand == address) continue;
            Log($"Testando dispositivo BLE conhecido: {FormatMac(cand)}...");
            if (await TryConnectAddressAsync(cand, ct))
                return true;
        }

        Log("Escaneando anúncios BLE próximos (8s)...");
        var discovered = await ScanForQcyBleAsync(TimeSpan.FromSeconds(8), ct);
        foreach (var cand in discovered)
        {
            Log($"Testando dispositivo encontrado via scan BLE: {FormatMac(cand)}...");
            if (await TryConnectAddressAsync(cand, ct))
                return true;
        }

        ConnectionChanged?.Invoke(false, "Não encontrado. Feche o app QCY no celular e tente novamente.");
        return false;
    }

    private async Task<List<ulong>> FindKnownQcyAddressesAsync(CancellationToken ct)
    {
        var results = new List<ulong>();
        try
        {
            var devices = await DeviceInformation.FindAllAsync(BluetoothLEDevice.GetDeviceSelector()).AsTask(ct);
            foreach (var info in devices)
            {
                if (string.IsNullOrEmpty(info.Name) ||
                    !info.Name.Contains("QCY", StringComparison.OrdinalIgnoreCase))
                    continue;

                try
                {
                    using var ble = await BluetoothLEDevice.FromIdAsync(info.Id).AsTask(ct);
                    if (ble is not null && !results.Contains(ble.BluetoothAddress))
                        results.Add(ble.BluetoothAddress);
                }
                catch { }
            }
        }
        catch (Exception ex)
        {
            Log($"Aviso ao listar BLE do Windows: {ex.Message}");
        }
        return results;
    }

    private async Task<List<ulong>> ScanForQcyBleAsync(TimeSpan duration, CancellationToken ct)
    {
        var found = new List<ulong>();
        var gate = new object();
        var firstHit = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

        // Also match the 3-byte vendor OUI of any paired QCY Classic device on this PC
        var pairedQcyOuis = await GetPairedQcyOuisAsync(ct);

        var watcher = new BluetoothLEAdvertisementWatcher
        {
            ScanningMode = BluetoothLEScanningMode.Active
        };

        watcher.Received += (_, args) =>
        {
            string localName = args.Advertisement.LocalName ?? string.Empty;
            bool hasA002 = args.Advertisement.ServiceUuids.Any(u => u == QcyProtocol.ServiceUuid);
            bool matchesName = localName.Contains("QCY", StringComparison.OrdinalIgnoreCase);
            bool matchesOui = pairedQcyOuis.Contains(args.BluetoothAddress >> 24);

            if (hasA002 || matchesName || matchesOui)
            {
                bool added = false;
                lock (gate)
                {
                    if (!found.Contains(args.BluetoothAddress))
                    {
                        found.Add(args.BluetoothAddress);
                        added = true;
                    }
                }
                if (added)
                {
                    Log($"Scan BLE viu {FormatMac(args.BluetoothAddress)} (nome='{localName}', RSSI={args.RawSignalStrengthInDBm}, A002={hasA002})");
                    if (hasA002 || matchesName)
                        firstHit.TrySetResult(true);
                }
            }
        };

        watcher.Start();
        try
        {
            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(duration);
            await Task.WhenAny(firstHit.Task, Task.Delay(Timeout.Infinite, timeoutCts.Token));
        }
        catch (OperationCanceledException) { }
        finally
        {
            watcher.Stop();
        }
        return found;
    }

    private async Task<HashSet<ulong>> GetPairedQcyOuisAsync(CancellationToken ct)
    {
        var ouis = new HashSet<ulong>();
        try
        {
            var classic = await DeviceInformation.FindAllAsync(BluetoothDevice.GetDeviceSelector()).AsTask(ct);
            foreach (var info in classic)
            {
                if (!info.Name.Contains("QCY", StringComparison.OrdinalIgnoreCase)) continue;
                try
                {
                    using var bt = await BluetoothDevice.FromIdAsync(info.Id).AsTask(ct);
                    if (bt is not null)
                        ouis.Add(bt.BluetoothAddress >> 24);
                }
                catch { }
            }
        }
        catch { }
        return ouis;
    }

    private async Task<bool> TryConnectAddressAsync(ulong address, CancellationToken ct)
    {
        try
        {
            var device = await BluetoothLEDevice.FromBluetoothAddressAsync(address).AsTask(ct);
            if (device is null)
            {
                Log($"BluetoothLEDevice retornou null para {FormatMac(address)}.");
                return false;
            }

            var servicesResult = await device.GetGattServicesForUuidAsync(
                QcyProtocol.ServiceUuid,
                BluetoothCacheMode.Uncached).AsTask(ct);

            if (servicesResult.Status != GattCommunicationStatus.Success || servicesResult.Services.Count == 0)
            {
                Log($"Serviço A002 indisponível ({servicesResult.Status}, count={servicesResult.Services.Count}).");
                device.Dispose();
                return false;
            }

            var service = servicesResult.Services[0];
            var charsResult = await service.GetCharacteristicsAsync(BluetoothCacheMode.Uncached).AsTask(ct);
            if (charsResult.Status != GattCommunicationStatus.Success)
            {
                Log($"Falha ao listar características GATT ({charsResult.Status}).");
                service.Dispose();
                device.Dispose();
                return false;
            }

            var writeChar = charsResult.Characteristics.FirstOrDefault(c => c.Uuid == QcyProtocol.WriteCharUuid);
            var notifyChar = charsResult.Characteristics.FirstOrDefault(c => c.Uuid == QcyProtocol.NotifyCharUuid);

            if (writeChar is null || notifyChar is null)
            {
                Log("Características 0001/0002 não encontradas no serviço A002.");
                service.Dispose();
                device.Dispose();
                return false;
            }

            // Keep BLE session alive and inspect negotiated MTU
            GattSession? session = null;
            try
            {
                session = await GattSession.FromDeviceIdAsync(device.BluetoothDeviceId).AsTask(ct);
                if (session is not null)
                {
                    session.MaintainConnection = true;
                    Log($"Sessão BLE ativa (MaxPduSize={session.MaxPduSize}).");
                }
            }
            catch (Exception ex)
            {
                Log($"Aviso GattSession: {ex.Message}");
            }

            notifyChar.ValueChanged += OnNotifyValueChanged;
            var cccdStatus = await notifyChar.WriteClientCharacteristicConfigurationDescriptorAsync(
                GattClientCharacteristicConfigurationDescriptorValue.Notify).AsTask(ct);

            if (cccdStatus != GattCommunicationStatus.Success)
            {
                Log($"Falha ao ativar notificações BLE ({cccdStatus}).");
                notifyChar.ValueChanged -= OnNotifyValueChanged;
                session?.Dispose();
                service.Dispose();
                device.Dispose();
                return false;
            }

            _device = device;
            _service = service;
            _writeChar = writeChar;
            _notifyChar = notifyChar;
            _session = session;
            CurrentAddress = address;
            SaveAddress(address);

            _device.ConnectionStatusChanged += OnDeviceConnectionStatusChanged;

            Log($"Conectado ao QCY T13 ANC2 em {FormatMac(address)}!");
            ConnectionChanged?.Invoke(true, $"Conectado ({FormatMac(address)})");

            // Initial handshake + full device info + current EQ
            await SendRawAsync(QcyProtocol.BuildTargetInfoHandshake(NextSn()), ct);
            await Task.Delay(120, ct);
            await SendRawAsync(QcyProtocol.BuildStatusPoll(NextSn(), 0xFFFFFFFF), ct);
            await Task.Delay(180, ct);
            await SendRawAsync(QcyProtocol.BuildQueryEq(NextSn()), ct);

            // Start 5s status/battery poll
            _pollTimer = new System.Threading.Timer(async _ =>
            {
                if (!IsConnected || _disposed) return;
                try
                {
                    await SendRawAsync(QcyProtocol.BuildStatusPoll(NextSn(), 0x00000D21));
                }
                catch (Exception ex)
                {
                    Log($"Erro no poll: {ex.Message}");
                }
            }, null, TimeSpan.FromSeconds(5), TimeSpan.FromSeconds(5));

            return true;
        }
        catch (Exception ex)
        {
            Log($"Erro ao conectar em {FormatMac(address)}: {ex.Message}");
            return false;
        }
    }

    public async Task RefreshNowAsync()
    {
        if (!IsConnected) return;
        await SendRawAsync(QcyProtocol.BuildStatusPoll(NextSn(), 0x00000D21));
        await Task.Delay(120);
        await SendRawAsync(QcyProtocol.BuildQueryEq(NextSn()));
    }

    public async Task SetAncModeAsync(AncMode mode)
    {
        if (!IsConnected) return;
        Log($"Enviando ANC -> {mode}");
        await SendRawAsync(QcyProtocol.BuildSetAncMode(NextSn(), mode));
        await Task.Delay(250);
        await SendRawAsync(QcyProtocol.BuildStatusPoll(NextSn(), 0x00000D21));
    }

    public async Task SetGameModeAsync(bool enabled)
    {
        if (!IsConnected) return;
        Log($"Enviando Modo Jogo -> {(enabled ? "ON" : "OFF")}");
        await SendRawAsync(QcyProtocol.BuildSetGameMode(NextSn(), enabled));
        await Task.Delay(250);
        await SendRawAsync(QcyProtocol.BuildStatusPoll(NextSn(), 0x00000D21));
    }

    public async Task SetSleepModeAsync(bool enabled)
    {
        if (!IsConnected) return;
        Log($"Enviando Modo Sono -> {(enabled ? "ON" : "OFF")}");
        await SendRawAsync(QcyProtocol.BuildSetSleepMode(NextSn(), enabled));
        await Task.Delay(250);
        await SendRawAsync(QcyProtocol.BuildStatusPoll(NextSn(), 0x00000D21));
    }

    public async Task SetEqPresetAsync(EqPreset preset)
    {
        if (!IsConnected) return;
        Log($"Enviando EQ -> {preset.Name} (0x{preset.Id:X2}, {preset.Bands.Count} bandas)");
        var frame = QcyProtocol.BuildSetEq(NextSn(), preset.Id, preset.PreGainCentiDb, preset.Bands);
        await SendRawAsync(frame);
        _state.ActiveEqId = preset.Id;
        _state.ActiveEqPreGainCentiDb = preset.PreGainCentiDb;
        _state.ActiveEqBands = [.. preset.Bands];
        StateUpdated?.Invoke(_state);
        await Task.Delay(200);
        await SendRawAsync(QcyProtocol.BuildQueryEq(NextSn()));
    }

    public async Task SetCustomEqAsync(short preGainCentiDb, IReadOnlyList<EqBand> bands)
    {
        var custom = new EqPreset(0xFF, "Personalizado", preGainCentiDb, bands);
        await SetEqPresetAsync(custom);
    }

    private async Task SendRawAsync(byte[] data, CancellationToken ct = default)
    {
        if (_writeChar is null) return;
        await _ioLock.WaitAsync(ct);
        try
        {
            if (_writeChar is null) return;

            int maxChunk = Math.Max(20, (_session?.MaxPduSize ?? 23) - 3);
            var writeOpt = _writeChar.CharacteristicProperties.HasFlag(GattCharacteristicProperties.Write)
                ? GattWriteOption.WriteWithResponse
                : GattWriteOption.WriteWithoutResponse;

            Log($"TX ({data.Length}B, mtuChunk={maxChunk}): {QcyProtocol.ToHex(data)}");

            for (int offset = 0; offset < data.Length; offset += maxChunk)
            {
                int count = Math.Min(maxChunk, data.Length - offset);
                var slice = data.AsSpan(offset, count).ToArray();
                var status = await _writeChar.WriteValueAsync(slice.AsBuffer(), writeOpt).AsTask(ct);
                if (status != GattCommunicationStatus.Success)
                {
                    Log($"TX falhou em offset {offset}: {status}");
                    break;
                }
                if (offset + count < data.Length)
                    await Task.Delay(20, ct);
            }
        }
        finally
        {
            _ioLock.Release();
        }
    }

    private void OnNotifyValueChanged(GattCharacteristic sender, GattValueChangedEventArgs args)
    {
        try
        {
            var chunk = args.CharacteristicValue.ToArray();
            Log($"RX ({chunk.Length}B): {QcyProtocol.ToHex(chunk)}");

            foreach (var frame in _assembler.Feed(chunk))
            {
                if (QcyProtocol.TryParseFrame(frame, _state, out var summary))
                {
                    Log($"  -> {summary}");
                    StateUpdated?.Invoke(_state);
                }
            }
        }
        catch (Exception ex)
        {
            Log($"Erro ao decodificar RX: {ex.Message}");
        }
    }

    private void OnDeviceConnectionStatusChanged(BluetoothLEDevice sender, object args)
    {
        bool connected = sender.ConnectionStatus == BluetoothConnectionStatus.Connected;
        Log($"Status BLE mudou: {sender.ConnectionStatus}");
        var addrText = CurrentAddress is not null ? FormatMac(CurrentAddress.Value) : "BLE";
        ConnectionChanged?.Invoke(connected, connected ? $"Conectado ({addrText})" : "Desconectado");
    }

    public async Task DisconnectAsync()
    {
        _pollTimer?.Dispose();
        _pollTimer = null;

        if (_notifyChar is not null)
        {
            _notifyChar.ValueChanged -= OnNotifyValueChanged;
            try
            {
                await _notifyChar.WriteClientCharacteristicConfigurationDescriptorAsync(
                    GattClientCharacteristicConfigurationDescriptorValue.None);
            }
            catch { }
            _notifyChar = null;
        }

        _writeChar = null;
        _session?.Dispose();
        _session = null;
        _service?.Dispose();
        _service = null;

        if (_device is not null)
        {
            _device.ConnectionStatusChanged -= OnDeviceConnectionStatusChanged;
            _device.Dispose();
            _device = null;
        }
    }

    private byte NextSn()
    {
        _sn = (byte)((_sn + 1) & 0xFF);
        if (_sn == 0) _sn = 1;
        return _sn;
    }

    private void Log(string msg) => LogMessage?.Invoke($"[{DateTime.Now:HH:mm:ss}] {msg}");

    public static string FormatMac(ulong addr)
    {
        var bytes = BitConverter.GetBytes(addr);
        return $"{bytes[5]:X2}:{bytes[4]:X2}:{bytes[3]:X2}:{bytes[2]:X2}:{bytes[1]:X2}:{bytes[0]:X2}";
    }

    public static bool TryParseMac(string text, out ulong addr)
    {
        addr = 0;
        var clean = text.Replace(":", "").Replace("-", "").Trim();
        return clean.Length == 12 && ulong.TryParse(clean, System.Globalization.NumberStyles.HexNumber, null, out addr);
    }

    private static ulong? LoadSavedAddress()
    {
        try
        {
            if (File.Exists(LastMacFile) && TryParseMac(File.ReadAllText(LastMacFile), out var addr))
                return addr;
        }
        catch { }
        return null;
    }

    private static void SaveAddress(ulong addr)
    {
        try
        {
            var dir = Path.GetDirectoryName(LastMacFile);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(LastMacFile, FormatMac(addr));
        }
        catch { }
    }

    public async ValueTask DisposeAsync()
    {
        _disposed = true;
        await DisconnectAsync();
        _ioLock.Dispose();
    }
}
