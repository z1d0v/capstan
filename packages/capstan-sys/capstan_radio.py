# SPDX-License-Identifier: MIT
"""capstan-sys `wifi` and `bluetooth` verbs (NW-WM1AM2 / WM1ZM2, QCA9377).

Both radios are OFF by default and nothing starts at boot unless the user switched the radio on (the choice is
kept in /var/lib/capstan/wifi_enabled and bluetooth_enabled; a missing file means off). The capstan-sys daemon
applies a saved "on" once at start; "off" at boot means "leave the radio alone".

Wi-Fi: Sony's stock qcacld-2.0 module (wlan.ko, from the user's own firmware, in extra/stock) on the SDIO
host 30b40000.mmc, which switches the chip's power (WLAN_EN). `on` binds that host if it's unbound, loads
wlan with the board options, brings wlan0 up and starts iwd (stations only, no IP config). Connecting to a
network is iwd's job (iwctl or its D-Bus API); capstan-sys only switches the radio and scans. `on` also loads
the AF_ALG modules iwd needs and makes sure systemd-networkd manages wlan0 (DHCP from 60-wlan.network).
That is the 5.4 (Sony BSP) kernel. On a 6.x kernel the driver is mainline ath10k_sdio instead (firmware from
capstan-firmware-qca9377): `on` binds the same host (ath10k probes the card by itself; ath10k_sdio is loaded
or bound if it isn't), waits for wlan0, then the same country, AF_ALG and iwd steps. `off` stops iwd and
unbinds the host (WLAN_EN off); with power_off_when_off = no it only unbinds ath10k from the card.
The kernel is told apart by /proc/sys/kernel/osrelease (major >= 6: ath10k).
The Wi-Fi country (regulatory domain) is a user setting: `country` in radio.conf, "auto" by default (the
configured timezone's country via tzdata's zone.tab, world 00 when there's none, so first boot asks nothing),
applied with `iw reg set` at every `on`; the settings app's Wi-Fi page changes it.
Bluetooth: the chip's UART (ttymxc2) is brought up in userspace by capstan-bt-uart (capstan-radio), which
hands the kernel a plain H4 adapter (hci0); bluetoothd runs on top. That is 5.4. On a 6.x kernel the mainline
hci_qca serdev driver owns the UART and the enable GPIO and registers hci0 at boot (patch and NVM from
/usr/lib/firmware/qca); the chip is only powered while hci0 is up. `on` there unblocks hci0's rfkill and starts
bluetoothd (which powers the adapter); `off` powers it down, stops bluetoothd and soft-blocks hci0's rfkill.

/etc/capstan/radio.conf (all optional):
  [wifi]
  model_index = 1                  # wlan.ko board index (1 for both AM2 and ZM2: same board files)
  channel_index = 0                # wlan.ko regulatory channel set (0 = Sony's default)
  power_off_when_off = yes         # `wifi off` (and Wi-Fi off at daemon start) unbinds the SDIO host: WLAN_EN off
  country = auto                   # auto: the timezone's country (00 if none); or ISO 3166 alpha-2, or 00 (world)
  [bluetooth]
  start_bluetoothd = yes
"""
from __future__ import annotations

import configparser
import json
import os
import re
import subprocess
import time

