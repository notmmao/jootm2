"""在生产/指定主机预注册一个冷启动探针账号并建角（幂等：已存在则仅登录）。

用法:
  D:/Python310/python.exe scripts/probe_setup_account.py --host mir2.notmmao.com --port 443 --tls
"""
from __future__ import annotations
import argparse, base64, json, os, socket, ssl, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_ws as S


class WSS(S.WS):
    def __init__(self, host, port, path, timeout=3.0):
        raw = socket.create_connection((host, port), timeout=8)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        self.sock.settimeout(timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\n"
               "Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        while b"\r\n\r\n" not in self.buf:
            c = self.sock.recv(4096)
            if not c:
                raise RuntimeError("closed in handshake")
            self.buf += c
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        self.status = head.split(b"\r\n")[0].decode(errors="replace")
        assert "101" in self.status, self.status


def collect(ws, seconds=2.0):
    ws.sock.settimeout(0.6)
    out = []
    end = time.time() + seconds
    while time.time() < end:
        try:
            m = ws.recv()
            if m:
                out.append(m)
        except (socket.timeout, TimeoutError):
            continue
        except Exception:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="mir2.notmmao.com")
    ap.add_argument("--port", type=int, default=443)
    ap.add_argument("--tls", action="store_true", default=True)
    ap.add_argument("--user", default="netprobe1126")
    ap.add_argument("--pwd", default="probe123")
    ap.add_argument("--char", default="NetHero")
    a = ap.parse_args()

    ws = WSS(a.host, a.port, "/ws")
    ws.send({"type": "register", "username": a.user, "password": a.pwd})
    r = collect(ws)
    print("register:", [(m.get("type"), m.get("ok"), m.get("error") or m.get("message", ""))
                        for m in r if m.get("type") in ("registerResult", "result", "error")][:3])
    ws.send({"type": "login", "username": a.user, "password": a.pwd})
    r = collect(ws)
    login = [m for m in r if "ogin" in str(m.get("type", "")) or m.get("type") == "authResult"]
    print("login:", [(m.get("type"), m.get("ok")) for m in login][:3])
    got = None
    for m in r:
        if m.get("token") or m.get("accessToken"):
            got = m.get("token") or m.get("accessToken")
    if got:
        print("token ok:", str(got)[:16] + "...")
    ws.send({"type": "listCharacters"})
    r = collect(ws)
    chars = []
    for m in r:
        if isinstance(m.get("characters"), list):
            chars = m["characters"]
    print("characters:", [c.get("name") for c in chars])
    names = {c.get("name") for c in chars}
    if a.char not in names:
        ws.send({"type": "createCharacter", "name": a.char, "sex": 0, "hair": 1, "job": 0})
        r = collect(ws, 3.0)
        print("create:", [(m.get("type"), m.get("ok")) for m in r
                          if m.get("type") in ("characterCreated", "characters", "error", "result")][:3])
    else:
        print("character exists, skip create")
    ws.close()


if __name__ == "__main__":
    main()
