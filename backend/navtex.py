"""NAVTEX heard through public KiwiSDR receivers: the coastal warnings each station sends on 518 kHz, decoded here.

Each NAVTEX station sends in its own 10 minutes of every 4 hours (its letter, A to X, says which). At that time a
receiver near it, from the public KiwiSDR list, is tuned to it for those minutes, and what it hears is decoded: FSK at
100 baud, 170 Hz shift, CCIR 476 characters each sent twice (SITOR-B forward error correction). The messages heard go
to enc/navtex/heard.json, which navwarnings.py reads with PA2OHH's.

Owners lend these receivers to anyone, a few at a time: so each station is heard only every LISTEN_EVERY, from one
receiver, for no longer than it is sending, and on ADPCM-compressed audio."""
import base64
import datetime
import json
import math
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent.parent / "enc" / "navtex"
HEARD = HERE / "heard.json"
STATIONS = HERE / "stations.json"
RECEIVERS = HERE / "receivers.json"
STATION_LIST = "https://en.wikipedia.org/w/index.php?title=List_of_Navtex_stations&action=raw"
RECEIVER_LIST = "http://rx.linkfanel.net/kiwisdr_com.js"  # the public KiwiSDR list, as one file
LISTS_FRESH = 7 * 86400  # s
RECEIVERS_FRESH = 3600  # s: who's up and how busy changes through the day
AGENT = "Mariner Domain Awareness"
IDENT = "MDA-NAVTEX"  # shown to the receiver's owner as the user
FREQ = 518.0  # kHz: the international (English) channel
TONE = 1000.0  # Hz: where its centre lands in the audio, with the receiver tuned this far below it
SHIFT = 85.0  # Hz either side
BAUD = 100.0
SLOT = 600  # s: a station's 10 minutes
CYCLE = 4 * 3600  # s: a station's turn comes round every 4 hours
LISTEN_EVERY = 8 * 3600  # s: each station heard every other turn, to go easy on the receivers
NEAREST = 400  # nm: a receiver further from its station than this rarely hears it in the day
AT_ONCE = 4  # receivers in use at one time, at most
EARLY = 30  # s before a station's turn to be listening: its first message starts with it
QUIET = 90  # s of nothing readable: the station's done, or not heard
KEEP = 8 * 86400  # s of messages kept
NM = 1852

# CCIR 476: each code has four bits of seven set. Letters and figures, by code (first bit sent the lowest)
LETTERS = {23: "J", 27: "F", 29: "C", 30: "K", 39: "W", 43: "Y", 45: "P", 46: "Q", 53: "G", 57: "M", 58: "X", 60: "V",
           71: "A", 75: "S", 77: "I", 78: "U", 83: "D", 85: "R", 86: "E", 89: "N", 92: " ", 99: "Z", 101: "L", 105: "H",
           108: "\n", 113: "O", 114: "B", 116: "T", 120: "\r"}
FIGURES = {23: "\a", 27: "!", 29: ":", 30: "(", 39: "2", 43: "6", 45: "0", 46: "1", 53: "&", 57: ".", 58: "/", 60: "=",
           71: "-", 75: "'", 77: "8", 78: "7", 83: "", 85: "4", 86: "3", 89: ",", 92: " ", 99: "+", 101: ")", 105: "£",
           108: "\n", 113: "9", 114: "?", 116: "5", 120: "\r"}
TO_FIGURES, TO_LETTERS = 54, 90
VALID = {c for c in range(128) if bin(c).count("1") == 4}
MESSAGE = re.compile(r"ZCZC ?([A-Z]{2}\d\d)\s(.*?)(?:NNNN|\Z)", re.DOTALL)

lock = threading.Lock()  # heard.json


# ---- the station list and the receivers ---------------------------------------------------------------------------

def get(url: str, timeout: float = 30) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=timeout) as res:
        return res.read()


def stations_from(wikitext: str) -> list:
    """The 518 kHz stations in Wikipedia's list: letter, name, position, NAVAREA and range."""
    out, navarea, channel = [], None, None
    # each row, and the headings between tables, in the order they come
    for piece in re.split(r"\n\|-|\n(?===)|\n(?=\d{3,4}(?:\.\d)?(?:&nbsp;|\s)kHz)", wikitext):
        if found := re.match(r"==\s*Navarea\s*(\d+)", piece, re.I):
            navarea = int(found[1])
        elif found := re.match(r"(\d{3,4}(?:\.\d)?)(?:&nbsp;|\s)kHz", piece):
            channel = float(found[1])
        elif station := _station(piece, navarea, channel):
            out.append(station)
    return out


