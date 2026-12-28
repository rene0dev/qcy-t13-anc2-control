using System.ComponentModel;
using System.Drawing;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using WinForms = System.Windows.Forms;

namespace QcyT13Anc2Control;

public partial class MainWindow : Window
{
    private readonly QcyBleClient _client = new();
    private readonly Dictionary<byte, System.Windows.Controls.Button> _presetButtons = [];
    private readonly List<(ushort Freq, Slider Slider, TextBlock ValueText)> _eqSliders = [];
    private readonly WinForms.NotifyIcon _trayIcon;
    private WinForms.ToolStripMenuItem? _trayGameItem;
    private WinForms.ToolStripMenuItem? _traySleepItem;
    private string _lastEqSignature = string.Empty;
    private bool _exiting;

    public MainWindow()
    {
        InitializeComponent();

        BuildPresetButtons();
        BuildCustomEqSliders();

        _client.ConnectionChanged += OnConnectionChanged;
        _client.StateUpdated += OnStateUpdated;
        _client.LogMessage += OnLogMessage;

        _trayIcon = CreateTrayIcon();
        if (_client.CurrentAddress is not null)
            MacTextBox.Text = QcyBleClient.FormatMac(_client.CurrentAddress.Value);
        Loaded += async (_, _) => await TryConnectFromUiAsync();
    }

    private void BuildPresetButtons()
    {
        foreach (var preset in QcyProtocol.Presets)
        {
            var btn = new System.Windows.Controls.Button
            {
                Content = preset.Name,
                Style = (Style)FindResource("PillButtonStyle"),
                Margin = new Thickness(0, 0, 8, 8),
                IsEnabled = false,
                Tag = preset
            };
            btn.Click += async (_, _) =>
            {
                await _client.SetEqPresetAsync(preset);
                LoadBandsIntoSliders(preset.Bands);
            };
            PresetPanel.Children.Add(btn);
            _presetButtons[preset.Id] = btn;
        }
    }

    private void BuildCustomEqSliders()
    {
        var freqs = QcyProtocol.CustomFrequencies;
        for (int i = 0; i < freqs.Length; i++)
        {
            SlidersGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            var panel = new StackPanel
            {
                HorizontalAlignment = System.Windows.HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Stretch
            };

            var valTxt = new TextBlock
            {
                Text = "0 dB",
                FontSize = 10.5,
                Foreground = (System.Windows.Media.Brush)FindResource("TextSecondaryBrush"),
                HorizontalAlignment = System.Windows.HorizontalAlignment.Center,
                Margin = new Thickness(0, 0, 0, 4)
            };

            var slider = new Slider
            {
                Orientation = System.Windows.Controls.Orientation.Vertical,
                Minimum = -10,
                Maximum = 10,
                Value = 0,
                TickFrequency = 0.5,
                IsSnapToTickEnabled = true,
                Height = 118,
                HorizontalAlignment = System.Windows.HorizontalAlignment.Center
            };
            slider.ValueChanged += (_, e) =>
            {
                valTxt.Text = $"{e.NewValue:+0.0;-0.0;0} dB";
            };

            var freqLabel = freqs[i] >= 1000 ? $"{freqs[i] / 1000.0:0.#}k" : $"{freqs[i]}";
            var freqTxt = new TextBlock
            {
                Text = freqLabel,
                FontSize = 10.5,
                Foreground = (System.Windows.Media.Brush)FindResource("TextSecondaryBrush"),
                HorizontalAlignment = System.Windows.HorizontalAlignment.Center,
                Margin = new Thickness(0, 4, 0, 0)
            };

            panel.Children.Add(valTxt);
            panel.Children.Add(slider);
            panel.Children.Add(freqTxt);

            Grid.SetColumn(panel, i);
            SlidersGrid.Children.Add(panel);
            _eqSliders.Add((freqs[i], slider, valTxt));
        }
    }

