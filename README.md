# QCY T13 ANC2 Control (Windows & Linux)

Aplicativo desktop nativo para **Windows** (WPF + WinRT BLE + System Tray) e **Linux** (PyQt6 + BlueZ D-Bus + System Tray) feito sob medida para controlar fones **QCY T13 ANC2** localmente via Bluetooth Low Energy (**protocolo JieLi RCSP** no serviço GATT `0000a002-0000-1000-8000-00805f9b34fb`).

## Recursos
- **Bateria em tempo real:** Fone Esquerdo (L), Fone Direito (R) e Estojo (com indicador de carregamento e atualização a cada 5s).
- **Controle de Ruído (ANC):** `ANC ON`, `Transparente` e `ANC OFF`.
- **Modos Extras:** `Modo Jogo` (baixa latência) e `Modo Sono` (bloqueio de toques).
- **Equalizador DSP do fone:** presets oficiais (`Predefinido`, `Popular`, `Bass Pesado`, `Rock`), `Flat (Neutro)` e **Equalizador Personalizado de 9 bandas** (`30 Hz` a `12 kHz`).
- **Bandeja do sistema (System Tray):** minimiza para a bandeja com menu rápido de ANC, Modo Jogo, Modo Sono e EQ.

## Downloads (Releases)
Baixe os pacotes prontos na aba [**Releases**](https://github.com/rene0dev/qcy-t13-anc2-control/releases/latest):
- **Windows:** `QcyT13Anc2Control-v1.1.0-windows.zip` (inclui `app/QcyT13Anc2Control.exe`)
- **Linux:** `QcyT13Anc2Control-v1.1.0-linux.zip`

---

## Como usar no Linux

### 1. Dependências (BlueZ + PyQt6 + D-Bus)
- **Arch Linux:**
  ```bash
  sudo pacman -S python-pyqt6 python-dbus python-gobject bluez bluez-utils
  ```
- **Ubuntu / Debian:**
  ```bash
  sudo apt install python3-pyqt6 python3-dbus python3-gi bluez
  ```
- **Fedora:**
  ```bash
  sudo dnf install python3-pyqt6 python3-dbus python3-gobject bluez
  ```

### 2. Ative o Bluetooth e conecte o fone
1. Certifique-se de que um adaptador Bluetooth esteja conectado ao PC e com o serviço ativo:
   ```bash
   sudo systemctl enable --now bluetooth
   ```
2. Pareie e conecte o **QCY T13 ANC2** nas configurações de Bluetooth do sistema (ou via `bluetoothctl`).
3. **Feche o app oficial da QCY no celular** (o fone aceita apenas uma conexão BLE de controle por vez).

### 3. Executar ou instalar atalho no menu
Para rodar direto:
```bash
python3 linux/run.py
```
Para instalar o comando `qcy-t13-anc2-control` e o atalho no menu de aplicativos:
```bash
chmod +x linux/install.sh && ./linux/install.sh
```

---

## Como usar no Windows
1. Pareie e conecte o **QCY T13 ANC2** no Bluetooth do Windows.
2. **Feche o app oficial da QCY no celular** (o fone aceita apenas uma conexão BLE de controle por vez).
3. Baixe e extraia `QcyT13Anc2Control-v1.1.0-windows.zip` da aba **Releases**, execute `app/QcyT13Anc2Control.exe` e clique em **Conectar**.

### Compilar do código-fonte (Windows)
Requer [.NET 11 SDK](https://dotnet.microsoft.com/) (Windows 10/11) dentro da pasta `windows/`:
```powershell
cd windows
dotnet build -c Release
```