def _station(row: str, navarea: int | None, channel: float | None) -> dict | None:
    """A row of the list, or None. The tables differ: some lead with the NAVAREA and channel, some have a State
    column, some no range."""
    cells = [c.strip() for c in re.findall(r"^\|(?!-)\s*(.*)$", row, re.M)]
    if cells and (lead := re.fullmatch(r"\d+\s*\|\|\s*([\d.]+)", cells[0])):
        channel, cells = float(lead[1]), cells[1:]
    coord = re.search(r"\{\{coord\|([^}]*)\}\}", row)
    if channel != FREQ or len(cells) < 4 or not coord or not re.fullmatch(r"[A-X]", cells[0]):
        return None
    parts = [p.strip() for p in coord[1].split("|")][:8]
    hemis = [i for i, p in enumerate(parts) if p in ("N", "S", "E", "W")][:2]
    if len(hemis) < 2:
        return None
    try:
        lat = sum(float(v or 0) / 60**k for k, v in enumerate(parts[: hemis[0]]))
        lon = sum(float(v or 0) / 60**k for k, v in enumerate(parts[hemis[0] + 1 : hemis[1]]))
    except ValueError:
        return None
    if "no" in cells[-1].lower() and "yes" not in cells[-1].lower():
        return None
    after = cells[next(i for i, c in enumerate(cells) if "{{coord" in c) + 1 :]
    return {
        "letter": cells[0],
        "name": re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", cells[1]),
        "navarea": navarea,
        "lat": round(-lat if parts[hemis[0]] == "S" else lat, 4),
        "lon": round(-lon if parts[hemis[1]] == "W" else lon, 4),
        "range": next((int(c) for c in after if c.isdigit()), NEAREST),
    }


def receivers_from(js: str) -> list:
    """Public KiwiSDRs that are up, can tune 518 kHz and have room: url and position."""
    body = re.sub(r",\s*([\]}])", r"\1", js[js.index("[") : js.rindex("]") + 1])
    out = []
    for rx in json.loads(body):
        try:
            lat, lon = map(float, rx["gps"].strip("()").split(","))
            low = int(rx["bands"].split("-")[0])
            room = int(rx["users"]) < int(rx["users_max"])
        except (KeyError, ValueError):
            continue
        if rx.get("offline") == "no" and rx.get("status") == "active" and low <= FREQ * 1000 and room and rx.get("url"):
            out.append({"url": rx["url"], "lat": lat, "lon": lon, "name": rx.get("name", "")})
    return out


def cached(path: Path, url: str, fresh: float, parse) -> list:
    """A list fetched and kept, fetched again once old; the old one stands if the site can't be reached."""
    if path.exists() and time.time() - path.stat().st_mtime < fresh:
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        items = parse(get(url).decode("utf-8", "replace"))
        if items:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(items), encoding="utf-8")
            return items
    except (OSError, ValueError):
        pass
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def miles(a: dict, b: dict) -> float:
    """Great-circle distance in nautical miles."""
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h)) / NM


def slot_start(letter: str, now: float) -> float:
    """When this letter's latest 10 minutes began (A at 00:00, B at 00:10, ... X at 03:50, every 4 hours)."""
    offset = (ord(letter) - ord("A")) * SLOT
    return now - ((now - offset) % CYCLE)


# ---- a websocket, enough for a KiwiSDR ---------------------------------------------------------------------------

