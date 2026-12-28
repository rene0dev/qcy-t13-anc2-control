"""BlueZ D-Bus BLE client for QCY T13 ANC2 on Linux."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re
import threading
import time
from typing import Callable

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

from .protocol import (
    NOTIFY_CHAR_UUID,
    SERVICE_UUID,
    WRITE_CHAR_UUID,
    AncMode,
    EarbudState,
    EqBand,
    EqPreset,
    RcspFrameAssembler,
    build_query_eq,
    build_set_anc_mode,
    build_set_eq,
    build_set_game_mode,
    build_set_sleep_mode,
    build_status_poll,
    build_target_info_handshake,
    to_hex,
    try_parse_frame,
)


BLUEZ_SERVICE = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
GATT_SERVICE_IFACE = "org.bluez.GattService1"
GATT_CHAR_IFACE = "org.bluez.GattCharacteristic1"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
OBJ_MANAGER_IFACE = "org.freedesktop.DBus.ObjectManager"

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{12}$")


def normalize_mac(text: str) -> str | None:
    clean = text.replace(":", "").replace("-", "").strip()
    if not _MAC_RE.match(clean):
        return None
    upper = clean.upper()
    return ":".join(upper[i : i + 2] for i in range(0, 12, 2))


def _last_mac_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "QcyT13Anc2Control" / "last_mac.txt"


def load_saved_mac() -> str | None:
    try:
        path = _last_mac_path()
        if path.exists():
            return normalize_mac(path.read_text(encoding="utf-8"))
    except OSError:
        pass
    return None


def save_mac(mac: str) -> None:
    try:
        path = _last_mac_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(mac, encoding="utf-8")
    except OSError:
        pass


class QcyBluezClient:
    """Thread-safe BlueZ D-Bus client mirroring QcyBleClient from Windows."""

    def __init__(self) -> None:
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        dbus.mainloop.glib.threads_init()

        self._bus = dbus.SystemBus()
        self._loop = GLib.MainLoop()
        self._loop_thread = threading.Thread(target=self._loop.run, name="QcyBluezLoop", daemon=True)
        self._loop_thread.start()

        self._io_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._assembler = RcspFrameAssembler()
        self.state = EarbudState()
        self.current_address: str | None = load_saved_mac()

        self._sn = 1
        self._disposed = False
        self._connected = False
        self._device_path: str | None = None
        self._write_char_path: str | None = None
        self._notify_char_path: str | None = None
        self._write_type = "command"
        self._mtu = 23

        self._signal_matches: list[object] = []
        self._poll_stop = threading.Event()
        self._poll_thread: threading.Thread | None = None

        self.on_connection_changed: Callable[[bool, str], None] | None = None
        self.on_state_updated: Callable[[EarbudState], None] | None = None
        self.on_log_message: Callable[[str], None] | None = None

    @property
    def is_connected(self) -> bool:
        return self._connected and self._write_char_path is not None

    def _log(self, msg: str) -> None:
        cb = self.on_log_message
        if cb:
            cb(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

    def _emit_connection(self, connected: bool, message: str) -> None:
        cb = self.on_connection_changed
        if cb:
            cb(connected, message)

    def _emit_state(self) -> None:
        cb = self.on_state_updated
        if cb:
            cb(self.state)

    def _next_sn(self) -> int:
        self._sn = (self._sn + 1) & 0xFF
        if self._sn == 0:
            self._sn = 1
        return self._sn

    def _get_managed_objects(self) -> dict:
        obj = self._bus.get_object(BLUEZ_SERVICE, "/")
        mgr = dbus.Interface(obj, OBJ_MANAGER_IFACE)
        return mgr.GetManagedObjects()

    def _find_adapter(self, objects: dict) -> tuple[str, dict] | None:
        for path, ifaces in objects.items():
            if ADAPTER_IFACE in ifaces:
                return str(path), ifaces[ADAPTER_IFACE]
        return None

    def _ensure_bluetooth_ready(self) -> tuple[str, dict] | None:
        try:
            objects = self._get_managed_objects()
        except dbus.DBusException as ex:
            err_name = ex.get_dbus_name() or ""
            if "ServiceUnknown" in err_name or "NameHasNoOwner" in err_name:
                msg = "Serviço Bluetooth (bluetoothd) inativo. Inicie com: sudo systemctl start bluetooth"
            else:
                msg = f"Erro ao acessar BlueZ via D-Bus: {ex.get_dbus_message() or ex}"
            self._log(msg)
            self._emit_connection(False, msg)
            return None

        adapter = self._find_adapter(objects)
        if adapter is None:
            msg = "Nenhum adaptador Bluetooth detectado no Linux."
            self._log(msg)
            self._emit_connection(False, msg)
            return None

        adapter_path, props = adapter
        if not bool(props.get("Powered", False)):
            self._log("Adaptador Bluetooth desligado; tentando ligar...")
            try:
                adapter_obj = self._bus.get_object(BLUEZ_SERVICE, adapter_path)
                prop_iface = dbus.Interface(adapter_obj, PROPS_IFACE)
                prop_iface.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))
                time.sleep(0.5)
            except dbus.DBusException as ex:
                msg = f"Bluetooth desligado (falha ao ligar: {ex.get_dbus_message() or ex})."
                self._log(msg)
                self._emit_connection(False, msg)
                return None

        return adapter_path, objects

    def connect(self, target_mac: str | None = None) -> bool:
        self.disconnect(silent=True)
        self._assembler.reset()

        ready = self._ensure_bluetooth_ready()
        if ready is None:
            return False
        adapter_path, objects = ready

        normalized_target = normalize_mac(target_mac) if target_mac else self.current_address
        tried_paths: set[str] = set()

        if normalized_target:
            self._log(f"Tentando conectar diretamente em {normalized_target}...")
            for path, ifaces in objects.items():
                dev_props = ifaces.get(DEVICE_IFACE)
                if dev_props and str(dev_props.get("Address", "")).upper() == normalized_target:
                    tried_paths.add(str(path))
                    if self._try_connect_device_path(str(path), normalized_target):
                        return True

        self._log("Verificando dispositivos BLE conhecidos no BlueZ...")
        for path, mac in self._find_known_qcy_devices(objects):
            if path in tried_paths:
                continue
            tried_paths.add(path)
            self._log(f"Testando dispositivo conhecido: {mac}...")
            if self._try_connect_device_path(path, mac):
                return True

        self._log("Escaneando anúncios BLE próximos (8s)...")
        discovered = self._scan_for_qcy_ble(adapter_path, objects, normalized_target, timeout_s=8.0)
        for path, mac in discovered:
            if path in tried_paths:
                continue
            tried_paths.add(path)
            self._log(f"Testando dispositivo encontrado via scan BLE: {mac}...")
            if self._try_connect_device_path(path, mac):
                return True

        self._emit_connection(False, "Não encontrado. Conecte o fone no Linux, feche o app QCY no celular e tente novamente.")
        return False

    def _find_known_qcy_devices(self, objects: dict) -> list[tuple[str, str]]:
        candidates: list[tuple[str, str]] = []
        for path, ifaces in objects.items():
            dev = ifaces.get(DEVICE_IFACE)
            if not dev:
                continue
            name = str(dev.get("Name") or dev.get("Alias") or "")
            uuids = [str(u).lower() for u in dev.get("UUIDs", [])]
            if "qcy" in name.lower() or SERVICE_UUID in uuids:
                mac = str(dev.get("Address", "")).upper()
                if mac:
                    candidates.append((str(path), mac))
        return candidates

    def _get_known_qcy_ouis(self, objects: dict) -> set[str]:
        ouis: set[str] = set()
        for ifaces in objects.values():
            dev = ifaces.get(DEVICE_IFACE)
            if not dev:
                continue
            name = str(dev.get("Name") or dev.get("Alias") or "")
            if "qcy" in name.lower():
                mac = str(dev.get("Address", "")).upper()
                if len(mac) >= 8:
                    ouis.add(mac[:8])
        return ouis

    def _scan_for_qcy_ble(
        self,
        adapter_path: str,
        initial_objects: dict,
        target_mac: str | None,
        timeout_s: float = 8.0,
    ) -> list[tuple[str, str]]:
        ouis = self._get_known_qcy_ouis(initial_objects)
        found: list[tuple[str, str]] = []
        seen_paths: set[str] = set()
        strong_hit = threading.Event()
        gate = threading.Lock()

        def consider(path: str, dev_props: dict) -> None:
            mac = str(dev_props.get("Address", "")).upper()
            if not mac:
                return
            name = str(dev_props.get("Name") or dev_props.get("Alias") or "")
            uuids = [str(u).lower() for u in dev_props.get("UUIDs", [])]
            has_a002 = SERVICE_UUID in uuids
            matches_name = "qcy" in name.lower()
            matches_oui = mac[:8] in ouis
            matches_target = target_mac is not None and mac == target_mac

            if not (has_a002 or matches_name or matches_oui or matches_target):
                return

            with gate:
                if path in seen_paths:
                    return
                seen_paths.add(path)
                found.append((path, mac))

            rssi = dev_props.get("RSSI", "?")
            self._log(f"Scan BLE viu {mac} (nome='{name}', RSSI={rssi}, A002={has_a002})")
            if has_a002 or matches_name or matches_target:
                strong_hit.set()

        def on_interfaces_added(path, interfaces):
            if not str(path).startswith(adapter_path + "/"):
                return
            dev = interfaces.get(DEVICE_IFACE)
            if dev:
                consider(str(path), dev)

        def on_props_changed(iface, changed, _invalidated, path=None):
            if iface != DEVICE_IFACE or not path or not str(path).startswith(adapter_path + "/"):
                return
            if any(k in changed for k in ("Name", "Alias", "UUIDs", "RSSI")):
                try:
                    obj = self._bus.get_object(BLUEZ_SERVICE, path)
                    props = dbus.Interface(obj, PROPS_IFACE).GetAll(DEVICE_IFACE)
                    consider(str(path), props)
                except dbus.DBusException:
                    pass

        m1 = self._bus.add_signal_receiver(
            on_interfaces_added,
            dbus_interface=OBJ_MANAGER_IFACE,
            signal_name="InterfacesAdded",
        )
        m2 = self._bus.add_signal_receiver(
            on_props_changed,
            dbus_interface=PROPS_IFACE,
            signal_name="PropertiesChanged",
            path_keyword="path",
        )

        adapter_obj = self._bus.get_object(BLUEZ_SERVICE, adapter_path)
        adapter_iface = dbus.Interface(adapter_obj, ADAPTER_IFACE)

        try:
            try:
                adapter_iface.SetDiscoveryFilter({"Transport": dbus.String("le")})
            except dbus.DBusException:
                try:
                    adapter_iface.SetDiscoveryFilter({})
                except dbus.DBusException:
                    pass

            adapter_iface.StartDiscovery()
            strong_hit.wait(timeout=timeout_s)
        except dbus.DBusException as ex:
            self._log(f"Aviso no scan BLE: {ex.get_dbus_message() or ex}")
        finally:
            try:
                adapter_iface.StopDiscovery()
            except dbus.DBusException:
                pass
            m1.remove()
            m2.remove()

        return found

    def _find_gatt_chars(self, device_path: str) -> tuple[str | None, str | None]:
        objects = self._get_managed_objects()
        service_path: str | None = None
        for path, ifaces in objects.items():
            svc = ifaces.get(GATT_SERVICE_IFACE)
            if svc and str(svc.get("Device", "")) == device_path and str(svc.get("UUID", "")).lower() == SERVICE_UUID:
                service_path = str(path)
                break

        if not service_path:
            return None, None

        write_path: str | None = None
        notify_path: str | None = None
        for path, ifaces in objects.items():
            ch = ifaces.get(GATT_CHAR_IFACE)
            if not ch or str(ch.get("Service", "")) != service_path:
                continue
            uuid = str(ch.get("UUID", "")).lower()
            if uuid == WRITE_CHAR_UUID:
                write_path = str(path)
            elif uuid == NOTIFY_CHAR_UUID:
                notify_path = str(path)

        return write_path, notify_path

    def _wait_services_resolved(self, device_path: str, timeout_s: float = 8.0) -> bool:
        resolved_event = threading.Event()

        def check_now() -> bool:
            try:
                obj = self._bus.get_object(BLUEZ_SERVICE, device_path)
                val = dbus.Interface(obj, PROPS_IFACE).Get(DEVICE_IFACE, "ServicesResolved")
                return bool(val)
            except dbus.DBusException:
                return False

        if check_now():
            return True

        def on_props(iface, changed, _invalidated):
            if iface == DEVICE_IFACE and changed.get("ServicesResolved"):
                resolved_event.set()

        match = self._bus.add_signal_receiver(
            on_props,
            dbus_interface=PROPS_IFACE,
            signal_name="PropertiesChanged",
            path=device_path,
        )
        try:
            if check_now():
                return True
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                if resolved_event.wait(timeout=0.3) or check_now():
                    return True
            return False
        finally:
            match.remove()

    def _try_connect_device_path(self, device_path: str, mac: str) -> bool:
        try:
            dev_obj = self._bus.get_object(BLUEZ_SERVICE, device_path)
            dev_iface = dbus.Interface(dev_obj, DEVICE_IFACE)
            props_iface = dbus.Interface(dev_obj, PROPS_IFACE)

            connected = bool(props_iface.Get(DEVICE_IFACE, "Connected"))
            resolved = bool(props_iface.Get(DEVICE_IFACE, "ServicesResolved"))

            if not connected:
                try:
                    dev_iface.Connect(timeout=12)
                except dbus.DBusException as ex:
                    err_name = ex.get_dbus_name() or ""
                    if "AlreadyConnected" not in err_name:
                        self._log(f"Falha ao conectar em {mac}: {ex.get_dbus_message() or ex}")
                        return False

            if not resolved:
                self._wait_services_resolved(device_path, timeout_s=8.0)

            write_path, notify_path = self._find_gatt_chars(device_path)
            if not write_path or not notify_path:
                self._log(f"Serviço GATT A002 / características 0001-0002 não disponíveis em {mac}.")
                return False

            write_obj = self._bus.get_object(BLUEZ_SERVICE, write_path)
            write_props = dbus.Interface(write_obj, PROPS_IFACE).GetAll(GATT_CHAR_IFACE)
            flags = [str(f) for f in write_props.get("Flags", [])]
            self._write_type = "request" if "write" in flags else "command"
            mtu_val = int(write_props.get("MTU", 23)) if "MTU" in write_props else 23
            self._mtu = max(23, mtu_val)

            self._device_path = device_path
            self._write_char_path = write_path
            self._notify_char_path = notify_path

            m_notify = self._bus.add_signal_receiver(
                self._on_notify_props_changed,
                dbus_interface=PROPS_IFACE,
                signal_name="PropertiesChanged",
                path=notify_path,
            )
            m_dev = self._bus.add_signal_receiver(
                self._on_device_props_changed,
                dbus_interface=PROPS_IFACE,
                signal_name="PropertiesChanged",
                path=device_path,
            )
            self._signal_matches.extend((m_notify, m_dev))

            notify_obj = self._bus.get_object(BLUEZ_SERVICE, notify_path)
            dbus.Interface(notify_obj, GATT_CHAR_IFACE).StartNotify()

            self._connected = True
            self.current_address = mac
            save_mac(mac)

            self._log(f"Conectado ao QCY T13 ANC2 em {mac} (MTU={self._mtu}, write={self._write_type})!")
            self._emit_connection(True, f"Conectado ({mac})")

            # Initial handshake + full device info + current EQ
            self.send_raw(build_target_info_handshake(self._next_sn()))
            time.sleep(0.12)
            self.send_raw(build_status_poll(self._next_sn(), 0xFFFFFFFF))
            time.sleep(0.18)
            self.send_raw(build_query_eq(self._next_sn()))

            self._start_poll_loop()
            return True

        except Exception as ex:
            self._log(f"Erro ao conectar em {mac}: {ex}")
            self.disconnect(silent=True)
            return False

    def _start_poll_loop(self) -> None:
        self._poll_stop.clear()

        def poll_worker() -> None:
            while not self._poll_stop.wait(5.0):
                if not self.is_connected or self._disposed:
                    break
                try:
                    self.send_raw(build_status_poll(self._next_sn(), 0x00000D21))
                except Exception as ex:
                    self._log(f"Erro no poll: {ex}")

        self._poll_thread = threading.Thread(target=poll_worker, name="QcyPollThread", daemon=True)
        self._poll_thread.start()

    def _on_notify_props_changed(self, iface, changed, _invalidated) -> None:
        if iface != GATT_CHAR_IFACE or "Value" not in changed:
            return
        try:
            chunk = bytes(int(b) & 0xFF for b in changed["Value"])
            self._log(f"RX ({len(chunk)}B): {to_hex(chunk)}")
            for frame in self._assembler.feed(chunk):
                with self._state_lock:
                    ok, summary = try_parse_frame(frame, self.state)
                if ok:
                    self._log(f"  -> {summary}")
                    self._emit_state()
        except Exception as ex:
            self._log(f"Erro ao decodificar RX: {ex}")

    def _on_device_props_changed(self, iface, changed, _invalidated) -> None:
        if iface != DEVICE_IFACE or "Connected" not in changed:
            return
        connected = bool(changed["Connected"])
        self._log(f"Status BLE mudou: {'Connected' if connected else 'Disconnected'}")
        if not connected:
            self.disconnect(silent=False)

    def send_raw(self, data: bytes) -> None:
        write_path = self._write_char_path
        if not write_path:
            return
        with self._io_lock:
            if not self._write_char_path:
                return
            max_chunk = max(20, self._mtu - 3)
            self._log(f"TX ({len(data)}B, mtuChunk={max_chunk}): {to_hex(data)}")
            try:
                write_obj = self._bus.get_object(BLUEZ_SERVICE, self._write_char_path)
                write_iface = dbus.Interface(write_obj, GATT_CHAR_IFACE)
                opts = {"type": dbus.String(self._write_type)}
                for offset in range(0, len(data), max_chunk):
                    slice_bytes = [dbus.Byte(b) for b in data[offset : offset + max_chunk]]
                    write_iface.WriteValue(slice_bytes, opts)
                    if offset + max_chunk < len(data):
                        time.sleep(0.02)
            except dbus.DBusException as ex:
                self._log(f"TX falhou: {ex.get_dbus_message() or ex}")

    def refresh_now(self) -> None:
        if not self.is_connected:
            return
        self.send_raw(build_status_poll(self._next_sn(), 0x00000D21))
        time.sleep(0.12)
        self.send_raw(build_query_eq(self._next_sn()))

    def set_anc_mode(self, mode: AncMode) -> None:
        if not self.is_connected:
            return
        self._log(f"Enviando ANC -> {mode.name}")
        self.send_raw(build_set_anc_mode(self._next_sn(), mode))
        time.sleep(0.25)
        self.send_raw(build_status_poll(self._next_sn(), 0x00000D21))

    def set_game_mode(self, enabled: bool) -> None:
        if not self.is_connected:
            return
        self._log(f"Enviando Modo Jogo -> {'ON' if enabled else 'OFF'}")
        self.send_raw(build_set_game_mode(self._next_sn(), enabled))
        time.sleep(0.25)
        self.send_raw(build_status_poll(self._next_sn(), 0x00000D21))

    def set_sleep_mode(self, enabled: bool) -> None:
        if not self.is_connected:
            return
        self._log(f"Enviando Modo Sono -> {'ON' if enabled else 'OFF'}")
        self.send_raw(build_set_sleep_mode(self._next_sn(), enabled))
        time.sleep(0.25)
        self.send_raw(build_status_poll(self._next_sn(), 0x00000D21))

    def set_eq_preset(self, preset: EqPreset) -> None:
        if not self.is_connected:
            return
        self._log(f"Enviando EQ -> {preset.name} (0x{preset.id:02X}, {len(preset.bands)} bandas)")
        frame = build_set_eq(self._next_sn(), preset.id, preset.pre_gain_centi_db, preset.bands)
        self.send_raw(frame)
        with self._state_lock:
            self.state.active_eq_id = preset.id
            self.state.active_eq_pre_gain_centi_db = preset.pre_gain_centi_db
            self.state.active_eq_bands = list(preset.bands)
        self._emit_state()
        time.sleep(0.20)
        self.send_raw(build_query_eq(self._next_sn()))

    def set_custom_eq(self, pre_gain_centi_db: int, bands: list[EqBand]) -> None:
        custom = EqPreset(0xFF, "Personalizado", pre_gain_centi_db, tuple(bands))
        self.set_eq_preset(custom)

    def disconnect(self, silent: bool = False) -> None:
        was_connected = self._connected
        self._connected = False
        self._poll_stop.set()

        for match in self._signal_matches:
            try:
                match.remove()
            except Exception:
                pass
        self._signal_matches.clear()

        if self._notify_char_path:
            try:
                notify_obj = self._bus.get_object(BLUEZ_SERVICE, self._notify_char_path)
                dbus.Interface(notify_obj, GATT_CHAR_IFACE).StopNotify()
            except Exception:
                pass

        self._notify_char_path = None
        self._write_char_path = None
        self._device_path = None

        if not silent and was_connected:
            self._emit_connection(False, "Desconectado")

    def close(self) -> None:
        self._disposed = True
        self.disconnect(silent=True)
        try:
            if self._loop.is_running():
                self._loop.quit()
        except Exception:
            pass
