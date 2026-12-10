#!/usr/bin/env python3
# Fake Signal K server (websocket on :3000) sending simulated wind at 10 Hz.
# For testing windscreen without a boat:  python3 tools/sim_signalk.py 3000
import os, base64, hashlib, json, math, random, socket, struct, sys, threading, time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
# Centre of the simulated apparent wind angle, degrees (negative = port). E.g. SIM_ANGLE=180 for
# wind from astern, to test the +-180 wrap.
CENTER = math.radians(float(os.environ.get("SIM_ANGLE", "20")))
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def frame(text):
    p = text.encode()
    n = len(p)
    h = bytearray([0x81])
    if n < 126:
        h.append(n)
    elif n < 65536:
        h.append(126); h += struct.pack("!H", n)
    else:
        h.append(127); h += struct.pack("!Q", n)
    return bytes(h) + p


def client(c):
    data = b""
    while b"\r\n\r\n" not in data:
        data += c.recv(4096)
    key = [l.split(b":", 1)[1].strip() for l in data.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
    acc = base64.b64encode(hashlib.sha1(key + GUID.encode()).digest()).decode()
    c.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Accept: %s\r\n\r\n" % acc).encode())
    t0 = time.time()
    off = 0.0
    try:
        while True:
            t = time.time() - t0
            base = 17 + 3 * math.sin(t / 40.0)
            gust = 9 * max(0, math.sin(t / 7.0)) ** 6
            kn = max(0, base + gust + random.gauss(0, 1.2))
            off += random.gauss(0, 0.01) + 0.004 * math.sin(t / 15.0)
            off = max(-0.55, min(0.55, off))
            ang = math.atan2(math.sin(CENTER + off), math.cos(CENTER + off))  # -pi..pi
            msg = {"context": "vessels.self", "updates": [{"timestamp": "x", "values": [
                {"path": "environment.wind.speedApparent", "value": kn * 0.514444},
                {"path": "environment.wind.angleApparent", "value": ang}]}]}
            c.sendall(frame(json.dumps(msg)))
            if int(t * 10) % 20 == 0:
                c.sendall(frame(json.dumps({"updates": [{"values": [
                    {"path": "navigation.position", "value": {"latitude": 40.9236, "longitude": 9.5172}},
                    {"path": "navigation.speedOverGround", "value": 0.05}]}]})))
            time.sleep(0.1)
    except OSError:
        pass


s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", PORT)); s.listen(5)
while True:
    c, _ = s.accept()
    threading.Thread(target=client, args=(c,), daemon=True).start()