class Socket:
    def __init__(self, url: str, path: str, timeout: float = 15):
        for _ in range(3):  # (the kiwisdr.com proxies send plain http on to https)
            parts = urllib.parse.urlparse(url)
            secure = parts.scheme == "https"
            self.sock = socket.create_connection((parts.hostname, parts.port or (443 if secure else 80)), timeout=timeout)
            if secure:
                self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=parts.hostname)
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                               f"User-Agent: {AGENT}\r\n\r\n").encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = self.sock.recv(1024)
                if not chunk:
                    raise OSError("closed during handshake")
                head += chunk
            status = head.split(b"\r\n")[0].decode("latin-1")
            moved = re.search(rb"\r\nlocation:\s*(\S+)", head, re.I)
            if " 101 " in status:
                self.buffer = head.split(b"\r\n\r\n", 1)[1]
                return
            self.sock.close()
            if not (re.search(r" 30[1278] ", status) and moved):
                raise OSError(status)
            target = urllib.parse.urlparse(moved[1].decode("latin-1"))
            url, path = f"{target.scheme}://{target.netloc}", target.path + (f"?{target.query}" if target.query else "")
        raise OSError("too many redirects")

    def _read(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("closed")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def send(self, text: str, opcode: int = 1) -> None:
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        head = bytes([0x80 | opcode]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> bytes:
        data = b""
        while True:
            first, second = self._read(2)
            n = second & 0x7F
            n = struct.unpack(">H", self._read(2))[0] if n == 126 else struct.unpack(">Q", self._read(8))[0] if n == 127 else n
            mask = self._read(4) if second & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            opcode = first & 0x0F
            if opcode == 8:
                raise OSError("closed by the receiver")
            if opcode == 9:
                self.send(payload.decode("latin-1"), 10)
                continue
            data += payload
            if first & 0x80 and opcode != 10:
                return data

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# ---- IMA ADPCM, as the KiwiSDR compresses its audio ---------------------------------------------------------------

STEPS = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97,
         107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
         876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428,
         4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350,
         22385, 24623, 27086, 29794, 32767]
INDEX_MOVE = [-1, -1, -1, -1, 2, 4, 6, 8]


class Adpcm:
    def __init__(self):
        self.index, self.value = 0, 0

    def decode(self, data: bytes) -> list:
        out = []
        for byte in data:
            for code in (byte & 0x0F, byte >> 4):
                step = STEPS[self.index]
                diff = step >> 3
                if code & 4:
                    diff += step
                if code & 2:
                    diff += step >> 1
                if code & 1:
                    diff += step >> 2
                self.value = max(-32768, min(32767, self.value - diff if code & 8 else self.value + diff))
                self.index = max(0, min(88, self.index + INDEX_MOVE[code & 7]))
                out.append(self.value)
        return out


# ---- listening -----------------------------------------------------------------------------------------------------

def listen(url: str, seconds: float, quiet: float = QUIET) -> tuple:
    """Audio from a KiwiSDR tuned to NAVTEX, for up to this long, or until nothing readable has come for `quiet`
    seconds: (samples, rate). The decoding as it goes is only to know when to stop."""
    sock = None
    for path in (f"/kiwi/{int(time.time())}/SND", f"/{int(time.time())}/SND"):
        try:
            sock = Socket(url, path)
            break
        except OSError:
            continue
    if sock is None:
        raise OSError("no answer")
    try:
        sock.send("SET auth t=kiwi p=")
        rate, samples, decoder, started, last_read, kept_alive = 12000.0, [], Adpcm(), time.time(), time.time(), 0.0
        set_up = False
        while time.time() - started < seconds:
            data = sock.recv()
            if data.startswith(b"MSG"):
                text = data[4:].decode("utf-8", "replace")
                if m := re.search(r"sample_rate=([\d.]+)", text):
                    rate = float(m[1])
                    sock.send(f"SET AR OK in={int(rate)} out=44100")
                said = dict(t.split("=", 1) for t in text.split() if "=" in t)
                if said.get("too_busy", "0") != "0" or said.get("badp") == "1" or said.get("down") == "1" or "redirect" in said:
                    raise OSError(f"receiver refused: {' '.join(k for k in ('too_busy', 'badp', 'down', 'redirect') if k in said)}")
                if not set_up and "sample_rate" in text:
                    for line in ("SET squelch=0 max=0", "SET genattn=0", "SET gen=0 mix=-1",
                                 f"SET mod=usb low_cut={int(TONE - 400)} high_cut={int(TONE + 400)} freq={FREQ - TONE / 1000:.3f}",
                                 "SET agc=1 hang=0 thresh=-100 slope=6 decay=1000 manGain=50", "SET compression=1",
                                 f"SET ident_user={IDENT}"):
                        sock.send(line)
                    set_up = True
            elif data.startswith(b"SND"):
                flags = data[3]
                audio = data[10:]
                if flags & 0x10:  # (compressed)
                    samples += decoder.decode(audio)
                else:
                    samples += list(np.frombuffer(audio, ">i2"))
                if time.time() - started > quiet and time.time() - last_read > 15:  # every 15 s: still sending?
                    last_read = time.time()
                    if valid_share(np.array(samples[-int(rate * quiet):], float), rate) < 0.4:
                        break
            if time.time() - kept_alive > 5:
                sock.send("SET keepalive")
                kept_alive = time.time()
        return np.array(samples, float), rate
    finally:
        sock.close()


# ---- decoding ------------------------------------------------------------------------------------------------------

def soft_bits(audio: np.ndarray, rate: float) -> tuple:
    """The FSK as one value a sample: how far above (+) or below (-) the centre tone it is. And samples a bit."""
    t = np.arange(len(audio)) / rate
    z = audio * np.exp(-2j * np.pi * TONE * t)
    width = max(int(rate / (2 * SHIFT)), 1)  # (through the tones, not the image at twice the centre)
    z = np.convolve(z, np.ones(width) / width, "same")
    d = np.angle(z[1:] * np.conj(z[:-1])) * rate / (2 * np.pi)
    return np.clip(d, -2 * SHIFT, 2 * SHIFT), rate / BAUD


def bits_of(d: np.ndarray, per_bit: float) -> np.ndarray:
    """Hard bits, clocked from the signal's own transitions, the clock nudged at each one."""
    s = np.sign(np.convolve(d, np.ones(int(per_bit / 4)) / int(per_bit / 4), "same"))
    crossings = np.flatnonzero(s[1:] != s[:-1]) + 1
    if len(crossings) < 10:
        return np.array([], int)
    phase = np.angle(np.mean(np.exp(2j * np.pi * crossings[:200] / per_bit))) / (2 * np.pi) * per_bit % per_bit
    bits, edge, c = [], phase, 0
    cum = np.concatenate([[0], np.cumsum(d)])
    while edge + per_bit < len(d):
        while c < len(crossings) and crossings[c] < edge + per_bit / 2:
            off = crossings[c] - edge
            if abs(off) < per_bit / 2:
                edge += 0.05 * off  # (a small pull toward each transition seen)
            c += 1
        a, b = int(round(edge)), int(round(edge + per_bit))
        bits.append(1 if cum[b] - cum[a] > 0 else 0)
        edge += per_bit
    return np.array(bits, int)


def characters(bits: np.ndarray) -> list:
    """Bits to 7-bit codes, at whichever start and polarity gives the most valid ones; and that share."""
    best = ([], 0.0)
    for flip in (0, 1):
        b = bits ^ flip
        for start in range(7):
            n = (len(b) - start) // 7
            if n < 10:
                continue
            codes = (b[start : start + 7 * n].reshape(n, 7) * (1 << np.arange(7))).sum(1)
            share = np.isin(codes, list(VALID)).mean()
            if share > best[1]:
                best = (codes.tolist(), share)
    return best


def valid_share(audio: np.ndarray, rate: float) -> float:
    d, per_bit = soft_bits(audio, rate)
    return characters(bits_of(d, per_bit))[1]


def text_of(codes: list) -> str:
    """Each character from its first sending (DX) or, if that came garbled, its repeat (RX) five places on; '_' when
    both did. Letters or figures as the shifts say."""
    def pairs(p):
        return sum(1 for j in range(p, len(codes) - 5, 2) if codes[j] == codes[j + 5] and codes[j] in VALID)
    p = max((0, 1), key=pairs)
    out, figures = [], False
    for j in range(p, len(codes) - 5, 2):
        dx, rx = codes[j], codes[j + 5]
        code = dx if dx in VALID else rx if rx in VALID else None
        if code is None:
            out.append("_")
        elif code == TO_FIGURES:
            figures = True
        elif code == TO_LETTERS:
            figures = False
        else:
            out.append((FIGURES if figures else LETTERS).get(code, ""))
    return "".join(out).replace("\r", "")


def decode(audio: np.ndarray, rate: float) -> str:
    d, per_bit = soft_bits(audio, rate)
    codes, _ = characters(bits_of(d, per_bit))
    return text_of(codes)


def messages(text: str) -> list:
    """The messages in what was heard: (id, text), cut at NNNN."""
    return [(ident, body.strip()) for ident, body in MESSAGE.findall(text)]


# ---- the schedule --------------------------------------------------------------------------------------------------

def heard() -> list:
    with lock:
        return json.loads(HEARD.read_text(encoding="utf-8")) if HEARD.exists() else []


def keep(station: dict, receiver: dict, when: float, found: list) -> None:
    with lock:
        old = json.loads(HEARD.read_text(encoding="utf-8")) if HEARD.exists() else []
        new = [{"when": when, "ident": ident, "text": text, "station": station["name"], "receiver": receiver["url"]}
               for ident, text in found]
        kept = [m for m in old + new if m["when"] > time.time() - KEEP]
        HEARD.parent.mkdir(parents=True, exist_ok=True)
        tmp = HEARD.with_suffix(".tmp")
        tmp.write_text(json.dumps(kept), encoding="utf-8")
        tmp.replace(HEARD)


def hear(station: dict, receiver: dict, until: float) -> None:
    started = time.time()
    try:
        audio, rate = listen(receiver["url"], until - time.time())
    except (OSError, ValueError):
        return
    found = messages(decode(audio, rate))
    if found:
        keep(station, receiver, started, found)


def plan(stations: list, receivers: list, last: dict, now: float) -> list:
    """The stations sending now that are due a listen, each with the nearest receiver free for it."""
    out, used = [], set()
    for station in sorted(stations, key=lambda s: last.get(s["name"], 0)):
        start = slot_start(station["letter"], now + EARLY * 2)
        if abs(start - now) > EARLY * 2 or now - last.get(station["name"], 0) < LISTEN_EVERY - SLOT:
            continue
        near = sorted((miles(station, r), r["url"], r) for r in receivers if r["url"] not in used)
        near = [r for dist, _, r in near if dist <= min(station["range"], NEAREST)]
        if near and len(out) < AT_ONCE:
            used.add(near[0]["url"])
            out.append((station, near[0], start + SLOT))
    return out


def run() -> None:
    """Forever: at each 10-minute turn, listen to the stations sending then that are due, each through a receiver
    near it."""
    last = {}
    for m in heard():
        last[m["station"]] = max(last.get(m["station"], 0), m["when"])
    while True:
        try:
            stations = cached(STATIONS, STATION_LIST, LISTS_FRESH, stations_from)
            receivers = cached(RECEIVERS, RECEIVER_LIST, RECEIVERS_FRESH, receivers_from)
            now = time.time()
            for station, receiver, until in plan(stations, receivers, last, now):
                last[station["name"]] = now
                threading.Thread(target=hear, args=(station, receiver, until), daemon=True).start()
        except Exception:  # whatever it was, the next turn tries again
            pass
        time.sleep((SLOT - EARLY - time.time()) % SLOT or SLOT)  # (just before the next turn: its first message's start)


# ---- a check: a message sent the NAVTEX way and read back ------------------------------------------------------------

def _sent(text: str, rate: float = 12000.0, noise: float = 0.0) -> np.ndarray:
    """Test audio: text as a NAVTEX station sends it."""
    code_of = {v: k for k, v in LETTERS.items()}
    fig_of = {v: k for k, v in FIGURES.items() if v and v not in code_of}
    codes, figures = [], False
    for ch in text:
        if ch in code_of and (not figures or ch in " \n\r"):
            codes.append(code_of[ch])
        elif ch in code_of:
            codes += [TO_LETTERS, code_of[ch]]
            figures = False
        else:
            if not figures:
                codes.append(TO_FIGURES)
                figures = True
            codes.append(fig_of[ch])
    phasing = [15, 51] * 20
    dx = phasing[::2] + codes + [15] * 6
    stream = []
    for j in range(len(dx)):  # each character sent, and again five places on
        stream += [dx[j], dx[j - 2] if j >= 2 else 51]
    bits = [(c >> k) & 1 for c in stream for k in range(7)]
    per_bit = rate / BAUD
    f = np.repeat(np.array(bits) * 2 - 1, int(round(per_bit))) * SHIFT + TONE
    audio = np.sin(2 * np.pi * np.cumsum(f) / rate)
    return audio + noise * np.random.default_rng(1).standard_normal(len(audio))


if __name__ == "__main__":
    msg = "ZCZC FA12\nAVURNAV BREST 434/26\nFIRING 47-08.9N 003-26.0W\nNNNN"
    got = decode(_sent(msg, noise=0.8), 12000.0)
    assert messages(got) == [("FA12", "AVURNAV BREST 434/26\nFIRING 47-08.9N 003-26.0W")], repr(got)
    assert slot_start("B", 4 * 3600 + 15 * 60) == 4 * 3600 + 600
    wiki = ("== Navarea 1 ==\n518&nbsp;kHz\n{|\n|-\n| A\n| [[Svalbard Radio|Svalbard]]\n| NOR\n"
            "| {{coord|78|03|25|N|13|36|35|E|type:landmark}}\n| NO\n| 00:00\n| 450\n| yes\n|-\n")
    assert stations_from(wiki) == [{"letter": "A", "name": "Svalbard", "navarea": 1, "lat": 78.0569, "lon": 13.6097, "range": 450}]
    print("ok")