    private WinForms.NotifyIcon CreateTrayIcon()
    {
        var bmp = new Bitmap(32, 32);
        using (var g = Graphics.FromImage(bmp))
        {
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.Clear(System.Drawing.Color.Transparent);
            using var bg = new SolidBrush(System.Drawing.Color.FromArgb(255, 26, 30, 39));
            g.FillEllipse(bg, 1, 1, 30, 30);
            using var pen = new System.Drawing.Pen(System.Drawing.Color.FromArgb(255, 255, 122, 24), 3f);
            g.DrawArc(pen, 7, 7, 18, 18, 180, 180);
            using var accent = new SolidBrush(System.Drawing.Color.FromArgb(255, 255, 122, 24));
            g.FillRoundedRectangle(accent, 6, 15, 5, 10, 2);
            g.FillRoundedRectangle(accent, 21, 15, 5, 10, 2);
        }

        var icon = System.Drawing.Icon.FromHandle(bmp.GetHicon());
        var menu = new WinForms.ContextMenuStrip();
        menu.Items.Add("Abrir janela", null, (_, _) => Dispatcher.Invoke(ShowWindow));
        menu.Items.Add(new WinForms.ToolStripSeparator());
        menu.Items.Add("ANC ON", null, async (_, _) => await _client.SetAncModeAsync(AncMode.AncOn));
        menu.Items.Add("Transparente", null, async (_, _) => await _client.SetAncModeAsync(AncMode.Transparent));
        menu.Items.Add("ANC OFF", null, async (_, _) => await _client.SetAncModeAsync(AncMode.AncOff));
        menu.Items.Add(new WinForms.ToolStripSeparator());
        _trayGameItem = new WinForms.ToolStripMenuItem("Modo Jogo") { CheckOnClick = false };
        _trayGameItem.Click += async (_, _) => await _client.SetGameModeAsync(!(_client.State.GameModeEnabled ?? false));
        _traySleepItem = new WinForms.ToolStripMenuItem("Modo Sono") { CheckOnClick = false };
        _traySleepItem.Click += async (_, _) => await _client.SetSleepModeAsync(!(_client.State.SleepModeEnabled ?? false));
        menu.Items.Add(_trayGameItem);
        menu.Items.Add(_traySleepItem);
        menu.Items.Add(new WinForms.ToolStripSeparator());
        foreach (var preset in QcyProtocol.Presets)
        {
            var p = preset;
            menu.Items.Add($"EQ: {p.Name}", null, async (_, _) => await _client.SetEqPresetAsync(p));
        }
        menu.Items.Add(new WinForms.ToolStripSeparator());
        menu.Items.Add("Sair", null, async (_, _) => await ExitAppAsync());

        var ni = new WinForms.NotifyIcon
        {
            Icon = icon,
            Text = "QCY T13 ANC2 Control",
            Visible = true,
            ContextMenuStrip = menu
        };
        ni.DoubleClick += (_, _) => Dispatcher.Invoke(ShowWindow);
        return ni;
    }

    private void ShowWindow()
    {
        Show();
        WindowState = WindowState.Normal;
        Activate();
    }

    protected override void OnClosing(CancelEventArgs e)
    {
        if (!_exiting)
        {
            e.Cancel = true;
            Hide();
            _trayIcon.ShowBalloonTip(1500, "QCY T13 ANC2 Control", "Continua rodando na bandeja do sistema.", WinForms.ToolTipIcon.None);
            return;
        }
        base.OnClosing(e);
    }

    private async Task ExitAppAsync()
    {
        _exiting = true;
        _trayIcon.Visible = false;
        _trayIcon.Dispose();
        await _client.DisposeAsync();
        Dispatcher.Invoke(() => System.Windows.Application.Current.Shutdown());
    }

    private async Task TryConnectFromUiAsync()
    {
        ConnectBtn.IsEnabled = false;
        ConnectBtn.Content = "Conectando...";
        StatusDot.Fill = (System.Windows.Media.Brush)FindResource("WarnBrush");
        StatusText.Text = "Procurando QCY T13 ANC2 via BLE...";

        ulong? addr = QcyBleClient.TryParseMac(MacTextBox.Text, out var parsed) ? parsed : null;
        bool ok = await _client.ConnectAsync(addr);

        ConnectBtn.IsEnabled = true;
        ConnectBtn.Content = ok ? "Reconectar" : "Conectar";
    }