STATE_DIR = "/var/lib/capstan"
IWD_STATE_DIR = "/var/lib/iwd"
CONF = "/etc/capstan/radio.conf"
SDIO_HOST = "30b40000.mmc"
SDIO_DRIVER = "/sys/bus/platform/drivers/sdhci-esdhc-imx"
WLAN_REGULATOR_NAME = "WLAN_EN"
IFACE = "wlan0"
BT_RFKILL_NAME = "qca9377-bt"
BT_RELAY_UNIT = "capstan-bt-uart.service"
IWD_UNIT = "iwd.service"
BLUEZ_UNIT = "bluetooth.service"
BT_TARGET = "bluetooth.target"
RADIOS = ("wifi", "bluetooth")
ATH10K_MODULE = "ath10k_sdio"
ATH10K_DRIVER = "/sys/bus/sdio/drivers/ath10k_sdio"
SDIO_DEVICES = "/sys/bus/sdio/devices"
AFALG_MODULES = ("af_alg", "algif_hash", "algif_skcipher")  # iwd's kernel crypto (capstan-iwd.conf loads them too)
WORLD = "00"
AUTO = "auto"
ZONEINFO = "/usr/share/zoneinfo"
CC_RE = re.compile(r"^(?:[A-Z]{2}|00)$")
REGDB_FILE = "/usr/lib/firmware/regulatory.db"
REGDB_FALLBACK = "/sys/class/firmware/regulatory.db"
MAC_RE = re.compile(r"([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
IWD_SAFE_RE = re.compile(r"^[A-Za-z0-9 _-]+$")
IPV4_ADDR_RE = re.compile(r"\binet (\d+\.\d+\.\d+\.\d+)/")


class RadioError(Exception):
    pass


class RadioErrorCode(RadioError):
    """Structured error code returned directly in JSON (`wrong_passphrase`, `not_found`, ...)."""

    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


def strip_ansi(text):
    return ANSI_RE.sub("", str(text or ""))


def iwd_escape(ssid):
    """iwd storage filename stem for an SSID (see iwd src/storage.c)."""
    if IWD_SAFE_RE.match(ssid):
        return ssid
    return "=" + ssid.encode("utf-8").hex()


def parse_iwctl_known_list(text):
    """`iwctl known-networks list` -> [{ssid, security, hidden, autoconnect}]."""
    out = []
    seen_header = False
    for raw in strip_ansi(text).splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("---"):
            seen_header = True
            continue
        if not seen_header:
            continue
        if stripped.lower().startswith("name ") or stripped.lower() == "known networks":
            continue
        # Columns separated by 2+ spaces: Name, Security, [Hidden], [Last connected]
        cols = [c.strip() for c in re.split(r"\s{2,}", stripped) if c.strip()]
        if len(cols) < 2:
            continue
        ssid = cols[0]
        sec_raw = cols[1].lower()
        if sec_raw in ("psk", "wpa", "wpa2"):
            sec = "psk"
        elif sec_raw in ("sae", "wpa3"):
            sec = "sae"
        elif sec_raw in ("open", "none"):
            sec = "open"
        elif "8021x" in sec_raw or "eap" in sec_raw:
            sec = "8021x"
        elif "wep" in sec_raw:
            sec = "wep"
        else:
            sec = sec_raw or "psk"
        hidden = any(c.lower() == "yes" for c in cols[2:3])
        out.append({"ssid": ssid, "security": sec, "hidden": hidden, "autoconnect": True})
    return out


def parse_iwctl_known_show(text):
    """`iwctl known-networks <ssid> show` -> {hidden: bool, autoconnect: bool}."""
    info = {"hidden": False, "autoconnect": True}
    for raw in strip_ansi(text).splitlines():
        line = raw.strip()
        if not line or line.startswith("---"):
            continue
        # Lines may start with `*` for settable properties.
        if line.startswith("*"):
            line = line[1:].strip()
        cols = [c.strip() for c in re.split(r"\s{2,}", line) if c.strip()]
        if len(cols) < 2:
            continue
        key, val = cols[0].lower(), cols[1].lower()
        if key == "hidden":
            info["hidden"] = val in ("yes", "true", "1", "on")
        elif key == "autoconnect":
            info["autoconnect"] = val not in ("no", "false", "0", "off")
    return info


def parse_ip_ipv4(text):
    """First global IPv4 address from `ip -4 -o addr show dev wlan0 scope global`, or None."""
    m = IPV4_ADDR_RE.search(str(text or ""))
    return m.group(1) if m else None


def parse_iw_scan(text):
    """`iw dev wlan0 scan` -> [{bssid, ssid, freq_mhz, signal_dbm, secure, security, associated}], strongest first.
    associated: iw's "-- associated" marker on the BSS line (the network wlan0 is on)."""
    out, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^BSS ([0-9a-fA-F:]{17})", line)
        if m:
            cur = {"bssid": m.group(1).lower(), "ssid": "", "freq_mhz": None, "signal_dbm": None, "secure": False,
                   "security": "open", "associated": "-- associated" in line}
            out.append(cur)
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.startswith("freq:"):
            try:
                cur["freq_mhz"] = int(float(s.split()[1]))
            except (IndexError, ValueError):
                pass
        elif s.startswith("signal:"):
            try:
                cur["signal_dbm"] = float(s.split()[1])
            except (IndexError, ValueError):
                pass
        elif s.startswith("SSID:"):
            cur["ssid"] = s[5:].strip()
        elif s.startswith(("RSN:", "WPA:")):
            cur["secure"] = True
            if cur["security"] in ("open", "wep"):
                cur["security"] = "psk"
        elif s.startswith("capability:") and "Privacy" in s:
            cur["secure"] = True
            if cur["security"] == "open":
                cur["security"] = "wep"
        elif "Authentication suites:" in s and cur["secure"]:
            up = s.upper()
            if "SAE" in up and "PSK" not in up:
                cur["security"] = "sae"
            elif "PSK" in up:
                cur["security"] = "psk"
            elif "802.1X" in up or "IEEE 802.1X" in up:
                cur["security"] = "8021x"
    out.sort(key=lambda b: -(b["signal_dbm"] if b["signal_dbm"] is not None else -999))
    return out


def parse_iw_link(text):
    """`iw dev wlan0 link` -> {"ssid", "bssid"} when connected ("Connected to <bssid> (on wlan0)"), else None."""
    m = re.search(r"^Connected to ([0-9a-fA-F:]{17})", text, re.M)
    if not m:
        return None
    s = re.search(r"^\s*SSID: ?(.*)$", text, re.M)
    return {"ssid": s.group(1).rstrip("\n") if s else None, "bssid": m.group(1).lower()}


def parse_btmgmt_find(text):
    """`btmgmt find` -> [{address, type, rssi, name}], one per address, strongest first."""
    devs, last = {}, None
    for line in text.splitlines():
        m = re.search(r"dev_found: (\S+) type (.+?) rssi (-?\d+)", line)
        if m:
            addr = m.group(1).upper()
            d = devs.setdefault(addr, {"address": addr, "type": m.group(2), "rssi": int(m.group(3)), "name": ""})
            d["rssi"] = max(d["rssi"], int(m.group(3)))
            last = d
            continue
        m = re.match(r"\s*name (.*)$", line)
        if m and last is not None and not last["name"]:
            last["name"] = m.group(1).strip()
    return sorted(devs.values(), key=lambda d: -d["rssi"])


class Radio:
    """All filesystem and command access goes through `root` and `run`, so tests can fake them."""

    def __init__(self, root="", run=None, state_dir=None, conf=None, sleep=time.sleep, kernel=None):
        self.root = root
        self.kernel = kernel  # kernel release override (tests); None: /proc/sys/kernel/osrelease
        self.run = run or self._run
        self.state_dir = state_dir or (root + STATE_DIR)
        self.conf_path = conf or (root + CONF)
        self.sleep = sleep

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _run(argv, timeout=30):
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            return r.returncode, r.stdout, r.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"{argv[0]}: timed out after {timeout}s"
        except OSError as e:
            return 127, "", str(e)

    def p(self, path):
        return self.root + path

    def rd(self, path, default=""):
        try:
            with open(self.p(path)) as f:
                return f.read().strip()
        except OSError:
            return default

    def wr(self, path, value):
        with open(self.p(path), "w") as f:
            f.write(value)

    def conf(self):
        c = configparser.ConfigParser()
        c.read(self.conf_path)
        return c

    def set_conf(self, section, key, value):
        """Set `key = value` in [section] of radio.conf, keeping its comments (it's a pacman backup file)."""
        try:
            with open(self.conf_path) as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            lines = []
        out, cur, done, sec_end = [], None, False, None
        for line in lines:
            m = re.match(r"^\s*\[([^]]+)\]", line)
            if m:
                if cur == section and not done:
                    sec_end = len(out)
                cur = m.group(1).strip()
            elif cur == section and not done and re.match(rf"^\s*{re.escape(key)}\s*[=:]", line):
                out.append(f"{key} = {value}")
                done = True
                continue
            out.append(line)
        if not done:
            if cur == section and sec_end is None:
                sec_end = len(out)
            if sec_end is None:
                out += ([""] if out and out[-1].strip() else []) + [f"[{section}]", f"{key} = {value}"]
            else:
                while sec_end > 0 and not out[sec_end - 1].strip():
                    sec_end -= 1
                out.insert(sec_end, f"{key} = {value}")
        os.makedirs(os.path.dirname(self.conf_path) or ".", exist_ok=True)
        tmp = self.conf_path + ".tmp"
        with open(tmp, "w") as f:
            f.write("\n".join(out) + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.conf_path)

    def timezone(self):
        """The configured timezone (/etc/localtime -> .../zoneinfo/Area/City), or None."""
        try:
            target = os.readlink(self.p("/etc/localtime"))
        except OSError:
            return None
        if "zoneinfo/" not in target:
            return None
        return target.split("zoneinfo/", 1)[1].strip("/") or None

    def suggest_country(self, tz=None):
        """Country for a timezone, from tzdata's zone.tab (zone1970.tab's first code as a fallback), or None."""
        tz = tz or self.timezone()
        if not tz:
            return None
        for tab in ("zone.tab", "zone1970.tab"):
            try:
                with open(self.p(f"{ZONEINFO}/{tab}")) as f:
                    for line in f:
                        if line.startswith("#"):
                            continue
                        parts = line.rstrip("\n").split("\t")
                        if len(parts) >= 3 and parts[2] == tz:
                            return parts[0].split(",")[0].upper()
            except OSError:
                continue
        return None

    def known_country(self, cc):
        if cc == WORLD:
            return True
        try:
            with open(self.p(f"{ZONEINFO}/iso3166.tab")) as f:
                return any(line.split("\t", 1)[0] == cc for line in f if not line.startswith("#"))
        except OSError:
            return True  # no tzdata table to check against: the format check has to do

    def country_setting(self):
        """The saved setting: "auto" (the default: follow the timezone) or a code (00 = world)."""
        v = self.conf().get("wifi", "country", fallback=AUTO).strip().upper() or AUTO
        if v == AUTO.upper():
            return AUTO
        return v if CC_RE.match(v) else AUTO

    def country(self):
        """The country in effect: the setting, or for "auto" the timezone's country (00 when there's none)."""
        v = self.country_setting()
        if v == AUTO:
            return self.suggest_country() or WORLD
        return v

    def must(self, argv, timeout=30, what=None):
        rc, out, err = self.run(argv, timeout=timeout)
        if rc != 0:
            raise RadioError(f"{what or ' '.join(argv)}: {(err or out).strip() or f'exit {rc}'}")
        return out

    def unit_active(self, unit):
        return self.run(["systemctl", "is-active", "--quiet", unit], timeout=10)[0] == 0

    def wait_for(self, cond, timeout, step=0.25):
        end = time.monotonic() + timeout
        max_steps = max(1, int(timeout / step) + 1) if step > 0 else 1
        for _ in range(max_steps + 1):
            if cond():
                return True
            if time.monotonic() >= end:
                return False
            self.sleep(step)
        return bool(cond())

    # ---------------------------------------------------------------- saved choice
    def enabled(self, radio):
        return self.rd_state(radio) == "1"

    def rd_state(self, radio):
        try:
            with open(os.path.join(self.state_dir, f"{radio}_enabled")) as f:
                return f.read().strip()
        except OSError:
            return "0"

    def save(self, radio, on):
        os.makedirs(self.state_dir, exist_ok=True)
        path = os.path.join(self.state_dir, f"{radio}_enabled")
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write("1\n" if on else "0\n")
        os.replace(tmp, path)

    # ---------------------------------------------------------------- Wi-Fi
    def sdio_bound(self):
        return os.path.exists(self.p(f"{SDIO_DRIVER}/{SDIO_HOST}"))

    def wlan_en(self):
        base = self.p("/sys/class/regulator")
        try:
            for r in sorted(os.listdir(base)):
                if self.rd(f"/sys/class/regulator/{r}/name") == WLAN_REGULATOR_NAME:
                    return self.rd(f"/sys/class/regulator/{r}/state") or None
        except OSError:
            pass
        return None

    def kernel_release(self):
        if self.kernel:
            return self.kernel
        return self.rd("/proc/sys/kernel/osrelease") or ("" if self.root else os.uname().release)

    def wifi_driver(self):
        """"ath10k" on a 6.x (or later) kernel, "wlan" (Sony's stock qcacld-2.0) on 5.4 or anything unreadable."""
        m = re.match(r"(\d+)\.", self.kernel_release())
        return "ath10k" if m and int(m.group(1)) >= 6 else "wlan"

    def ath10k_cards(self):
        """SDIO functions bound to ath10k_sdio (mmc0:0001:1, ...)."""
        try:
            return sorted(n for n in os.listdir(self.p(ATH10K_DRIVER)) if ":" in n)
        except OSError:
            return []

    def sdio_cards(self):
        try:
            return sorted(os.listdir(self.p(SDIO_DEVICES)))
        except OSError:
            return []

    def wlan_loaded(self):
        """The Wi-Fi driver is attached: wlan.ko loaded (5.4), or ath10k_sdio bound to the card (6.x)."""
        if self.wifi_driver() == "ath10k":
            return bool(self.ath10k_cards())
        return os.path.isdir(self.p("/sys/module/wlan"))

    def wifi_status(self):
        iface = os.path.isdir(self.p(f"/sys/class/net/{IFACE}"))
        oper = self.rd(f"/sys/class/net/{IFACE}/operstate") if iface else ""
        flags = self.rd(f"/sys/class/net/{IFACE}/flags", "0x0") if iface else "0x0"
        try:
            up = bool(int(flags, 16) & 1)
        except ValueError:
            up = False
        loaded = self.wlan_loaded()
        iwd = self.unit_active(IWD_UNIT)
        state = "off"
        if loaded and iface and up and iwd:
            state = "connected" if oper == "up" else "on"
        elif loaded or iwd:
            state = "partial"
        link = self.wifi_link() if state == "connected" else None
        ip = self.wifi_ip() if state == "connected" else None
        return {"radio": "wifi", "enabled": self.enabled("wifi"), "state": state, "driver": self.driver_name(),
                "ssid": link["ssid"] if link else None, "bssid": link["bssid"] if link else None,
                "ip": ip,
                "driver_loaded": loaded,
                "interface": IFACE if iface else None, "link_up": up, "operstate": oper or None,
                "iwd_active": iwd, "sdio_host_bound": self.sdio_bound(), "wlan_en": self.wlan_en(),
                "country": self.country(), "country_setting": self.country_setting(),
                "network_setup": self.network_setup() if iface else None}

    def wifi_link(self):
        """SSID and BSSID of the network wlan0 is associated with (`iw dev wlan0 link`, read-only), or None."""
        rc, out, _ = self.run(["iw", "dev", IFACE, "link"], timeout=10)
        return parse_iw_link(out) if rc == 0 else None

    def wifi_ip(self):
        """Global IPv4 address on wlan0, or None."""
        rc, out, _ = self.run(["ip", "-4", "-o", "addr", "show", "dev", IFACE, "scope", "global"], timeout=10)
        return parse_ip_ipv4(out) if rc == 0 else None

    def driver_name(self):
        return ATH10K_MODULE if self.wifi_driver() == "ath10k" else "wlan"

    def network_setup(self):
        """systemd-networkd's SETUP column for wlan0 (configured, configuring, unmanaged, ...), or None."""
        rc, out, _ = self.run(["networkctl", "list", "--no-legend", "--no-pager", IFACE], timeout=10)
        if rc != 0:
            return None
        f = out.split()
        return f[4] if len(f) >= 5 else None

    def ensure_networkd(self):
        """wlan0 has to be managed by systemd-networkd (60-wlan.network) to get an address. networkd only reads
        .network files at start or on reload, so after an install it can leave wlan0 'unmanaged'."""
        setup = self.network_setup()
        if setup in (None, "unmanaged", "pending", "failed", "linger"):
            self.run(["networkctl", "reload"], timeout=15)
            self.run(["networkctl", "reconfigure", IFACE], timeout=15)
            self.wait_for(lambda: self.network_setup() not in ("unmanaged", "pending", None), 5, step=0.5)
            setup = self.network_setup()
        return setup

    def regdom(self):
        """cfg80211's global country (`iw reg get`), or None."""
        rc, out, _ = self.run(["iw", "reg", "get"], timeout=10)
        m = re.search(r"^country (\w\w):", out, re.M) if rc == 0 else None
        return m.group(1) if m else None

    def feed_pending_regdb(self):
        """At boot cfg80211 asks for regulatory.db before the root filesystem is mounted; the direct load fails and
        the request waits in the sysfs fallback (/sys/class/firmware/regulatory.db) until it times out. When that
        timeout fires it drops the database and resets the country to 00, even one set in the meantime. Answer
        the request with the file instead (the user-helper protocol udev used to speak)."""
        fw = REGDB_FALLBACK
        if not os.path.isdir(self.p(fw)):
            return False
        try:
            with open(self.p(REGDB_FILE), "rb") as f:
                data = f.read()
            self.wr(f"{fw}/loading", "1")
            with open(self.p(f"{fw}/data"), "wb") as f:
                f.write(data)
            self.wr(f"{fw}/loading", "0")
        except OSError:
            try:
                self.wr(f"{fw}/loading", "-1")  # abort, so the reload below isn't undone later
            except OSError:
                pass
        self.wait_for(lambda: not os.path.isdir(self.p(fw)), 3)
        return True

    def apply_country(self, cc=None):
        """`iw reg reload` first: if cfg80211 failed to load regulatory.db at boot, it ignores every country until
        the database is loaded again."""
        cc = cc or self.country()
        self.feed_pending_regdb()
        self.run(["iw", "reg", "reload"], timeout=10)
        rc, out, err = self.run(["iw", "reg", "set", cc], timeout=10)
        if rc != 0:
            raise RadioError(f"iw reg set {cc}: {(err or out).strip() or f'exit {rc}'}")
        if not self.wait_for(lambda: self.regdom() in (cc, None), 3, step=0.25):
            raise RadioError(f"iw reg set {cc}: the kernel kept {self.regdom()} (no usable regulatory.db?)")
        return cc

    def wifi_country(self, value=None):
        """`wifi country` (show), `wifi country suggest` (show the timezone's country, change nothing),
        `wifi country CC|00|auto` (save in radio.conf; applied now if Wi-Fi is on, else at the next `on`).
        auto (the default) is saved as "auto", so the country follows a later timezone change."""
        tz = self.timezone()
        suggested = self.suggest_country(tz)
        if value not in (None, "", "status", "suggest"):
            v = str(value).strip().upper()
            if v in ("AUTO", "TIMEZONE"):
                v = AUTO
            elif v in ("WORLD", "NONE", "0"):
                v = WORLD
            if v != AUTO and (not CC_RE.match(v) or not self.known_country(v)):
                raise ValueError(f"wifi country takes a two-letter ISO 3166 code, 00 (world) or auto, not {value!r}")
            self.set_conf("wifi", "country", v)
            if os.path.isdir(self.p(f"/sys/class/net/{IFACE}")):
                self.apply_country()
        return {**self.wifi_status(), "timezone": tz, "suggested_country": suggested, "regdom": self.regdom()}

    def wifi_on(self):
        if self.wifi_driver() == "ath10k":
            self.ath10k_up()
        else:
            c = self.conf()
            model = c.getint("wifi", "model_index", fallback=1)
            chan = c.getint("wifi", "channel_index", fallback=0)
            if not self.sdio_bound():
                self.wr(f"{SDIO_DRIVER}/bind", SDIO_HOST)
                self.wait_for(lambda: self.sdio_bound(), 5)
                self.sleep(1.0)  # let the SDIO card enumerate
            if not self.wlan_loaded():
                self.must(["modprobe", "wlan", f"model_index={model}", f"channel_index={chan}"], timeout=60,
                          what="modprobe wlan")
            if not self.wait_for(lambda: os.path.isdir(self.p(f"/sys/class/net/{IFACE}")), 15):
                raise RadioError(f"{IFACE} did not appear after loading wlan")
        self.must(["ip", "link", "set", IFACE, "up"], what=f"ip link set {IFACE} up")
        warnings = []
        try:
            self.apply_country()
        except RadioError as e:  # world rules still apply: Wi-Fi works, with fewer channels
            warnings.append(str(e))
        self.must(["modprobe", "-a", *AFALG_MODULES], timeout=30, what="modprobe AF_ALG modules (iwd needs them)")
        self.must(["systemctl", "start", IWD_UNIT], timeout=30)
        if self.ensure_networkd() in (None, "unmanaged"):
            warnings.append("systemd-networkd does not manage wlan0 (no DHCP); see networkctl status wlan0")
        # Kick an immediate iwd scan so known networks auto-connect in ~2s instead of waiting for periodic scan.
        self.run(["iwctl", "station", IFACE, "scan"], timeout=10)
        if not warnings and self.regdom() not in (self.country(), None):  # reset meanwhile (boot-time regdb timeout)
            try:
                self.apply_country()
            except RadioError as e:
                warnings.append(str(e))
        st = self.wifi_status()
        if warnings:
            st["warnings"] = warnings
        return st

    def ath10k_up(self):
        """6.x: host bound (WLAN_EN on), ath10k_sdio on the card, wlan0 present (firmware boot takes 1-3 s)."""
        if not os.path.isdir(self.p(f"/sys/module/{ATH10K_MODULE}")):
            self.must(["modprobe", ATH10K_MODULE], timeout=60, what=f"modprobe {ATH10K_MODULE}")
        if not self.sdio_bound():
            self.wr(f"{SDIO_DRIVER}/bind", SDIO_HOST)
            if not self.wait_for(lambda: self.sdio_bound(), 5):
                raise RadioError(f"SDIO host {SDIO_HOST} did not bind")
        if not self.wait_for(lambda: self.sdio_cards(), 5):
            raise RadioError("no SDIO card on the Wi-Fi host (WLAN_EN off?)")
        if not self.wait_for(lambda: self.ath10k_cards(), 3):  # unbound earlier with power_off_when_off = no
            for card in self.sdio_cards():
                try:
                    self.wr(f"{ATH10K_DRIVER}/bind", card)
                except OSError:
                    pass
        if not self.wait_for(lambda: os.path.isdir(self.p(f"/sys/class/net/{IFACE}")), 20):
            raise RadioError(f"{IFACE} did not appear ({ATH10K_MODULE}: firmware missing? see dmesg | grep ath10k)")

    def wifi_off(self):
        self.run(["systemctl", "stop", IWD_UNIT], timeout=30)
        if os.path.isdir(self.p(f"/sys/class/net/{IFACE}")):
            self.run(["ip", "link", "set", IFACE, "down"], timeout=10)
        if self.wifi_driver() == "ath10k":
            if not self.power_off_if_wanted():  # power_off_when_off = no: chip stays powered, driver detached
                for card in self.ath10k_cards():
                    self.wr(f"{ATH10K_DRIVER}/unbind", card)
                self.wait_for(lambda: not self.ath10k_cards(), 3)
            return self.wifi_status()
        if self.wlan_loaded():
            self.must(["modprobe", "-r", "wlan"], timeout=60, what="modprobe -r wlan")
        self.power_off_if_wanted()
        return self.wifi_status()

    def suspend_wifi(self):
        """Before system sleep: Wi-Fi fully off (iwd stopped, driver unloaded, chip unpowered per power_off_when_off)
        without changing the saved on/off choice. True when Wi-Fi was switched on (saved choice) and so should come
        back after the resume."""
        was_on = self.enabled("wifi")
        if was_on or self.wlan_loaded():
            self.wifi_off()
        return was_on

    def resume_wifi(self):
        """After a resume: Wi-Fi back on (the `wifi on` path), then systemd-networkd reloaded and wlan0
        reconfigured so it is managed and asks for DHCP. Saved choice unchanged; a failure leaves it off cleanly."""
        try:
            st = self.wifi_on()
        except RadioError:
            try:
                self.wifi_off()
            except (RadioError, OSError):
                pass
            raise
        self.run(["networkctl", "reload"], timeout=15)
        self.run(["networkctl", "reconfigure", IFACE], timeout=15)
        st["network_setup"] = self.network_setup()
        return st

    def power_off_if_wanted(self):
        """With power_off_when_off (the default), unbind the SDIO host so WLAN_EN goes off. Only when the driver
        isn't loaded; `wifi on` binds the host again."""
        if not (self.conf().getboolean("wifi", "power_off_when_off", fallback=True) and self.sdio_bound()):
            return False
        # 5.4: only once wlan.ko is gone. 6.x: ath10k stays bound to the card; unbinding the host removes it and
        # wlan0 cleanly, so only iwd (the user of wlan0) has to be stopped.
        busy = self.unit_active(IWD_UNIT) if self.wifi_driver() == "ath10k" else self.wlan_loaded()
        if not busy:
            self.wr(f"{SDIO_DRIVER}/unbind", SDIO_HOST)
            self.wait_for(lambda: not self.sdio_bound(), 3)
            return True
        return False

    def wifi_scan(self):
        if not os.path.isdir(self.p(f"/sys/class/net/{IFACE}")):
            raise RadioError("wifi is off (run: capstan-sys wifi on)")
        last_err = ""
        for attempt in range(4):
            rc, out, err = self.run(["iw", "dev", IFACE, "scan"], timeout=30)
            if rc == 0:
                nets = parse_iw_scan(out)
                if nets or attempt >= 1:
                    return {**self.wifi_status(), "scan": nets, "scan_count": len(nets)}
                # Right after `wifi on`, an immediate scan can return empty while iwd/ath10k settles.
                drc, dout, _ = self.run(["iw", "dev", IFACE, "scan", "dump"], timeout=10)
                if drc == 0:
                    dnets = parse_iw_scan(dout)
                    if dnets:
                        return {**self.wifi_status(), "scan": dnets, "scan_count": len(dnets)}
                self.sleep(1.5)
                continue
            last_err = (err or out).strip() or f"exit {rc}"
            if "busy" not in (err + out).lower():
                break
            # iwd often holds the scan lock right after `wifi on` while scanning/associating;
            # read the kernel's live BSS cache (`scan dump`) if it already has networks.
            drc, dout, _ = self.run(["iw", "dev", IFACE, "scan", "dump"], timeout=10)
            if drc == 0:
                dnets = parse_iw_scan(dout)
                if dnets:
                    return {**self.wifi_status(), "scan": dnets, "scan_count": len(dnets)}
            self.sleep(1.5)
        # Final fallback: if active scan stayed busy, still return whatever scan dump has.
        if "busy" in last_err.lower():
            drc, dout, _ = self.run(["iw", "dev", IFACE, "scan", "dump"], timeout=10)
            if drc == 0:
                nets = parse_iw_scan(dout)
                return {**self.wifi_status(), "scan": nets, "scan_count": len(nets)}
        raise RadioError(f"iw scan: {last_err}")

    @staticmethod
    def _validate_ssid(ssid):
        name = str(ssid or "").strip()
        if not name or len(name.encode("utf-8")) > 32 or any(c in name for c in "\r\n\0"):
            raise RadioErrorCode("bad_request")
        return name

    def _iwd_profile_path(self, ssid, ext="psk"):
        return os.path.join(self.p(IWD_STATE_DIR), f"{iwd_escape(ssid)}.{ext}")

    def _write_iwd_psk(self, ssid, psk, hidden=False):
        """Write /var/lib/iwd/<escaped>.psk with mode 0600 (never puts psk on argv or in logs).
        Returns (path, previous_bytes_or_None) for rollback on auth failure."""
        iwd_dir = self.p(IWD_STATE_DIR)
        os.makedirs(iwd_dir, exist_ok=True)
        path = self._iwd_profile_path(ssid, "psk")
        prev = None
        autoconnect = "true"
        try:
            with open(path, "rb") as f:
                prev = f.read()
            text = prev.decode("utf-8", "replace")
            if re.search(r"^\s*AutoConnect\s*=\s*false\s*$", text, re.M | re.I):
                autoconnect = "false"
        except FileNotFoundError:
            pass
        lines = ["[Security]", f"Passphrase={psk}", "", "[Settings]", f"AutoConnect={autoconnect}"]
        if hidden:
            lines.append("Hidden=true")
        body = ("\n".join(lines) + "\n").encode("utf-8")
        tmp = f"{path}.capstan.tmp.{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path, prev

    @staticmethod
    def _restore_iwd_profile(path, prev):
        if not path:
            return
        try:
            if prev is None:
                os.unlink(path)
            else:
                tmp = f"{path}.capstan.bak.{os.getpid()}"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(prev)
                os.chmod(tmp, 0o600)
                os.replace(tmp, path)
        except OSError:
            pass

    @staticmethod
    def _classify_iwctl_error(rc, out, err, had_psk=False):
        msg = strip_ansi(f"{err}\n{out}").lower()
        if rc == 124 or "timed out" in msg or "timeout" in msg:
            return "timeout"
        if "invalid network name" in msg or "no network" in msg or "not found" in msg or "not in range" in msg:
            return "not_found"
        if "not supported" in msg or "8021x" in msg or "wep" in msg:
            return "unsupported"
        if "in progress" in msg or "busy" in msg:
            return "busy"
        if "passphrase" in msg or "pre-shared" in msg or "authentication" in msg or "invalid format" in msg:
            return "wrong_passphrase"
        if had_psk and ("operation failed" in msg or "invalid arguments" in msg or "failed" in msg):
            return "wrong_passphrase"
        return "bad_request"

    def wifi_known(self):
        if not self.unit_active(IWD_UNIT):
            return {**self.wifi_status(), "known": [], "error": None}
        rc, out, err = self.run(["iwctl", "known-networks", "list"], timeout=10)
        if rc != 0:
            raise RadioErrorCode("bad_request", strip_ansi(err or out).strip())
        known = parse_iwctl_known_list(out)
        for item in known:
            src, sout, _ = self.run(["iwctl", "known-networks", item["ssid"], "show"], timeout=10)
            if src == 0:
                detail = parse_iwctl_known_show(sout)
                item["hidden"] = detail["hidden"]
                item["autoconnect"] = detail["autoconnect"]
        return {**self.wifi_status(), "known": known, "error": None}

    def wifi_connect(self, ssid, psk=None, hidden=False):
        name = self._validate_ssid(ssid)
        if not os.path.isdir(self.p(f"/sys/class/net/{IFACE}")) or not self.unit_active(IWD_UNIT):
            raise RadioErrorCode("bad_request", "wifi is off")
        had_psk = psk is not None and psk != ""
        if had_psk:
            if not isinstance(psk, str) or any(c in psk for c in "\r\n\0"):
                raise RadioErrorCode("bad_request")
            if len(psk) < 8 or len(psk) > 64:
                raise RadioErrorCode("wrong_passphrase")

        profile_path, prev_profile = None, None
        if had_psk:
            profile_path, prev_profile = self._write_iwd_psk(name, psk, hidden=bool(hidden))
            self.sleep(0.2)

        verb = "connect-hidden" if hidden else "connect"
        cmd = ["iwctl", "--dont-ask", "station", IFACE, verb, name]
        rc, out, err = self.run(cmd, timeout=45)
        if rc != 0 and not hidden:
            low = strip_ansi(f"{err}\n{out}").lower()
            if "invalid network name" in low or "no network" in low or "not found" in low or "not configured" in low:
                self.run(["iwctl", "station", IFACE, "scan"], timeout=15)
                self.sleep(2.0)
                rc, out, err = self.run(cmd, timeout=45)
        if rc != 0:
            if profile_path:
                self._restore_iwd_profile(profile_path, prev_profile)
            code = self._classify_iwctl_error(rc, out, err, had_psk=had_psk)
            raise RadioErrorCode(code)

        # Association succeeded; ensure systemd-networkd runs DHCP and wait for an IPv4 lease.
        self.ensure_networkd()
        ip_holder = [None]

        def got_ip():
            ip = self.wifi_ip()
            if ip:
                ip_holder[0] = ip
                return True
            return False

        self.wait_for(got_ip, 15.0, step=0.5)
        st = self.wifi_status()
        if not ip_holder[0]:
            if st.get("state") != "connected":
                if profile_path:
                    self._restore_iwd_profile(profile_path, prev_profile)
                raise RadioErrorCode("wrong_passphrase" if had_psk else "bad_request")
            raise RadioErrorCode("dhcp_failed")
        st["ssid"] = st.get("ssid") or name
        st["ip"] = ip_holder[0]
        st["error"] = None
        return st

    def wifi_forget(self, ssid):
        name = self._validate_ssid(ssid)
        if self.unit_active(IWD_UNIT):
            self.run(["iwctl", "known-networks", name, "forget"], timeout=15)
        for ext in ("psk", "open", "8021x"):
            p = self._iwd_profile_path(name, ext)
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
        return {**self.wifi_status(), "error": None}

    def wifi_autoconnect(self, ssid, on):
        name = self._validate_ssid(ssid)
        if not self.unit_active(IWD_UNIT):
            raise RadioErrorCode("bad_request", "wifi is off")
        val = "on" if on else "off"
        rc, out, err = self.run(["iwctl", "known-networks", name, "set-property", "AutoConnect", val], timeout=15)
        if rc != 0:
            code = self._classify_iwctl_error(rc, out, err, had_psk=False)
            raise RadioErrorCode(code)
        return {**self.wifi_status(), "ssid": name, "autoconnect": bool(on), "error": None}

    def wifi_reconnect(self):
        """Ensure Wi-Fi is on and fast-connect to the strongest in-range auto-join known network."""
        st = self.wifi_status()
        if st.get("state") != "connected":
            if st.get("state") in ("off", "partial"):
                self.wifi_on()
                self.save("wifi", True)
            # Give iwd a quick window to auto-connect on its own after the scan kick.
            self.wait_for(
                lambda: self.wifi_status().get("state") == "connected" and bool(self.wifi_ip()),
                4.0, step=0.5,
            )
            st = self.wifi_status()
        if st.get("state") == "connected" and st.get("ip"):
            return {**st, "error": None}
        # Still not connected: explicitly connect to the strongest in-range known network with AutoConnect.
        known = self.wifi_known().get("known") or []
        auto_ssids = {n["ssid"]: n for n in known if n.get("autoconnect", True)}
        if not auto_ssids:
            return {**self.wifi_status(), "error": None}
        scan = []
        try:
            scan = self.wifi_scan().get("scan") or []
        except RadioError:
            pass
        candidates = [n["ssid"] for n in scan if n.get("ssid") in auto_ssids]
        if not candidates:
            candidates = list(auto_ssids.keys())[:1]
        for ssid in candidates:
            try:
                return self.wifi_connect(ssid, psk=None, hidden=bool(auto_ssids[ssid].get("hidden")))
            except RadioErrorCode:
                continue
        return {**self.wifi_status(), "error": None}

    # ---------------------------------------------------------------- Bluetooth
    def bt_rfkill(self):
        base = self.p("/sys/class/rfkill")
        try:
            for r in sorted(os.listdir(base)):
                if self.rd(f"/sys/class/rfkill/{r}/name") == BT_RFKILL_NAME:
                    return f"/sys/class/rfkill/{r}"
        except OSError:
            pass
        return None

    def hci(self):
        try:
            names = sorted(os.listdir(self.p("/sys/class/bluetooth")))
        except OSError:
            return None
        return next((n for n in names if re.fullmatch(r"hci\d+", n)), None)

    def bt_kernel(self):
        """6.x: hci_qca (kernel) owns the chip; 5.4: capstan-bt-uart plus Sony's qca9377-bt rfkill switch."""
        return self.wifi_driver() == "ath10k"

    def hci_rfkill(self, hci=None):
        """The rfkill switch the kernel registers for an adapter (/sys/class/bluetooth/hci0/rfkillN), or None."""
        hci = hci or self.hci()
        if not hci:
            return None
        try:
            names = os.listdir(self.p(f"/sys/class/bluetooth/{hci}"))
        except OSError:
            return None
        rf = next((n for n in sorted(names) if re.fullmatch(r"rfkill\d+", n)), None)
        return f"/sys/class/bluetooth/{hci}/{rf}" if rf else None

    def bt_powered(self, hci):
        rc, out, _ = self.run(["btmgmt", "--index", hci[3:], "info"], timeout=10)
        if rc != 0:
            return None, None
        m = re.search(r"current settings: (.*)", out)
        a = MAC_RE.search(out.split("addr", 1)[1]) if "addr" in out else None
        return bool(m and "powered" in m.group(1).split()), (a.group(1).upper() if a else None)

    def bluetooth_status_kernel(self):
        hci = self.hci()
        rf = self.hci_rfkill(hci)
        soft = self.rd(f"{rf}/soft") if rf else ""
        bluez = self.unit_active(BLUEZ_UNIT)
        powered, addr = self.bt_powered(hci) if hci else (None, None)
        state = "off"
        if hci and bluez:
            state = "on" if powered else "ready"
        elif bluez or powered:
            state = "partial"
        return {"radio": "bluetooth", "enabled": self.enabled("bluetooth"), "state": state, "driver": "hci_qca",
                "rfkill_blocked": (soft == "1") if rf else None, "relay_active": False, "adapter": hci,
                "powered": powered, "address": addr, "bluetoothd_active": bluez}

    def bluetooth_on_kernel(self):
        if not self.wait_for(lambda: self.hci() is not None, 5):
            raise RadioError("no Bluetooth adapter (hci_qca did not register hci0; see dmesg | grep -i bluetooth)")
        hci = self.hci()
        rf = self.hci_rfkill(hci)
        if rf and self.rd(f"{rf}/soft") == "1":
            self.wr(f"{rf}/soft", "0")
            self.sleep(0.2)
        if self.conf().getboolean("bluetooth", "start_bluetoothd", fallback=True):
            self.must(["systemctl", "start", BLUEZ_UNIT], timeout=30)
            # hci0 stays registered on 6.x, so bluetooth.target never goes down and up again as it does on 5.4:
            # restart it so what it wants (BlueALSA, capstan-bt-codec; stopped with bluetoothd) starts again
            self.run(["systemctl", "restart", "--no-block", BT_TARGET], timeout=15)
            # bluetoothd powers the adapter (AutoEnable); hci_qca then loads the patch and NVM (about 3 s)
            if not self.wait_for(lambda: self.bt_powered(hci)[0], 8, step=0.5):
                self.run(["btmgmt", "--index", hci[3:], "power", "on"], timeout=15)
        else:
            self.run(["btmgmt", "--index", hci[3:], "le", "on"], timeout=10)
            self.must(["btmgmt", "--index", hci[3:], "power", "on"], timeout=15)
        self.wait_for(lambda: self.bt_powered(hci)[0], 5, step=0.5)
        return self.bluetooth_status()

    def bluetooth_off_kernel(self):
        hci = self.hci()
        if hci:
            self.run(["btmgmt", "--index", hci[3:], "power", "off"], timeout=10)
        self.run(["systemctl", "stop", BLUEZ_UNIT], timeout=30)
        rf = self.hci_rfkill(hci)
        if rf:  # closes hci0 if anything still holds it: hci_qca drops the enable GPIO (chip off)
            self.wr(f"{rf}/soft", "1")
        return self.bluetooth_status()

    def bluetooth_status(self):
        if self.bt_kernel():
            return self.bluetooth_status_kernel()
        rf = self.bt_rfkill()
        soft = self.rd(f"{rf}/soft") if rf else ""
        hci = self.hci()
        relay = self.unit_active(BT_RELAY_UNIT)
        bluez = self.unit_active(BLUEZ_UNIT)
        powered, addr = None, None
        if hci:
            rc, out, _ = self.run(["btmgmt", "--index", hci[3:], "info"], timeout=10)
            if rc == 0:
                m = re.search(r"current settings: (.*)", out)
                powered = bool(m and "powered" in m.group(1).split())
                a = MAC_RE.search(out.split("addr", 1)[1]) if "addr" in out else None
                addr = a.group(1).upper() if a else None
        state = "off"
        if hci and relay:
            state = "on" if powered else "ready"
        elif relay or soft == "0":
            state = "partial"
        return {"radio": "bluetooth", "enabled": self.enabled("bluetooth"), "state": state,
                "rfkill_blocked": (soft == "1") if rf else None, "relay_active": relay, "adapter": hci,
                "powered": powered, "address": addr, "bluetoothd_active": bluez}

    def bluetooth_on(self):
        if self.bt_kernel():
            return self.bluetooth_on_kernel()
        rf = self.bt_rfkill()
        if not rf:
            raise RadioError(f"no rfkill switch named {BT_RFKILL_NAME} (qca9377_bt_rfkill not loaded?)")
        if not self.unit_active(BT_RELAY_UNIT):
            if self.rd(f"{rf}/soft") != "1":  # power-cycle the chip so it starts from ROM
                self.wr(f"{rf}/soft", "1")
                self.sleep(0.5)
            self.wr(f"{rf}/soft", "0")
            self.sleep(0.5)
            self.must(["systemctl", "start", BT_RELAY_UNIT], timeout=30)
        if not self.wait_for(lambda: self.hci() is not None, 15):
            raise RadioError("no Bluetooth adapter after starting capstan-bt-uart (see journalctl -u capstan-bt-uart)")
        self.sleep(1.0)
        if self.conf().getboolean("bluetooth", "start_bluetoothd", fallback=True):
            self.must(["systemctl", "start", BLUEZ_UNIT], timeout=30)
        else:
            idx = self.hci()[3:]
            self.run(["btmgmt", "--index", idx, "le", "on"], timeout=10)
            self.must(["btmgmt", "--index", idx, "power", "on"], timeout=10)
        self.wait_for(lambda: self.bluetooth_status()["powered"], 5, step=0.5)
        return self.bluetooth_status()

    def bluetooth_off(self):
        if self.bt_kernel():
            return self.bluetooth_off_kernel()
        self.run(["systemctl", "stop", BLUEZ_UNIT], timeout=30)
        self.run(["systemctl", "stop", BT_RELAY_UNIT], timeout=30)
        rf = self.bt_rfkill()
        if rf:
            self.wr(f"{rf}/soft", "1")
        return self.bluetooth_status()

    def bluetooth_scan(self, seconds=10):
        hci = self.hci()
        if not hci:
            raise RadioError("bluetooth is off (run: capstan-sys bluetooth on)")
        rc, out, err = self.run(["timeout", str(int(seconds) + 2), "btmgmt", "--index", hci[3:], "find"],
                                timeout=int(seconds) + 10)
        if "Unable to start discovery" in out + err:
            raise RadioError((out + err).strip().splitlines()[-1])
        devs = parse_btmgmt_find(out)
        return {**self.bluetooth_status(), "scan": devs, "scan_count": len(devs)}

    # ---------------------------------------------------------------- verbs
    def status(self, radio=None):
        if radio == "wifi":
            return self.wifi_status()
        if radio == "bluetooth":
            return self.bluetooth_status()
        return {"wifi": self.wifi_status(), "bluetooth": self.bluetooth_status()}

    def handle(self, radio, op, value=None, req=None):
        if radio not in RADIOS:
            raise ValueError(f"unknown radio {radio!r}")
        params = req if isinstance(req, dict) else {}
        try:
            if op == "status":
                st = self.status(radio)
            elif op == "on":
                try:
                    st = self.wifi_on() if radio == "wifi" else self.bluetooth_on()
                except RadioError:
                    try:  # don't leave it half on (driver loaded, chip powered) after a failure
                        self.wifi_off() if radio == "wifi" else self.bluetooth_off()
                    except (RadioError, OSError):
                        pass
                    raise
                self.save(radio, True)  # only once it worked, so a failing radio isn't retried at every boot
                st["enabled"] = True
            elif op == "off":
                self.save(radio, False)
                st = self.wifi_off() if radio == "wifi" else self.bluetooth_off()
            elif op == "scan":
                st = self.wifi_scan() if radio == "wifi" else self.bluetooth_scan()
            elif op == "country" and radio == "wifi":
                st = self.wifi_country(value)
            elif op == "known" and radio == "wifi":
                st = self.wifi_known()
            elif op == "connect" and radio == "wifi":
                st = self.wifi_connect(
                    params.get("ssid", value),
                    psk=params.get("psk"),
                    hidden=bool(params.get("hidden")),
                )
            elif op == "forget" and radio == "wifi":
                st = self.wifi_forget(params.get("ssid", value))
            elif op == "autoconnect" and radio == "wifi":
                st = self.wifi_autoconnect(params.get("ssid", value), bool(params.get("on", True)))
            elif op == "reconnect" and radio == "wifi":
                st = self.wifi_reconnect()
            else:
                raise ValueError(
                    f"{radio} needs status|on|off|scan"
                    + ("|country|known|connect|forget|autoconnect|reconnect" if radio == "wifi" else "")
                )
            return {"ok": True, **st}
        except RadioErrorCode as e:
            return {"ok": False, "error": e.code, **self.status(radio)}
        except (RadioError, OSError, ValueError) as e:
            return {"ok": False, "error": str(e), **self.status(radio)}

    def restore(self):
        """Daemon start: switch on whatever the user left on. A radio left off stays off; the only thing done for
        it is cutting the Wi-Fi chip's power (power_off_when_off, the default) if nothing is using it."""
        done = {}
        for radio in RADIOS:
            if self.enabled(radio):
                done[radio] = self.handle(radio, "on")
        if not self.enabled("wifi"):
            try:
                if self.power_off_if_wanted():
                    done["wifi"] = {"ok": True, "powered_off": True, **self.wifi_status()}
            except OSError as e:
                done["wifi"] = {"ok": False, "error": f"WLAN_EN off: {e}"}
        return done


def dumps(st):
    return json.dumps(st, indent=2)
