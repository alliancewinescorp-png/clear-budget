"""
ClearBudget Home Wi-Fi Auto-Sync Receiver (SERA-Style Local LAN Only).

100% Private Home Router LAN Only:
- ZERO cloud servers. ZERO external internet calls. ZERO cookies. ZERO accounts.
- Strictly enforces RFC-1918 private LAN & loopback client IPs only.
- Supports unlimited paired wireless devices (+ Add Device: Android phones,
  iPhones, iPads, tablets, laptops) with 6-digit Pairing Codes and per-device
  cryptographic tokens.
- Two-way deterministic merge (`merge_sync_pack`) keeps Desktop and wireless
  devices automatically synchronized whenever they are on the same Home Wi-Fi.
"""

from __future__ import annotations

import ipaddress
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .engine import create_sync_pack, generate_id, merge_sync_pack, now_ms

DEFAULT_SYNC_PORT = 47821


def is_private_lan_ip(ip_str: str) -> bool:
    """Returns True ONLY for loopback and RFC-1918 / link-local private LAN addresses."""
    try:
        cleaned = ip_str.split("%")[0].strip()
        addr = ipaddress.ip_address(cleaned)
        if addr.is_loopback or addr.is_private or addr.is_link_local:
            return True
        return False
    except ValueError:
        return False


def detect_local_lan_ip() -> str:
    """Finds the computer's private Home Wi-Fi IPv4 address without sending any packets."""
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            candidate = str(info[4][0])
            if candidate != "127.0.0.1" and is_private_lan_ip(candidate):
                return candidate
    except Exception:
        pass
    try:
        # UDP connect to RFC-1918 router address never transmits a packet; reads OS routing table
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.168.1.1", 1))
            candidate = s.getsockname()[0]
            if candidate and candidate != "0.0.0.0" and is_private_lan_ip(candidate):
                return candidate
        finally:
            s.close()
    except Exception:
        pass
    return "127.0.0.1"


def _companion_html(host_name: str) -> str:
    """Minimal SERA-styled Home Wi-Fi companion page for iPads, iPhones & tablets (0 cookies, 0 CDN)."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ClearBudget Home Sync — {host_name}</title>
<style>
body{{margin:0;background:#000;color:#e0e3e5;font-family:-apple-system,Segoe UI,sans-serif;padding:18px}}
.shell{{max-width:460px;margin:0 auto;border:1.5px solid #80ffff;border-radius:16px;padding:18px;background:#14181c}}
h2{{margin:0 0 6px;color:#fff;font-size:20px}}
p{{color:#aaacae;font-size:13px;margin:4px 0 14px}}
label{{display:block;font-size:12px;color:#aaacae;margin:10px 0 4px}}
input,select{{width:100%;box-sizing:border-box;background:#000;color:#fff;border:1.4px solid #666b70;border-radius:12px;padding:10px 12px;font-size:15px}}
button{{width:100%;margin-top:14px;background:#0ba87c;color:#fff;border:none;border-radius:20px;padding:11px;font-size:15px;font-weight:600;cursor:pointer}}
button.sec{{background:#000;border:1.4px solid #666b70;color:#e0e3e5}}
.msg{{margin-top:12px;font-size:13px;color:#80ffff;min-height:18px}}
.hidden{{display:none}}
</style>
</head>
<body>
<div class="shell">
  <h2>ClearBudget Home Sync</h2>
  <p>Private Home Wi-Fi Only · Zero Cloud · Zero Cookies</p>
  <div id="pairBox">
    <label>This Device Name (e.g. My iPad / iPhone)</label>
    <input id="devName" value="My Tablet">
    <label>6-Digit Pairing Code (shown on Desktop)</label>
    <input id="code" placeholder="123456" inputmode="numeric">
    <button onclick="pairNow()">Connect Device to Desktop</button>
  </div>
  <div id="entryBox" class="hidden">
    <label>Date</label>
    <input id="txDate" type="date">
    <label>Business / Merchant</label>
    <input id="txBiz" placeholder="e.g. Trader Joe's">
    <label>Amount</label>
    <input id="txAmt" type="number" step="0.01" placeholder="0.00">
    <button onclick="sendTx()">Save &amp; Sync to Desktop</button>
    <button class="sec" onclick="disconnect()">Disconnect Device</button>
  </div>
  <div class="msg" id="msg"></div>
</div>
<script>
const storeKey='cb_lan_token';
const today=new Date().toISOString().slice(0,10);
document.getElementById('txDate').value=today;
function showState(){{
  const tok=localStorage.getItem(storeKey);
  document.getElementById('pairBox').classList.toggle('hidden',!!tok);
  document.getElementById('entryBox').classList.toggle('hidden',!tok);
}}
async function pairNow(){{
  const res=await fetch('/api/pair',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{code:document.getElementById('code').value.trim(),deviceName:document.getElementById('devName').value.trim()||'Wireless Device',deviceType:'Tablet / Phone'}})}});
  const j=await res.json();
  if(!res.ok){{document.getElementById('msg').textContent=j.error||'Pairing failed';return;}}
  localStorage.setItem(storeKey,j.token);
  document.getElementById('msg').textContent='Connected! Entries will sync directly to your Desktop.';
  showState();
}}
async function sendTx(){{
  const tok=localStorage.getItem(storeKey);
  const biz=document.getElementById('txBiz').value.trim();
  const amt=parseFloat(document.getElementById('txAmt').value);
  const d=document.getElementById('txDate').value||today;
  if(!biz||!(amt>0)){{document.getElementById('msg').textContent='Enter Business and Amount.';return;}}
  const res=await fetch('/api/quick-tx',{{method:'POST',headers:{{'Content-Type':'application/json','X-CB-Token':tok}},body:JSON.stringify({{date:d,merchant:biz,amount:amt}})}});
  const j=await res.json();
  document.getElementById('msg').textContent=res.ok?('Synced '+biz+' to Desktop!'):(j.error||'Sync failed');
  if(res.ok){{document.getElementById('txBiz').value='';document.getElementById('txAmt').value='';}}
}}
function disconnect(){{localStorage.removeItem(storeKey);showState();document.getElementById('msg').textContent='Disconnected.';}}
showState();
</script>
</body>
</html>"""


