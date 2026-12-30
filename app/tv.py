"""Small local webOS client. All TV actions use the normal on-screen pairing flow."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / 'third_party'))
from websockets.sync.client import connect
from websockets.exceptions import WebSocketException

PORTS = {"secure": 3001, "legacy": 3000}
LAN = [ipaddress.ip_network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
PERMISSIONS = [
    "LAUNCH", "CONTROL_AUDIO", "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV",
    "CONTROL_INPUT_JOYSTICK", "CONTROL_MOUSE_AND_KEYBOARD", "CONTROL_INPUT_TEXT",
    "CONTROL_POWER", "READ_INPUT_DEVICE_LIST", "READ_RUNNING_APPS",
    "READ_APP_STATUS", "READ_INSTALLED_APPS",
]
BUTTONS = set("UP DOWN LEFT RIGHT ENTER BACK EXIT HOME MENU INFO GUIDE".split())
COMMANDS = {
    "volUp": "audio/volumeUp", "volDown": "audio/volumeDown",
    "channelUp": "tv/channelUp", "channelDown": "tv/channelDown",
    "play": "media.controls/play", "pause": "media.controls/pause",
    "rewind": "media.controls/rewind", "fastForward": "media.controls/fastForward",
    "submit": "com.webos.service.ime/sendEnterKey",
    "backspace": "com.webos.service.ime/deleteCharacters", "off": "system/turnOff",
}
TITLES = {"youtube.leanback.v4": "YouTube", "netflix": "Netflix",
          "com.webos.app.livetv": "Live TV", "com.webos.app.home": "Home"}
POINTER = "com.webos.service.networkinput/getPointerInputSocket"


class Problem(Exception):
    """A short, safe explanation for the UI."""


class Rejected(Problem):
    pass


def lan(value):
    try:
        addr = ipaddress.ip_address(value)
        return any(addr in n for n in LAN)
    except (TypeError, ValueError):
        return False


def mac_bytes(value):
    cleaned = re.sub(r"[:-]", "", value.strip())
    if not re.fullmatch(r"[0-9A-Fa-f]{12}", cleaned):
        raise Problem("Use the TV’s 12-digit network hardware address for wake.")
    raw = bytes.fromhex(cleaned)
    if raw == bytes(6) or raw[0] & 1:
        raise Problem("Check your TV’s hardware address.")
    return raw


def wake_packet(mac):
    return b"\xff" * 6 + mac_bytes(mac) * 16


def write_file(path, data):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, path)


def load_file(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return default


def discover():
    """Ask only for the LG second-screen service. Never follow external URLs."""
    service = "urn:lge-com:service:webos-second-screen:1"
    query = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
             'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ' + service + '\r\n\r\n')
    found = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.sendto(query.encode("ascii"), ("239.255.255.250", 1900))
        end = time.monotonic() + 2
        while time.monotonic() < end and len(found) < 12:
            sock.settimeout(max(.01, end - time.monotonic()))
            try:
                reply, (ip, _) = sock.recvfrom(8192)
            except TimeoutError:
                break
            if lan(ip) and service.encode() in reply.lower():
                found.add(ip)
    return sorted(found)


def volume_fields(data):
    info = data.get("volumeStatus") or data
    if not isinstance(info, dict):
        return {}
    out = {}
    level = info.get("volume")
    if isinstance(level, (float, int)) and 0 <= level <= 100:
        out["volume"] = int(level)
    muted = info.get("muted", info.get("muteStatus", info.get("mute")))
    if isinstance(muted, bool):
        out["muted"] = muted
    return out


class Session:
    def __init__(self, config):
        self.config = dict(config)
        self.ws = self.pointer = None
        self.serial = 0

    def close(self):
        for conn in (self.pointer, self.ws):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        self.pointer = self.ws = None

    def open_socket(self, path="/"):
        mode, ip = self.config["mode"], self.config["ip"]
        secure = mode == "secure"
        scheme = "wss" if secure else "ws"
        options = {}
        if secure:
            # The TV issues its own certificate. Pin it after physical approval.
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            options["ssl"] = ctx
        # Pass a preconnected socket to keep redirects and proxies off the path.
        port = PORTS[mode]
        # Retry only the socket upgrade, never replay an already-sent TV action.
        for attempt in range(2):
            sock = None
            try:
                sock = socket.create_connection((ip, port), timeout=3.5)
                # websockets handles upgrade timeouts itself; don't leave a TCP
                # connect timeout on the reader of an idle legacy connection.
                sock.settimeout(None)
                ws = connect(f"{scheme}://{ip}:{port}{path}", sock=sock, proxy=None,
                             compression=None, open_timeout=4, close_timeout=.6,
                             ping_interval=20, ping_timeout=10, max_size=4 * 1024**2, **options)
                break
            except (OSError, WebSocketException):
                if sock is not None:
                    sock.close()
                if attempt:
                    raise
                time.sleep(.2)
            except Exception:
                if sock is not None:
                    sock.close()
                raise
        if secure:
            fingerprint = hashlib.sha256(ws.socket.getpeercert(binary_form=True)).hexdigest()
            saved = self.config.get("pin")
            if saved and not hmac.compare_digest(saved, fingerprint):
                ws.close()
                raise Problem("The TV certificate changed. Check the address, then pair again if this is your LG.")
            self.config["pin"] = fingerprint
        return ws

    def register(self, prompt):
        self.ws = self.open_socket()
        info = {"forcePairing": False, "pairingType": "PROMPT",
                "manifest": {"manifestVersion": 1, "appVersion": "1.0",
                             "permissions": PERMISSIONS}}
        if self.config.get("key"):
            info["client-key"] = self.config["key"]
        self.ws.send(json.dumps({"id": "pair", "type": "register", "payload": info}))
        if not self.config.get("key"):
            prompt()
        end = time.monotonic() + 60
        while True:
            remain = end - time.monotonic()
            if remain <= 0:
                raise TimeoutError
            msg = json.loads(self.ws.recv(timeout=remain))
            payload = msg.get("payload") or {}
            if msg.get("type") == "registered":
                key = payload.get("client-key") or self.config.get("key")
                if not isinstance(key, str) or not key:
                    raise Problem("The TV did not save a pairing. Please try again.")
                self.config["key"] = key
                return
            if msg.get("type") == "error":
                raise Problem("Pairing was declined. Check LG Connect Apps, then select Pair again.")
            if payload.get("pairingType") == "PROMPT":
                prompt()

    def request(self, action, params=None, timeout=4):
        self.serial += 1
        ident = "br" + str(self.serial)
        self.ws.send(json.dumps({"id": ident, "type": "request",
                                 "uri": "ssap://" + action, "payload": params or {}}))
        end = time.monotonic() + timeout
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            message = json.loads(self.ws.recv(timeout=remaining))
            if message.get("id") != ident:
                continue
            data = message.get("payload") or {}
            if message.get("type") == "error" or data.get("returnValue") is False:
                raise Rejected("The TV declined this control. It may be unavailable in the current app.")
            return data

    def point(self, wire):
        if self.pointer is None or self.pointer.close_code is not None:
            try:
                endpoint = self.request(POINTER)["socketPath"]
                uri = urlsplit(endpoint)
                if uri.scheme not in ("ws","wss") or not uri.path.startswith("/") or uri.path.startswith("//"):
                    raise ValueError
                # Only the temporary path is used. Reuse the chosen TV and transport.
                self.pointer = self.open_socket(uri.path + ("?" + uri.query if uri.query else ""))
            except (Rejected, ValueError, KeyError, OSError, WebSocketException) as exc:
                raise Problem("Pointer controls are unavailable. Try pairing again or use volume and inputs.") from exc
        try:
            self.pointer.send(wire + "\n\n")
        except (OSError, WebSocketException) as exc:
            self.pointer.close()
            self.pointer = None
            raise Problem("Pointer disconnected. Tap the control again.") from exc

    def act(self, action, value, state):
        if action in BUTTONS:
            self.point("type:button\nname:" + action)
        elif action == "click":
            self.point("type:click")
        elif action == "move":
            if not isinstance(value, list) or len(value) != 2 or not all(type(n) is int and abs(n)<=150 for n in value):
                raise Problem("Invalid motion.")
            self.point(f"type:move\ndx:{value[0]}\ndy:{value[1]}\ndown:0")
        elif action == "app":
            if value not in [a["id"] for a in state["apps"]]:
                raise Problem("Choose a listed app.")
            self.request("system.launcher/launch", {"id": value})
        elif action == "input":
            if value not in [i["id"] for i in state["inputs"]]:
                raise Problem("Choose a listed input.")
            self.request("tv/switchInput", {"inputId": value})
        elif action == "text":
            if not isinstance(value,str) or not 1 <= len(value) <= 256:
                raise Problem("Enter 1 to 256 characters.")
            try:
                self.request("com.webos.service.ime/insertText", {"text": value, "replace": False})
            except Rejected as exc:
                raise Problem("Select a text field on the TV first. Some apps use their own keyboard.") from exc
        elif action == "mute":
            muted = state.get("muted")
            if muted is None:
                muted = volume_fields(self.request("audio/getVolume")).get("muted")
            if muted is None:
                raise Problem("The TV did not report mute status.")
            self.request("audio/setMute", {"mute": not muted})
            return {"muted": not muted}
        elif action in COMMANDS:
            params = {"count":1} if action == "backspace" else {}
            reply = self.request(COMMANDS[action], params)
            if action in ("volUp","volDown"):
                return volume_fields(reply)
        else:
            raise Problem("Unknown control.")
        return {}

    def inventory(self):
        apps, sources = [], []
        try:
            result = self.request("tv/getExternalInputList",timeout=2.5)
            for item in result.get("devices", []):
                ident = item.get("id","")
                if isinstance(ident,str) and ident and len(ident)<=80:
                    sources.append({"id":ident, "title":str(item.get("label") or ident)[:64]})
        except (Rejected,TimeoutError):
            pass
        try:
            result = self.request("com.webos.applicationManager/listLaunchPoints",timeout=2.5)
            for item in result.get("launchPoints", []):
                ident = item.get("id")
                if isinstance(ident,str) and ident and item.get("visible",True) and len(ident)<=200:
                    apps.append({"id":ident, "title":str(item.get("title") or ident)[:72]})
        except (Rejected,TimeoutError):
            pass
        if not sources:
            sources = [{"id": f"HDMI_{i}", "title":f"HDMI {i}"} for i in range(1,4)]
        if not apps:
            apps = [{"id":k,"title":v} for k,v in TITLES.items() if v in ("YouTube","Netflix")]
        apps.sort(key=lambda a:(a["title"].lower() not in ("youtube","netflix","prime video"),a["title"].lower()))
        return {"apps": apps[:150], "inputs": sources[:32]}

    def live(self, state):
        changes = {}
        try:
            changes.update(volume_fields(self.request("audio/getVolume",timeout=2.5)))
        except Rejected:
            pass
        try:
            ident = self.request("com.webos.applicationManager/getForegroundAppInfo",
                                 timeout=2.5).get("appId","")
            names = {a["id"]:a["title"] for a in state["apps"]}
            label = names.get(ident) or TITLES.get(ident)
            if not label and re.search(r"hdmi\d+$",ident,re.I):
                label = "HDMI " + re.search(r"\d+$",ident)[0]
            changes["current"] = label or ""
        except Rejected:
            pass
        return changes


class Remote:
    """One TV connection shared by clients. Never replay a button after reconnect."""
    def __init__(self, folder):
        self.path = folder / "tv.json"
        self.guard = threading.RLock()
        self.io = threading.Lock()
        self.saved = load_file(self.path, {})
        self.session = None
        self.retries = 0
        self.due = time.monotonic() if self.saved else float("inf")
        self.stopped = threading.Event()
        self.view = {
            "phase":"setup", "message":"Choose your TV to start.",
            "ip":self.saved.get("ip",""), "mode":self.saved.get("mode","secure"),
            "mac":self.saved.get("mac",""), "paired":bool(self.saved),
            "apps":[], "inputs":[], "volume":None, "muted":None, "current":"",
        }
        if self.saved:
            self.view.update(phase="connecting", message="Restoring your TV connection…")
        self.thread = threading.Thread(target=self.maintain,daemon=True)
        self.thread.start()

    def update(self, **values):
        with self.guard:
            self.view.update(values)

    def status(self):
        with self.guard:
            return dict(self.view)

    def disconnect(self):
        session, self.session = self.session, None
        if session:
            session.close()

    def unavailable(self, message):
        self.disconnect()
        if self.saved:
            self.retries += 1
            self.due = time.monotonic() + min(30, 2 ** min(self.retries,5))
            self.update(phase="offline", message=message + " Retrying automatically.",
                        ip=self.saved["ip"], mode=self.saved["mode"], mac=self.saved.get("mac",""))
        else:
            self.due = float("inf")
            self.update(phase="error",message=message)

    def begin(self, data):
        ip = str(data.get("ip","")).strip()
        mode = data.get("mode","secure")
        if not lan(ip) or mode not in ("secure","legacy"):
            raise Problem("Enter your TV’s local IPv4 address from Network settings.")
        mac = str(data.get("mac","")).strip()
        if mac:
            mac = mac_bytes(mac).hex(":").upper()
        if not self.io.acquire(timeout=.45):
            raise Problem("A TV request is in progress. Give it a moment.")
        config = {"ip":ip,"mode":mode,"mac":mac}
        if not data.get("fresh") and ip == self.saved.get("ip") and mode == self.saved.get("mode"):
            config = {**self.saved, **config}
        self.update(phase="connecting",ip=ip,mode=mode,mac=mac,message="Contacting your TV…")
        self.due=float("inf")
        def work():
            try:
                self.link(config, manual=True)
            finally:
                self.io.release()
        threading.Thread(target=work,daemon=True).start()

    def link(self, config, manual=False):
        self.disconnect()
        candidate = Session(config)
        def prompt():
            self.update(phase="pairing",message="Approve the connection on the TV. You have up to 60 seconds.")
        try:
            candidate.register(prompt)
            if self.stopped.is_set():
                candidate.close()
                return
            if self.saved != candidate.config:
                try:
                    write_file(self.path,candidate.config)
                except OSError as e:
                    raise Problem("Cannot save pairing. Make sure the host can write its settings folder.") from e
            self.session = candidate
            self.saved = candidate.config
            self.retries = 0
            self.update(phase="ready",message="Connected",paired=True,
                        ip=config["ip"],mode=config["mode"],mac=config.get("mac",""),
                        current="",apps=[],inputs=[],volume=None,muted=None)
            self.update(**candidate.inventory())
            self.due=time.monotonic()
            self.refresh()
        except Exception as e:
            candidate.close()
            self.session = None
            pairing = self.status()["phase"]=="pairing"
            if isinstance(e, Problem) or pairing:
                self.update(phase="error",message=str(e) if isinstance(e,Problem) else
                            "Pairing did not finish. Turn the TV on and approve the next prompt.")
                self.due=float("inf")
            elif manual and (not config.get("key") or config.get("ip")!=self.saved.get("ip")):
                self.due = float("inf")
                self.update(phase="error",message="Couldn’t reach webOS. Check Wi-Fi, the TV address and LG Connect Apps.")
            else:
                self.unavailable("TV unreachable.")

    def refresh(self):
        self.update(**self.session.live(self.status()))
        self.due=time.monotonic()+4

    def maintain(self):
        while not self.stopped.wait(.35):
            if self.due > time.monotonic() or not self.io.acquire(blocking=False):
                continue
            try:
                if self.session:
                    self.refresh()
                elif self.saved:
                    self.link(self.saved)
            except Exception:
                self.unavailable("Lost the TV connection.")
            finally:
                self.io.release()

    def action(self, data):
        action = data.get("action")
        if not isinstance(action,str):
            raise Problem("Choose a control.")
        if self.status()["phase"]!="ready":
            raise Problem("The TV is not connected.")
        if not self.io.acquire(timeout=2.2):
            raise Problem("TV is busy. Try again.")
        try:
            if not self.session:
                raise Problem("Connection changed. Try again.")
            if action=="off" and data.get("confirm") is not True:
                raise Problem("Confirm power off first.")
            self.update(**self.session.act(action,data.get("value"),self.status()))
            if action=="off":
                self.standby()
            elif action in ("volUp","volDown","mute","input","app","HOME"):
                self.due = time.monotonic() + .4
        except Problem:
            raise
        except (WebSocketException, OSError, ValueError, KeyError, TypeError) as exc:
            if action=="off":
                self.standby()
                return
            self.unavailable("Lost the TV connection.")
            raise Problem("Connection lost. The command won’t be repeated.") from exc
        finally:
            self.io.release()

    def standby(self):
        self.disconnect()
        self.due=time.monotonic()+15
        self.update(phase="standby",message="Power off requested.",current="",volume=None,muted=None)

    def wake(self):
        if not self.saved.get("mac"):
            raise Problem("Add the TV’s network hardware address in Connection first.")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            out.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
            out.sendto(wake_packet(self.saved["mac"]),("255.255.255.255",9))
        self.retries=0
        self.due=time.monotonic()+2
        self.update(phase="connecting",message="Wake sent. Waiting for your TV…")

    def close(self):
        self.stopped.set()
        if self.io.acquire(timeout=1.5):
            try:
                self.disconnect()
            finally:
                self.io.release()