    private void OnConnectionChanged(bool connected, string message)
    {
        Dispatcher.Invoke(() =>
        {
            StatusDot.Fill = (System.Windows.Media.Brush)FindResource(connected ? "SuccessBrush" : "DangerBrush");
            StatusText.Text = message;
            ConnectBtn.Content = connected ? "Reconectar" : "Conectar";
            RefreshBtn.IsEnabled = connected;
            AncOnBtn.IsEnabled = connected;
            AncTransparentBtn.IsEnabled = connected;
            AncOffBtn.IsEnabled = connected;
            GameModeBtn.IsEnabled = connected;
            SleepModeBtn.IsEnabled = connected;
            ApplyCustomEqBtn.IsEnabled = connected;
            foreach (var btn in _presetButtons.Values)
                btn.IsEnabled = connected;

            if (connected && _client.CurrentAddress is not null)
                MacTextBox.Text = QcyBleClient.FormatMac(_client.CurrentAddress.Value);
        });
    }

    private void OnStateUpdated(EarbudState state)
    {
        Dispatcher.Invoke(() =>
        {
            DeviceTitleText.Text = state.DeviceName;
            LastUpdateText.Text = state.LastUpdated == DateTime.MinValue ? "" : $"Atualizado {state.LastUpdated:HH:mm:ss}";

            UpdateBatteryCard(LeftBatText, LeftBatBar, state.LeftBattery, state.LeftCharging);
            UpdateBatteryCard(RightBatText, RightBatBar, state.RightBattery, state.RightCharging);
            UpdateBatteryCard(CaseBatText, CaseBatBar, state.CaseBattery, state.CaseCharging);

            HighlightAnc(state.AncMode);
            HighlightExtraModes(state.GameModeEnabled, state.SleepModeEnabled);
            HighlightEq(state.ActiveEqId);
            if (state.ActiveEqBands.Count > 0)
            {
                var sig = $"{state.ActiveEqId}:{string.Join(",", state.ActiveEqBands.Select(b => $"{b.FrequencyHz}={b.GainCentiDb}"))}";
                if (sig != _lastEqSignature)
                {
                    _lastEqSignature = sig;
                    LoadBandsIntoSliders(state.ActiveEqBands);
                }
            }

            var l = state.LeftBattery is null ? "--" : $"{state.LeftBattery}%";
            var r = state.RightBattery is null ? "--" : $"{state.RightBattery}%";
            var anc = state.AncMode switch
            {
                AncMode.AncOn => "ANC ON",
                AncMode.Transparent => "Transp.",
                AncMode.AncOff => "ANC OFF",
                _ => "--"
            };
            var tip = $"QCY T13 ANC2 | L:{l} R:{r} | {anc}";
            _trayIcon.Text = tip.Length > 63 ? tip[..63] : tip;
        });
    }

    private void UpdateBatteryCard(TextBlock text, System.Windows.Controls.ProgressBar bar, int? pct, bool charging)
    {
        if (pct is null)
        {
            text.Text = "--";
            bar.Value = 0;
            return;
        }
        text.Text = charging ? $"{pct}% ⚡" : $"{pct}%";
        bar.Value = pct.Value;
        bar.Foreground = (System.Windows.Media.Brush)FindResource(
            pct.Value <= 20 ? "DangerBrush" : pct.Value <= 40 ? "WarnBrush" : "SuccessBrush");
    }

    private void HighlightAnc(AncMode mode)
    {
        AncOnBtn.Style = (Style)FindResource(mode == AncMode.AncOn ? "PrimaryButtonStyle" : "PillButtonStyle");
        AncTransparentBtn.Style = (Style)FindResource(mode == AncMode.Transparent ? "PrimaryButtonStyle" : "PillButtonStyle");
        AncOffBtn.Style = (Style)FindResource(mode == AncMode.AncOff ? "PrimaryButtonStyle" : "PillButtonStyle");
        AncStateBadge.Text = mode switch
        {
            AncMode.AncOn => "ANC ON",
            AncMode.Transparent => "Transparente",
            AncMode.AncOff => "ANC OFF",
            _ => "--"
        };
    }