class HomeLanSyncServer:
    """
    Opt-in local Home Wi-Fi sync receiver (SERA Phone Sync style).
    Binds locally and only accepts connections from private Home Wi-Fi / loopback IPs.
    """

    def __init__(
        self,
        get_data: Callable[[], dict[str, Any]],
        apply_merged_data: Callable[[dict[str, Any], str], None],
        port: int = DEFAULT_SYNC_PORT,
    ) -> None:
        self._get_data = get_data
        self._apply_merged_data = apply_merged_data
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._active_code: str | None = None
        self._code_expires_at: float = 0.0
        self._activity_log: list[str] = []

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def lan_url(self) -> str:
        return f"http://{detect_local_lan_ip()}:{self.port}"

    def recent_activity(self) -> list[str]:
        with self._lock:
            return list(self._activity_log[-20:])

    def _log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._lock:
            self._activity_log.append(f"[{stamp}] {msg}")
            if len(self._activity_log) > 60:
                self._activity_log = self._activity_log[-60:]

    def generate_pairing_code(self, ttl_seconds: int = 600) -> tuple[str, str]:
        """Generates a fresh 6-digit Pairing Code for connecting a phone/iPad/tablet."""
        code = f"{secrets.randbelow(900000) + 100000}"
        with self._lock:
            self._active_code = code
            self._code_expires_at = time.time() + ttl_seconds
        self._log(f"Generated 6-digit pairing code (valid {ttl_seconds // 60} min).")
        return code, self.lan_url

    def start(self) -> str:
        if self._server is not None:
            return self.lan_url

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _format: str, *_args: Any) -> None:
                return  # Keep console silent

            def _reject_if_not_lan(self) -> bool:
                client_ip = str(self.client_address[0])
                if not is_private_lan_ip(client_ip):
                    self._send_json(403, {"error": "Blocked: Home Wi-Fi private LAN only."})
                    return True
                return False

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length <= 0 or length > 25 * 1024 * 1024:
                    return {}
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8"))

            def _find_paired_device(self, token: str) -> dict[str, Any] | None:
                if not token:
                    return None
                data = parent._get_data()
                devices = data.get("settings", {}).get("pairedDevices", [])
                for dev in devices:
                    if secrets.compare_digest(str(dev.get("token", "")), token):
                        return dev
                return None

            def do_GET(self) -> None:
                if self._reject_if_not_lan():
                    return
                if self.path == "/api/ping":
                    data = parent._get_data()
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "app": "ClearBudget",
                            "deviceName": data.get("settings", {}).get("deviceName", "Home Desktop"),
                        },
                    )
                    return
                if self.path in ("/", "/index.html"):
                    data = parent._get_data()
                    html = _companion_html(data.get("settings", {}).get("deviceName", "Home Desktop")).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(html)
                    return
                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:
                if self._reject_if_not_lan():
                    return
                try:
                    body = self._read_json()
                except Exception:
                    self._send_json(400, {"error": "Invalid JSON body."})
                    return

                if self.path == "/api/pair":
                    code = str(body.get("code", "")).strip()
                    dev_name = str(body.get("deviceName", "Wireless Device")).strip() or "Wireless Device"
                    dev_type = str(body.get("deviceType", "Phone / Tablet")).strip() or "Phone / Tablet"
                    with parent._lock:
                        valid = (
                            parent._active_code is not None
                            and time.time() <= parent._code_expires_at
                            and secrets.compare_digest(parent._active_code, code)
                        )
                        if valid:
                            parent._active_code = None
                    if not valid:
                        self._send_json(403, {"error": "Invalid or expired 6-digit pairing code."})
                        return

                    token = secrets.token_hex(24)
                    data = json.loads(json.dumps(parent._get_data()))
                    devices = data.setdefault("settings", {}).setdefault("pairedDevices", [])
                    new_dev = {
                        "id": generate_id("dev"),
                        "name": dev_name,
                        "deviceType": dev_type,
                        "token": token,
                        "pairedAt": time.strftime("%Y-%m-%d %H:%M"),
                        "lastSyncedAt": time.strftime("%Y-%m-%d %H:%M"),
                    }
                    devices.append(new_dev)
                    data["settings"]["updatedAt"] = now_ms()
                    parent._log(f"Paired wireless device: {dev_name} ({dev_type})")
                    parent._apply_merged_data(data, f"Connected wireless device '{dev_name}' on Home Wi-Fi.")
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "deviceId": new_dev["id"],
                            "token": token,
                            "desktopName": data["settings"].get("deviceName", "Home Desktop"),
                        },
                    )
                    return

                token = str(self.headers.get("X-CB-Token", "")).strip()
                dev = self._find_paired_device(token)
                if dev is None:
                    self._send_json(401, {"error": "Device not paired or token revoked."})
                    return

                if self.path == "/api/sync":
                    incoming_pack = body.get("pack") if isinstance(body.get("pack"), dict) else body
                    current = json.loads(json.dumps(parent._get_data()))
                    merged, summary = merge_sync_pack(current, incoming_pack)
                    for d in merged.get("settings", {}).get("pairedDevices", []):
                        if d.get("id") == dev.get("id"):
                            d["lastSyncedAt"] = time.strftime("%Y-%m-%d %H:%M")
                    parent._log(
                        f"Auto-synced with {dev['name']}: +{summary['transactionsAdded']} new, "
                        f"{summary['transactionsUpdated']} updated."
                    )
                    parent._apply_merged_data(
                        merged,
                        f"Home Wi-Fi Auto-Sync with {dev['name']} (+{summary['transactionsAdded']} new).",
                    )
                    reply_pack = create_sync_pack(merged, include_receipts=True)
                    self._send_json(200, {"ok": True, "summary": summary, "pack": reply_pack})
                    return

                if self.path == "/api/quick-tx":
                    merch = str(body.get("merchant", "")).strip()
                    date_str = str(body.get("date", "")).strip() or time.strftime("%Y-%m-%d")
                    try:
                        amt = round(float(body.get("amount", 0.0)), 2)
                        if amt <= 0 or not merch:
                            raise ValueError
                    except ValueError:
                        self._send_json(400, {"error": "Provide business name and positive amount."})
                        return
                    current = json.loads(json.dumps(parent._get_data()))
                    now = now_ms()
                    current["transactions"].insert(
                        0,
                        {
                            "id": generate_id("tx"),
                            "date": date_str,
                            "merchant": merch,
                            "amount": amt,
                            "type": "expense",
                            "categoryId": "cat_other",
                            "creditCardId": "",
                            "paidByMemberId": "member_primary",
                            "splitMode": "personal",
                            "note": f"Synced from {dev['name']}",
                            "tripTag": current.get("settings", {}).get("activeTripTag", ""),
                            "updatedAt": now,
                            "deviceId": dev["id"],
                        },
                    )
                    for d in current.get("settings", {}).get("pairedDevices", []):
                        if d.get("id") == dev.get("id"):
                            d["lastSyncedAt"] = time.strftime("%Y-%m-%d %H:%M")
                    parent._log(f"Received {merch} ({amt:.2f}) from {dev['name']}.")
                    parent._apply_merged_data(current, f"Synced '{merch}' from {dev['name']}.")
                    self._send_json(200, {"ok": True})
                    return

                self._send_json(404, {"error": "Not found"})

        # Try binding requested port; fall back to ephemeral port if busy
        try:
            self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        except OSError:
            self._server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.port = int(self._server.server_address[1])

        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self._log(f"Home Wi-Fi Sync started at {self.lan_url}")
        return self.lan_url

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self._thread = None
            self._log("Home Wi-Fi Sync stopped.")