    private void HighlightExtraModes(bool? gameOn, bool? sleepOn)
    {
        bool g = gameOn == true;
        bool s = sleepOn == true;
        GameModeBtn.Style = (Style)FindResource(g ? "PrimaryButtonStyle" : "PillButtonStyle");
        GameModeSubText.Text = gameOn is null ? "--" : (g ? "Ativo (Baixa Latência)" : "Desligado");
        SleepModeBtn.Style = (Style)FindResource(s ? "PrimaryButtonStyle" : "PillButtonStyle");
        SleepModeSubText.Text = sleepOn is null ? "--" : (s ? "Ativo (Toques bloqueados)" : "Desligado");
        if (_trayGameItem is not null) _trayGameItem.Checked = g;
        if (_traySleepItem is not null) _traySleepItem.Checked = s;
    }

    private void HighlightEq(byte activeId)
    {
        foreach (var (id, btn) in _presetButtons)
        {
            bool match = id == activeId;
            btn.Style = (Style)FindResource(match ? "PrimaryButtonStyle" : "PillButtonStyle");
        }
        EqStateBadge.Text = activeId == 0 ? "--" : QcyProtocol.GetEqName(activeId);
    }

    private void LoadBandsIntoSliders(IReadOnlyList<EqBand> bands)
    {
        foreach (var (freq, slider, _) in _eqSliders)
        {
            var match = bands.FirstOrDefault(b => Math.Abs(b.FrequencyHz - freq) <= Math.Max(15, freq * 0.15));
            slider.Value = match is not null ? Math.Clamp(Math.Round(match.GainCentiDb / 100.0 * 2) / 2.0, -10, 10) : 0;
        }
    }

    private void OnLogMessage(string msg)
    {
        Dispatcher.Invoke(() =>
        {
            if (LogBox.Text.Length > 12000)
                LogBox.Text = LogBox.Text[^6000..];
            LogBox.AppendText(msg + Environment.NewLine);
            LogBox.ScrollToEnd();
        });
    }

    private async void ConnectBtn_Click(object sender, RoutedEventArgs e) => await TryConnectFromUiAsync();
    private async void RefreshBtn_Click(object sender, RoutedEventArgs e) => await _client.RefreshNowAsync();
    private async void AncOnBtn_Click(object sender, RoutedEventArgs e) => await _client.SetAncModeAsync(AncMode.AncOn);
    private async void AncTransparentBtn_Click(object sender, RoutedEventArgs e) => await _client.SetAncModeAsync(AncMode.Transparent);
    private async void AncOffBtn_Click(object sender, RoutedEventArgs e) => await _client.SetAncModeAsync(AncMode.AncOff);
    private async void GameModeBtn_Click(object sender, RoutedEventArgs e) => await _client.SetGameModeAsync(!(_client.State.GameModeEnabled ?? false));
    private async void SleepModeBtn_Click(object sender, RoutedEventArgs e) => await _client.SetSleepModeAsync(!(_client.State.SleepModeEnabled ?? false));

    private void ResetSlidersBtn_Click(object sender, RoutedEventArgs e)
    {
        foreach (var (_, slider, _) in _eqSliders)
            slider.Value = 0;
    }

    private async void ApplyCustomEqBtn_Click(object sender, RoutedEventArgs e)
    {
        var bands = _eqSliders
            .Select(s => new EqBand(s.Freq, (short)Math.Round(s.Slider.Value * 100), 100))
            .ToList();
        short maxBoost = bands.Max(b => b.GainCentiDb);
        short preGain = maxBoost > 0 ? (short)(-maxBoost) : (short)0;
        await _client.SetCustomEqAsync(preGain, bands);
    }
}

internal static class GraphicsExtensions
{
    public static void FillRoundedRectangle(this Graphics g, System.Drawing.Brush brush, int x, int y, int w, int h, int r)
    {
        using var path = new System.Drawing.Drawing2D.GraphicsPath();
        int d = r * 2;
        path.AddArc(x, y, d, d, 180, 90);
        path.AddArc(x + w - d, y, d, d, 270, 90);
        path.AddArc(x + w - d, y + h - d, d, d, 0, 90);
        path.AddArc(x, y + h - d, d, d, 90, 90);
        path.CloseFigure();
        g.FillPath(brush, path);
    }
}
