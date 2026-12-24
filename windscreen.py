#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
windscreen - Tela de vento / wind screen for Signal K
Feito a bordo do veleiro Sailing Utopia / built aboard S/V Sailing Utopia

- Le o vento (environment.wind.*) do SignalK via WebSocket (sem dependencias externas)
- Calcula rajada (maior media de 3 s), media 10 min, maximos da sessao, do dia e recorde
- Guarda historico em SQLite (blocos de 5 s)
- Serve a pagina + API (HTTP e Server-Sent Events) na porta 8099
- Quando o vento comeca a chegar (instrumentos ligados): cria /dev/shm/wind_active
  (o screen-idle.sh nao apaga a tela) e abre o Chromium em kiosk no monitor configurado (DSI por padrao)
- Quando o vento para (instrumentos desligados): fecha o Chromium e remove o flag

Python 3.7+ (so biblioteca padrao).
"""

import base64
import collections
import datetime
import ipaddress
import json
import logging
import math
import os
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))


def env(name, default):
    v = os.environ.get(name)
    if v is None:
        return default
    if isinstance(default, bool):
        return v.lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        return int(v)
    if isinstance(default, float):
        return float(v)
    return v


CFG = {
    "sk_host": env("SK_HOST", "127.0.0.1"),
    "sk_port": env("SK_PORT", 3000),
    # Signal K com seguranca e sem "Allow Readonly Access": precisa de token (veja o README).
    # WS_SK_TOKEN tem prioridade; senao le o arquivo (padrao ~/windscreen/sk-token).
    "sk_token": env("WS_SK_TOKEN", ""),
    "sk_token_file": env("WS_SK_TOKEN_FILE", os.path.join(BASE, "sk-token")),
    "http_bind": env("WS_HTTP_BIND", "0.0.0.0"),  # 127.0.0.1 = so o Pi (ex.: atras do Caddy)
    "http_port": env("WS_HTTP_PORT", 8099),
    # Quem pode abrir a pagina: nomes aceitos no Host (IP e localhost sempre) e redes de origem.
    # Atras do Caddy no proprio Pi, a rede vale para o endereco do X-Forwarded-For.
    "allowed_hosts": env("WS_ALLOWED_HOSTS", "openplotter,openplotter.local"),
    "allowed_nets": env("WS_ALLOWED_NETS", "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,"
                                           "100.64.0.0/10,fc00::/7,fe80::/10"),
    "max_conns": env("WS_MAX_CONNS", 64),       # conexoes simultaneas de fora do Pi
    "max_streams": env("WS_MAX_STREAMS", 16),   # paginas abertas ao vivo (SSE), contando o Caddy
    "db": env("WS_DB", os.path.join(BASE, "wind.db")),
    "static": os.path.join(BASE, "static"),
    "flag": env("WS_FLAG", "/dev/shm/wind_active"),
    "kiosk": env("WS_KIOSK", True),
    "display": env("WS_DISPLAY", ":0"),
    "xauthority": env("WS_XAUTHORITY", os.path.expanduser("~/.Xauthority")),
    "browser_profile": env("WS_PROFILE", os.path.expanduser("~/.windscreen-chromium")),
    "geometry": env("WS_GEOMETRY", ""),  # x,y,w,h; vazio = acha a DSI sozinho pelo xrandr
    "monitor": env("WS_MONITOR", "DSI"),  # nome (ou parte) do monitor da tela de vento
    # touch: dispositivos (xinput) cujo nome contem isso sao presos ao monitor acima.
    # Sem isso o X espalha o touch da DSI pelo desktop inteiro (DSI + TV). Vazio = nao mexe.
    "touch": env("WS_TOUCH", "ft5x06"),
    # Desliga o protetor de tela / DPMS do X, pra ele nunca apagar o painel. Na nossa DSI oficial
    # de 7" o touch parava de responder depois que o X desligava o painel (edt_ft5x06 error -121).
    # O apagar da tela fica so por conta do backlight (screen-idle.sh).
    "no_dpms": env("WS_NO_DPMS", True),
    # Tela compartilhada com o anchorscreen: enquanto este arquivo existir (e for renovado), a
    # janela do anchorscreen esta aberta na DSI mostrando o vento na metade dela; o windscreen
    # nao abre a propria janela. Vazio = ignora. Sem o anchorscreen, nada muda.
    "anchor_flag": env("WS_ANCHOR_FLAG", "/dev/shm/anchor_screen"),
    "stale_s": 5.0,          # sem amostra ha mais que isso = sem sinal
    "on_after_s": 2.0,       # sinal estavel por 2 s = instrumentos ligados
    "off_after_s": 30.0,     # sem sinal por 30 s = instrumentos desligados
    "session_gap_s": 120.0,  # buraco maior que isso comeca sessao nova
    "idle_s": 30.0,          # sem nada do SignalK por isso: manda ping (e reconecta se nao responder)
    "flush_s": 60.0,         # grava as amostras no SQLite a cada 60 s (e ao encerrar)
    "retention_days": env("WS_RETENTION_DAYS", 365),  # historico detalhado (blocos de 5 s)
    # o resumo diario (maior rajada de cada dia, com hora e posicao) nunca e apagado
    # Relogio confiavel antes de gravar (o Pi nao tem RTC: depois de um corte de energia o relogio
    # volta para a ultima hora salva ate o NTP/GPS acertar). Com WS_CLOCK_READY_FILE, espera esse
    # arquivo existir; sem ele, espera o kernel marcar o relogio como sincronizado (adjtimex, o
    # mesmo "System clock synchronized" do timedatectl). WS_CLOCK_WAIT=0 grava sempre (ex.: RTC sem NTP).
    "clock_ready_file": env("WS_CLOCK_READY_FILE", ""),
    "clock_wait": env("WS_CLOCK_WAIT", True),
}

KN = 1.0 / 0.514444  # m/s -> nos

__version__ = "1.4.2"

log = logging.getLogger("windscreen")


# --------------------------------------------------------------------------------------
# Cliente WebSocket minimo (RFC 6455), so o necessario pra assinar o SignalK
# --------------------------------------------------------------------------------------
def sk_token():
    """Token do Signal K: variavel WS_SK_TOKEN ou o arquivo sk-token (lido a cada conexao)."""
    if CFG["sk_token"]:
        return CFG["sk_token"].strip()
    try:
        with open(CFG["sk_token_file"]) as f:
            return f.read().strip()
    except OSError:
        return ""


def sk_needs_login():
    """True se o Signal K recusa leitura sem login (seguranca ligada e Allow Readonly Access
    desligado). Nesse caso o WebSocket conecta normalmente mas nao manda dado nenhum, entao a
    unica forma de perceber e perguntar pela API REST."""
    import urllib.error
    import urllib.request
    url = "http://{}:{}/signalk/v1/api/vessels/self".format(CFG["sk_host"], CFG["sk_port"])
    req = urllib.request.Request(url)
    tok = sk_token()
    if tok:
        req.add_header("Authorization", "Bearer " + tok)
    try:
        urllib.request.urlopen(req, timeout=5).close()
        return False
    except urllib.error.HTTPError as e:
        return e.code in (401, 403)
    except Exception:
        return False  # sem resposta: o problema e outro, o reconnect cuida


class WSClient:
    def __init__(self, host, port, path, token=""):
        self.host, self.port, self.path = host, port, path
        self.token = token
        self.sock = None
        self.buf = b""
        self.ping_out = False

    def connect(self):
        s = socket.create_connection((self.host, self.port), timeout=10)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            "GET {} HTTP/1.1\r\nHost: {}:{}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: {}\r\nSec-WebSocket-Version: 13\r\n{}\r\n"
        ).format(self.path, self.host, self.port, key,
                 "Authorization: Bearer {}\r\n".format(self.token) if self.token else "")
        s.sendall(req.encode())
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = s.recv(4096)
            if not chunk:
                raise ConnectionError("conexao fechada no handshake")
            data += chunk
        head, self.buf = data.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            msg = status.decode(errors="replace")
            if b" 401 " in status + b" ":
                msg += " (token do Signal K invalido ou expirado: gere outro, veja o README)"
            raise ConnectionError("handshake recusado: " + msg)
        # Sem dado por idle_s manda um ping; sem resposta ate o proximo timeout, a conexao
        # esta morta (meia-aberta, ex.: SignalK em outra maquina e a rede caiu) e reconecta.
        s.settimeout(CFG["idle_s"])
        self.sock = s

    def _read(self, n):
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if self.ping_out:
                    raise ConnectionError("servidor nao respondeu ao ping")
                self.ping_out = True
                self._send_frame(0x9, b"ws")
                continue
            self.ping_out = False
            if not chunk:
                raise ConnectionError("conexao fechada")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        hdr = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack("!H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack("!Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(hdr) + mask + masked)

    def send_text(self, text):
        self._send_frame(0x1, text.encode())

    def recv_text(self):
        parts = []
        while True:
            b1, b2 = self._read(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if op == 0x9:  # ping
                self._send_frame(0xA, payload)
                continue
            if op == 0xA:  # pong
                continue
            if op == 0x8:
                raise ConnectionError("servidor fechou o websocket")
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8", errors="replace")

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None


# --------------------------------------------------------------------------------------
# Relogio confiavel
# --------------------------------------------------------------------------------------
MAXERROR_UNSYNC = 16000000  # us; maxerror >= 16 s = o kernel nao tem o relogio como sincronizado
JUMP_S = 2.0         # diferenca entre relogio de parede e monotonico maior que isso = o relogio deu salto
FUTURE_S = 300       # com o relogio confiavel, amostra mais de 5 min no futuro e impossivel

_BOOTTIME = getattr(time, "CLOCK_BOOTTIME", None) if sys.platform.startswith("linux") else None


def mono():
    """Relogio monotonico que tambem conta o tempo suspenso (CLOCK_BOOTTIME no Linux): com o
    CLOCK_MONOTONIC, uma suspensao pareceria um salto do relogio de parede."""
    if _BOOTTIME is not None:
        return time.clock_gettime(_BOOTTIME)
    return time.monotonic()


def wall_offset():
    """Relogio de parede menos o monotonico. Constante enquanto o relogio nao da salto (o
    monotonico nunca salta), entao serve para reconhecer e corrigir um salto do relogio."""
    m = mono()
    return time.time() - m


def wall_now():
    """(hora de parede, offset) lidos juntos, no instante da amostra."""
    m = mono()
    t = time.time()
    return t, t - m


def kernel_sync_ok(ret, maxerror):
    """Resultado do adjtimex, com o criterio do systemd (timedatectl "System clock
    synchronized"): sem erro e erro maximo abaixo de 16 s. O STA_UNSYNC nao conta: ha quem o
    deixe ligado so para o kernel nao mexer no RTC."""
    return ret >= 0 and maxerror < MAXERROR_UNSYNC


def kernel_clock_synced():
    """O kernel considera o relogio sincronizado (chrony/NTP ou quem mais o acerte)? True/False;
    None = nao ha como saber (fora do Linux, ou o adjtimex falhou): o portao considera pronto."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes
        import ctypes.util

        class Timex(ctypes.Structure):
            # so o comeco da struct timex; o resto fica na sobra (o kernel escreve a struct inteira)
            _fields_ = [("modes", ctypes.c_uint), ("offset", ctypes.c_long), ("freq", ctypes.c_long),
                        ("maxerror", ctypes.c_long), ("esterror", ctypes.c_long), ("status", ctypes.c_int),
                        ("_rest", ctypes.c_byte * 256)]

        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        tx = Timex()  # modes=0: so le
        ret = libc.adjtimex(ctypes.byref(tx))
        if ret < 0:
            log.warning("relogio: adjtimex falhou (errno %d); gravando sem esperar a sincronizacao",
                        ctypes.get_errno())
            return None
        return kernel_sync_ok(ret, tx.maxerror)
    except Exception as e:
        log.warning("relogio: adjtimex indisponivel (%s); gravando sem esperar a sincronizacao", e)
        return None


class ClockGate:
    """Diz se o relogio de parede ja e confiavel para gravar historico. Uma vez pronto, fica
    pronto ate o fim do processo (o relogio acertado nao desacerta porque o GPS ou a internet
    caiu). Confere no maximo a cada CHECK_S segundos. verified = a confianca veio de uma fonte
    de verdade (o arquivo ou o kernel), e nao de WS_CLOCK_WAIT=0 ou de nao haver como saber."""
    CHECK_S = 5.0

    def __init__(self, ready_file="", wait=True, check=kernel_clock_synced):
        self.ready_file = ready_file
        self.check = check
        self._ready = not wait
        self.verified = False
        self._next = 0.0
        if not wait:
            self.source = "WS_CLOCK_WAIT=0"
        elif ready_file:
            self.source = "arquivo %s" % ready_file
        else:
            self.source = "sincronizacao do kernel"

    def ready(self):
        if self._ready:
            return True
        now = time.monotonic()
        if now < self._next:
            return False
        self._next = now + self.CHECK_S
        if self.ready_file:
            ok = verified = os.path.exists(self.ready_file)
        else:
            r = self.check()
            ok, verified = r is not False, r is True
        if ok:
            self.verified = verified
            self._ready = True
            log.info("relogio confiavel (%s%s): gravando o historico", self.source,
                     "" if verified else ", sem como conferir")
        return ok


# --------------------------------------------------------------------------------------
# Banco de dados
# --------------------------------------------------------------------------------------
class Store:
    HOLD_MAX = 4320      # amostras guardadas na memoria esperando o relogio (6 h de blocos de 5 s)
    MARGIN_S = 60        # amostra mais antiga que a ultima gravada menos isso e recusada
    REFUSE_LOG_S = 600   # log das recusadas: a primeira, depois no maximo um resumo a cada 10 min

    def __init__(self, path, clock=None):
        self.lock = threading.Lock()   # banco
        self.plock = threading.Lock()  # fila de amostras ainda nao gravadas (nunca espera o disco)
        self.pending = []
        # sem clock = relogio sempre confiavel (testes, uso como biblioteca); o main() passa um ClockGate
        self.clock = clock
        self.held = collections.deque(maxlen=self.HOLD_MAX)  # (linha, offset) esperando o relogio
        self.held_full_logged = False
        self.wait_logged = 0.0
        self.offset = wall_offset      # trocavel nos testes
        self.refused = {}              # motivo -> recusadas desde o ultimo log
        self.refused_log_t = {}
        self.jump_logged = None
        self.flush_fails = 0           # gravacoes em lote que falharam seguidas
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS samples(ts INTEGER PRIMARY KEY, mean REAL, gust REAL, angle REAL, n INTEGER)"
        )
        self.db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        # resumo por dia: permanente
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS days(day TEXT PRIMARY KEY, gust REAL, gust_ts INTEGER, "
            "mean_sum REAL, n INTEGER, secs INTEGER, lat REAL, lon REAL)"
        )
        self.db.commit()
        self._backfill_days()
        self.prune_skip_logged = False

    def _backfill_days(self):
        with self.lock:
            if self.db.execute("SELECT COUNT(*) FROM days").fetchone()[0]:
                return
            rows = self.db.execute(
                "SELECT date(ts,'unixepoch','localtime') d, MAX(gust), SUM(mean), COUNT(*) FROM samples GROUP BY d"
            ).fetchall()
            for d, g, msum, c in rows:
                ts = self.db.execute(
                    "SELECT ts FROM samples WHERE date(ts,'unixepoch','localtime')=? ORDER BY gust DESC LIMIT 1", (d,)
                ).fetchone()[0]
                self.db.execute(
                    "INSERT OR REPLACE INTO days(day,gust,gust_ts,mean_sum,n,secs,lat,lon) VALUES(?,?,?,?,?,?,NULL,NULL)",
                    (d, g, ts, msum, c, c * 5),
                )
            self.db.commit()

    def get(self, k, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, k, v):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, json.dumps(v)))
            self.db.commit()

    def clock_ready(self):
        return self.clock is None or self.clock.ready()

    def _note_jump(self, off, off_now):
        """Um log por salto do relogio (nao um por amostra)."""
        d = int(round(off_now - off))
        if d != self.jump_logged:
            self.jump_logged = d
            log.warning("o relogio deu salto de %+d s: as amostras carimbadas antes dele foram corrigidas "
                        "pelo relogio monotonico", d)

    def _restamp(self, row, off, off_now, quiet=False):
        """Linha carimbada com o relogio de antes de um salto: corrige o ts pela diferenca, em
        multiplos de 5 s (continua alinhada aos blocos). off = relogio de parede menos o
        monotonico quando o bloco comecou; None = sem como saber, fica como esta."""
        if off is None or abs(off_now - off) <= JUMP_S:
            return row
        if not quiet:
            self._note_jump(off, off_now)
        return (row[0] + int(round((off_now - off) / 5.0)) * 5,) + tuple(row[1:])

    def _release_held(self):
        """Relogio ficou confiavel: as amostras da espera vao para a fila de gravacao, corrigidas
        se o relogio deu salto enquanto elas esperavam. Chamar com plock."""
        if not self.held:
            return
        off_now = self.offset()
        rows = [self._restamp(r, o, off_now) for r, o in self.held]
        log.info("relogio confiavel: %d amostra(s) da espera vao para o banco", len(rows))
        self.held.clear()
        self.pending = rows + self.pending

    def add_sample(self, ts, mean, gust, angle, n, pos=None, off=None):
        """Guarda o bloco de 5 s na memoria; flush() grava tudo de uma vez (a cada 60 s e ao
        encerrar). Assim a leitura do vento nunca espera o cartao SD e o SD recebe uma
        transacao por minuto em vez de doze. Enquanto o relogio nao e confiavel, o bloco espera
        a parte (held) e nao vai para o banco."""
        lat, lon = pos if pos else (None, None)
        row = (ts, mean, gust, angle, n, lat, lon)
        ready = self.clock_ready()  # fora do plock: pode ler um arquivo ou chamar o kernel
        with self.plock:
            if ready:
                self._release_held()
                self.pending.append(self._restamp(row, off, self.offset()))
                return
            if len(self.held) == self.held.maxlen and not self.held_full_logged:
                self.held_full_logged = True
                log.warning("relogio ainda nao confiavel ha mais de %d h: descartando as amostras mais antigas "
                            "da espera", self.HOLD_MAX * 5 // 3600)
            self.held.append((row, off))
            now = time.monotonic()
            if not self.wait_logged or now - self.wait_logged >= 3600:
                self.wait_logged = now
                log.warning("relogio ainda nao confiavel (%s): %d amostra(s) esperando na memoria, o historico "
                            "so e gravado depois que ele acertar (WS_CLOCK_WAIT=0 grava sem esperar)",
                            self.clock.source, len(self.held))

    FLUSH_ROW_BY_ROW_AFTER = 3
    PRUNE_GAP_S = 86400  # prune so se a amostra mais nova tiver menos que isso (relogio adiantado nao apaga)
    PRUNE_STEP_S = 2 * 86400  # e no maximo 2 dias de historico por rodada

    def trusted_now(self):
        """Hora de parede quando ela vem de uma fonte de verdade (arquivo ou kernel); senao None."""
        c = self.clock
        if c is None or not getattr(c, "verified", False) or not c.ready():
            return None
        return time.time()

    def _reference(self, now):
        """Amostra mais nova gravada: referencia para recusar hora para tras. Com o relogio
        confiavel, linha mais de FUTURE_S no futuro nao conta (foi gravada com o relogio adiantado)."""
        if now is None:
            return self.db.execute("SELECT MAX(ts) FROM samples").fetchone()[0]
        return self.db.execute("SELECT MAX(ts) FROM samples WHERE ts<=?", (int(now) + FUTURE_S,)).fetchone()[0]

    def _move_future(self, now):
        """Com o relogio confiavel, a cada flush (a checagem e uma busca pela chave primaria):
        amostras mais de FUTURE_S no futuro foram gravadas com o relogio adiantado, inclusive
        neste mesmo processo, se o relogio adiantou e voltou. Elas iriam colidir com as de verdade quando a hora chegasse, entao
        saem de samples para samples_future (nada e apagado); o dia futuro vai para days_future
        e o dia de hoje e recontado sem elas. Chamar com o lock."""
        lim = int(now) + FUTURE_S
        if self.db.execute("SELECT 1 FROM samples WHERE ts>? LIMIT 1", (lim,)).fetchone() is None:
            return
        n, lo, hi = self.db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM samples WHERE ts>?", (lim,)).fetchone()
        if not n:
            return
        db = self.db
        db.execute("CREATE TABLE IF NOT EXISTS samples_future(ts INTEGER PRIMARY KEY, mean REAL, gust REAL, "
                   "angle REAL, n INTEGER, moved INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS days_future(day TEXT PRIMARY KEY, gust REAL, gust_ts INTEGER, "
                   "mean_sum REAL, n INTEGER, secs INTEGER, lat REAL, lon REAL, moved INTEGER)")
        dias = [r[0] for r in db.execute(
            "SELECT DISTINCT date(ts,'unixepoch','localtime') FROM samples WHERE ts>?", (lim,))]
        # IGNORE: uma segunda movida com o mesmo ts nao sobrescreve o que ja foi guardado
        db.execute("INSERT OR IGNORE INTO samples_future SELECT ts,mean,gust,angle,n,? FROM samples WHERE ts>?",
                   (int(now), lim))
        db.execute("DELETE FROM samples WHERE ts>?", (lim,))
        hoje = datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        for d in dias:
            if d > hoje:
                db.execute("INSERT OR IGNORE INTO days_future SELECT day,gust,gust_ts,mean_sum,n,secs,lat,lon,? "
                           "FROM days WHERE day=?", (int(now), d))
                db.execute("DELETE FROM days WHERE day=?", (d,))
                continue
            c, msum = db.execute("SELECT COUNT(*), SUM(mean) FROM samples WHERE date(ts,'unixepoch','localtime')=?",
                                 (d,)).fetchone()
            if not c:
                db.execute("DELETE FROM days WHERE day=?", (d,))
                continue
            db.execute("UPDATE days SET n=?, mean_sum=?, secs=? WHERE day=?", (c, msum, c * 5, d))
            r = db.execute("SELECT gust_ts FROM days WHERE day=?", (d,)).fetchone()
            if r and r[0] is not None and r[0] > lim:  # a maior rajada do dia era uma das movidas
                g, gts = db.execute("SELECT gust, ts FROM samples WHERE date(ts,'unixepoch','localtime')=? "
                                    "ORDER BY gust DESC LIMIT 1", (d,)).fetchone()
                db.execute("UPDATE days SET gust=?, gust_ts=?, lat=NULL, lon=NULL WHERE day=?", (g, gts, d))
        fmt = datetime.datetime.fromtimestamp
        log.warning("%d amostra(s) no futuro (%s a %s), gravadas com o relogio adiantado: movidas para "
                    "samples_future, fora do historico", n, fmt(lo).strftime("%Y-%m-%d %H:%M"),
                    fmt(hi).strftime("%Y-%m-%d %H:%M"))

    def flush(self):
        """Grava as amostras pendentes numa transacao so. Se falhar, elas voltam para a fila.
        Depois de 3 falhas seguidas grava linha a linha: uma linha que sempre falha nao pode
        travar as outras. Ela e descartada (com log); se todas falham, o problema e o disco e
        nada se perde."""
        if self.held and self.clock_ready():
            with self.plock:
                self._release_held()
        now = self.trusted_now()
        with self.lock:
            if now is not None:
                try:
                    self._move_future(now)
                    self.db.commit()
                except Exception as e:
                    try:
                        self.db.rollback()
                    except sqlite3.Error:
                        pass
                    log.warning("falha ao separar as amostras no futuro (tento de novo): %s", e)
            with self.plock:
                batch, self.pending = self.pending, []
            if not batch:
                return 0
            try:
                ref = self._reference(now)
                if self.flush_fails >= self.FLUSH_ROW_BY_ROW_AFTER:
                    written = self._write_row_by_row(batch, ref, now)
                else:
                    written = 0
                    for row in batch:
                        w, ref = self._write_checked(row, ref, now)
                        written += w
                self.db.commit()
            except Exception:
                self.flush_fails += 1
                try:
                    self.db.rollback()
                except sqlite3.Error:
                    pass
                with self.plock:
                    # no maximo um dia na memoria (17280 blocos), se o disco ficar sem gravar
                    self.pending = (batch + self.pending)[-17280:]
                raise
            self.flush_fails = 0
            return written

    def _write_checked(self, row, ref, now=None):
        """Grava uma linha, menos a que tem hora mais antiga que a ultima gravada (ref) menos
        MARGIN_S (relogio que voltou para tras nao escreve no passado) e, com o relogio
        confiavel (now), a que esta mais de FUTURE_S no futuro. Devolve (gravadas, ref)."""
        ts = row[0]
        if now is not None and ts > now + FUTURE_S:
            self._refuse("futuro", ts, now)
            return 0, ref
        if ref is not None and ts < ref - self.MARGIN_S:
            self._refuse("passado", ts, ref)
            return 0, ref
        self._write_sample(*row)
        return 1, (ts if ref is None else max(ref, ts))

    def _refuse(self, why, ts, ref):
        self.refused[why] = self.refused.get(why, 0) + 1
        now = time.monotonic()
        last = self.refused_log_t.get(why)
        if last is None or now - last >= self.REFUSE_LOG_S:
            fmt = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
            if why == "futuro":
                log.warning("%d amostra(s) recusada(s): hora (%s) mais de %d min a frente do relogio confiavel "
                            "(%s); proximo aviso em ate %d min", self.refused[why], fmt(ts), FUTURE_S // 60,
                            fmt(ref), self.REFUSE_LOG_S // 60)
            else:
                log.warning("%d amostra(s) recusada(s): hora (%s) anterior a da ultima gravada (%s). O relogio "
                            "voltou para tras? Nada gravado e substituido; proximo aviso em ate %d min",
                            self.refused[why], fmt(ts), fmt(ref), self.REFUSE_LOG_S // 60)
            self.refused[why] = 0
            self.refused_log_t[why] = now

    def _write_row_by_row(self, batch, ref, now=None):
        ok, written, bad, err = 0, 0, [], None
        for row in batch:
            self.db.execute("SAVEPOINT amostra")
            try:
                w, ref = self._write_checked(row, ref, now)
                self.db.execute("RELEASE amostra")
                ok += 1
                written += w
            except Exception as e:
                self.db.execute("ROLLBACK TO amostra")
                self.db.execute("RELEASE amostra")
                bad.append(row)
                err = e
        if bad and not ok:
            raise err  # nenhuma passou: e o disco, nao a linha (o lote volta para a fila)
        for row in bad:
            log.warning("amostra descartada (falha ao gravar mesmo sozinha): ts=%s: %s", row[0], err)
        return written

    def _write_sample(self, ts, mean, gust, angle, n, lat, lon):
        """Insere o bloco e soma no resumo do dia. Se ja existe um bloco com o mesmo ts (reiniciar
        o servico dentro dos mesmos 5 s, ou dois pedacos do mesmo bloco depois de corrigir um
        salto do relogio), os dois sao juntados: n somado, media ponderada, maior rajada. Nada
        gravado e substituido, e o resumo do dia continua contando um bloco."""
        day = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        cur = self.db.execute(
            "INSERT OR IGNORE INTO samples(ts,mean,gust,angle,n) VALUES(?,?,?,?,?)",
            (ts, mean, gust, angle, n),
        )
        if cur.rowcount == 0:
            om, og, oa, on = self.db.execute("SELECT mean, gust, angle, n FROM samples WHERE ts=?", (ts,)).fetchone()
            on, n1 = on or 1, n or 1
            mm = round((om * on + mean * n1) / float(on + n1), 3)
            mg = max(og, gust)
            if oa is None or angle is None:
                ma = angle if oa is None else oa
            else:
                si = math.sin(math.radians(oa)) * on + math.sin(math.radians(angle)) * n1
                co = math.cos(math.radians(oa)) * on + math.cos(math.radians(angle)) * n1
                ma = math.degrees(math.atan2(si, co)) if (si or co) else None
            self.db.execute("UPDATE samples SET mean=?, gust=?, angle=?, n=? WHERE ts=?", (mm, mg, ma, on + n1, ts))
            self._days_add(day, ts, mm - om, 0, gust, lat, lon, new=(mm, mg))
            return True
        self._days_add(day, ts, mean, 1, gust, lat, lon)
        return True

    def _days_add(self, day, ts, mean_add, blocks, gust, lat, lon, new=None):
        """Soma no resumo do dia. new = (media, rajada) do bloco inteiro, para quando a linha do
        dia ainda nao existe (um bloco juntado sem resumo do dia entra como um bloco so)."""
        r = self.db.execute("SELECT gust FROM days WHERE day=?", (day,)).fetchone()
        if r is None:
            mean, g = new if new else (mean_add, gust)
            self.db.execute(
                "INSERT INTO days(day,gust,gust_ts,mean_sum,n,secs,lat,lon) VALUES(?,?,?,?,1,5,?,?)",
                (day, g, ts, mean, lat, lon),
            )
            return
        self.db.execute("UPDATE days SET mean_sum=mean_sum+?, n=n+?, secs=secs+? WHERE day=?",
                        (mean_add, blocks, blocks * 5, day))
        if gust > r[0]:
            self.db.execute("UPDATE days SET gust=?, gust_ts=?, lat=?, lon=? WHERE day=?", (gust, ts, lat, lon, day))

    def drop_held(self):
        """Ao encerrar com o relogio ainda nao confiavel: a espera nao vai para o banco."""
        with self.plock:
            if self.held:
                log.warning("encerrando com o relogio ainda nao confiavel: %d amostra(s) da espera descartadas",
                            len(self.held))
                self.held.clear()

    def _pending_since(self, t0):
        """Fila ainda nao gravada (grafico, maximo do dia), inclusive a que espera o relogio."""
        with self.plock:
            rows = list(self.pending)
            if self.held:
                off_now = self.offset()
                rows += [self._restamp(r, o, off_now, quiet=True) for r, o in self.held]
        return [p[:5] for p in rows if p[0] >= t0]

    def prune(self, days):
        """Apaga o historico detalhado mais velho que `days`. So com o relogio confiavel e com uma
        amostra de menos de PRUNE_GAP_S: um relogio adiantado (ex.: um ano a frente) apagaria tudo.
        Como as amostras gravadas com esse relogio tambem satisfazem a condicao, cada rodada apaga
        no maximo PRUNE_STEP_S a partir da mais velha (rodando uma vez por dia, ainda alcanca o
        corte). Devolve None quando nao rodou."""
        if not self.clock_ready():
            return None
        now = time.time()
        with self.lock:
            newest = self.db.execute("SELECT MAX(ts) FROM samples WHERE ts<=?", (int(now) + FUTURE_S,)).fetchone()[0]
            if newest is None or now - newest > self.PRUNE_GAP_S:
                if newest is not None and not self.prune_skip_logged:
                    self.prune_skip_logged = True
                    log.info("prune adiado: a amostra mais nova e de %s, mais de 1 dia antes do relogio",
                             datetime.datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M"))
                return None
            self.prune_skip_logged = False
            oldest = self.db.execute("SELECT MIN(ts) FROM samples").fetchone()[0]
            cut = min(int(now - days * 86400), oldest + self.PRUNE_STEP_S)
            cur = self.db.execute("DELETE FROM samples WHERE ts<?", (cut,))
            self.db.commit()
            return cur.rowcount

    def history(self, seconds, maxpts=360):
        now = time.time()
        step = max(5, int(math.ceil(seconds / float(maxpts) / 5.0)) * 5)
        t0 = int((now - seconds) // step * step)
        nb = int(math.ceil((now - t0) / float(step)))
        with self.lock:  # banco e fila lidos juntos: flush() troca os dois segurando este lock
            rows = self.db.execute(
                "SELECT ts,mean,gust,angle,n FROM samples WHERE ts>=? ORDER BY ts", (t0,)
            ).fetchall()
            rows += self._pending_since(t0)
        acc = [None] * nb
        for ts, mean, gust, angle, n in rows:
            i = int((ts - t0) // step)
            if i < 0 or i >= nb:
                continue
            a = acc[i]
            if a is None:
                a = acc[i] = [0.0, 0, -1.0, 0.0, 0.0]
            n = n or 1
            a[0] += mean * n
            a[1] += n
            a[2] = max(a[2], gust)
            if angle is not None:
                a[3] += math.sin(math.radians(angle)) * n
                a[4] += math.cos(math.radians(angle)) * n
        mean_l, gust_l, ang_l = [], [], []
        for a in acc:
            if a is None:
                mean_l.append(None)
                gust_l.append(None)
                ang_l.append(None)
            else:
                mean_l.append(round(a[0] / a[1], 2))
                gust_l.append(round(a[2], 2))
                ang_l.append(round(math.degrees(math.atan2(a[3], a[4])), 1) if (a[3] or a[4]) else None)
        return {"t0": t0, "step": step, "mean": mean_l, "gust": gust_l, "angle": ang_l}

    def day_max(self, day_start):
        with self.lock:
            r = self.db.execute(
                "SELECT gust, ts FROM samples WHERE ts>=? ORDER BY gust DESC LIMIT 1", (int(day_start),)
            ).fetchone()
            for p in self._pending_since(int(day_start)):
                if r is None or p[2] > r[0]:
                    r = (p[2], p[0])
        return (r[0], r[1]) if r else (0.0, None)

    def top_days(self, limit=30):
        try:
            self.flush()  # o hall da fama inclui o ultimo minuto
        except Exception as e:
            log.warning("falha gravando amostras: %s", e)
        with self.lock:
            rows = self.db.execute(
                "SELECT day, gust, gust_ts, mean_sum, n, secs, lat, lon FROM days ORDER BY gust DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"day": d, "gust": round(g, 1), "ts": ts, "mean": round(ms / n, 1) if n else None,
             "hours": round((sc or 0) / 3600.0, 1), "lat": la, "lon": lo}
            for d, g, ts, ms, n, sc, la, lo in rows
        ]


# --------------------------------------------------------------------------------------
# Estatisticas do vento
# --------------------------------------------------------------------------------------
def norm180(a):
    """Angulo em graus para -180..180 (negativo = bombordo)."""
    return (a + 180.0) % 360.0 - 180.0


def local_midnight(t):
    d = datetime.datetime.fromtimestamp(t)
    return time.mktime(d.replace(hour=0, minute=0, second=0, microsecond=0).timetuple())


class Wind:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.seq = 0
        self.sk_auth = None  # None = ok; "missing"/"invalid" = Signal K exige token
        self.last_t = 0.0
        self.speed = None   # nos (instantaneo)
        self.angle = None   # graus, -180..180, negativo = bombordo
        self.g3 = None      # media 3 s (nos)
        self.win3 = collections.deque()  # (t, v)
        self.win3_sum = 0.0
        self.secs = collections.deque(maxlen=600)  # (sec, mean, maxg3, sin, cos)
        self.cur_sec = None
        self.cur = None
        self.bucket = None
        self.bkt = None
        self.bucket_off = None
        self.last_off = None
        self.session = None
        self.today = None
        self.record = store.get("record", {"v": 0.0, "ts": None, "lat": None, "lon": None, "peak": 0.0})
        self.record_dirty = False
        self.record_off = None  # relogio de parede menos monotonico quando o recorde mudou
        self.pos = None
        self.sog = None
        self.new_events = collections.deque(maxlen=10)
        self.recent = collections.deque(maxlen=64)  # horarios das ultimas amostras

    # ---- entrada de dados
    def on_wind(self, t, speed_ms=None, angle_rad=None, off=None):
        """off = relogio de parede menos o monotonico lido junto com t (wall_now()), antes de
        esperar o lock: e com ele que o bloco e o recorde sabem com que relogio foram carimbados."""
        if off is None:
            off = wall_offset()
        with self.lock:
            self.last_off = off
            if angle_rad is not None:
                self.angle = norm180(math.degrees(angle_rad))
            if speed_ms is None:
                return
            v = max(0.0, speed_ms * KN)
            gap = t - self.last_t if self.last_t else 1e9
            if gap > CFG["session_gap_s"]:
                self._new_session(t)
            if gap > CFG["stale_s"]:
                self.win3.clear()
                self.win3_sum = 0.0
            self.last_t = t
            self.recent.append(t)
            self.speed = v
            self.win3.append((t, v))
            self.win3_sum += v
            while self.win3 and t - self.win3[0][0] > 3.0:
                self.win3_sum -= self.win3.popleft()[1]
            g3 = self.win3_sum / len(self.win3)
            covered = t - self.win3[0][0] >= 2.5
            self.g3 = g3
            self._accum_sec(t, v, g3 if covered else None)
            self._accum_bucket(t, v, g3 if covered else None)
            self._update_max(t, v, g3 if covered else None)
            self.seq += 1
            self.cond.notify_all()

    def on_pos(self, lat, lon):
        with self.lock:
            self.pos = (lat, lon)

    def on_sog(self, sog_ms):
        with self.lock:
            self.sog = sog_ms * KN

    # ---- agregacoes
    def _ang_sc(self):
        if self.angle is None:
            return 0.0, 0.0
        r = math.radians(self.angle)
        return math.sin(r), math.cos(r)

    def _accum_sec(self, t, v, g3):
        sec = int(t)
        if self.cur_sec != sec:
            if self.cur is not None and self.cur[1] > 0:
                s, n, mx, si, co = self.cur
                self.secs.append((self.cur_sec, s / n, mx, si, co))
            self.cur_sec = sec
            self.cur = [0.0, 0, -1.0, 0.0, 0.0]
        c = self.cur
        c[0] += v
        c[1] += 1
        if g3 is not None:
            c[2] = max(c[2], g3)
        si, co = self._ang_sc()
        c[3] += si
        c[4] += co

    def _accum_bucket(self, t, v, g3):
        b = int(t) // 5 * 5
        if self.bucket != b:
            self._flush_bucket()
            self.bucket = b
            self.bucket_off = self.last_off  # com que relogio este bloco foi carimbado
            self.bkt = [0.0, 0, -1.0, 0.0, 0.0]
        k = self.bkt
        k[0] += v
        k[1] += 1
        if g3 is not None:
            k[2] = max(k[2], g3)
        si, co = self._ang_sc()
        k[3] += si
        k[4] += co

    def _flush_bucket(self):
        if self.bkt and self.bkt[1] > 0:
            s, n, mx, si, co = self.bkt
            mean = s / n
            gust = mx if mx >= 0 else mean
            ang = math.degrees(math.atan2(si, co)) if (si or co) else None
            try:
                self.store.add_sample(self.bucket, round(mean, 3), round(gust, 3), ang, n, self.pos,
                                      off=self.bucket_off)
            except Exception as e:  # nunca derruba a leitura por causa do disco
                log.warning("falha gravando amostra: %s", e)
        self.bkt = None
        self.bucket = None  # senao a proxima amostra no mesmo bloco acharia bkt=None

    def _new_session(self, t):
        self.session = {"start": t, "max": 0.0, "max_ts": None, "peak": 0.0}
        self.secs.clear()
        self.cur = None
        self.cur_sec = None
        self.new_events.append({"type": "session", "ts": t})

    def _update_max(self, t, v, g3):
        # dia
        mid = local_midnight(t)
        if not self.today or self.today["day"] != mid:
            v0, ts0 = self.store.day_max(mid)
            self.today = {"day": mid, "max": v0 or 0.0, "max_ts": ts0}
        s = self.session
        if v > s["peak"]:
            s["peak"] = v
        if v > self.record.get("peak", 0.0):
            self.record["peak"] = v
            self.record_dirty = True
        if g3 is None:
            return
        if g3 > s["max"]:
            s["max"], s["max_ts"] = g3, t
        if g3 > self.today["max"]:
            self.today["max"], self.today["max_ts"] = g3, t
        if g3 > self.record["v"]:
            # So comemora quando bate um recorde de uma sessao anterior (na primeira sessao
            # de todas o recorde sobe a cada rajada e nao e novidade). Na mesma subida,
            # anuncia de novo so a cada +0,5 no.
            prev_ts = self.record.get("ts")
            climbing = self.record.get("_ann_sess") == s["start"]
            eligible = climbing or (prev_ts is not None and prev_ts < s["start"])
            lat, lon = self.pos if self.pos else (None, None)
            self.record.update({"v": g3, "ts": t, "lat": lat, "lon": lon})
            self.record_off = self.last_off
            self.record_dirty = True
            if eligible and (not climbing or g3 - self.record.get("_announced", 0) > 0.5):
                self.record["_announced"] = g3
                self.record["_ann_sess"] = s["start"]
                self.new_events.append({"type": "record", "ts": t, "v": round(g3, 1)})

    # ---- manutencao periodica (thread principal)
    def tick(self):
        with self.lock:
            # o recorde fica na memoria ate o relogio ser confiavel; se ele deu salto depois do
            # recorde, a hora do recorde e corrigida pelo relogio monotonico
            if self.record_dirty and self.store.clock_ready():
                if self.record_off is not None:
                    d = wall_offset() - self.record_off
                    if abs(d) > JUMP_S and self.record.get("ts") is not None:
                        self.record["ts"] += d
                    self.record_off = None
                self.store.put("record", self.record)
                self.record_dirty = False
            # fecha o bloco de 5 s se parou de chegar dado
            if self.bkt and time.time() - self.last_t > 6:
                self._flush_bucket()

    # ---- leitura
    def active(self, now=None):
        now = now or time.time()
        return self.last_t > 0 and now - self.last_t < CFG["stale_s"]

    def streaming(self, now=None):
        """Fluxo continuo de verdade (>= 3 amostras nos ultimos 5 s; serve pra fonte de 1 Hz).
        Evita abrir a tela por causa de um valor antigo que o SignalK reenvia ao reconectar."""
        now = now or time.time()
        with self.lock:
            return sum(1 for x in self.recent if now - x <= 5.0) >= 3

    def live(self):
        with self.lock:
            return {
                "seq": self.seq,
                "t": self.last_t,
                "s": None if self.speed is None else round(self.speed, 2),
                "a": None if self.angle is None else round(self.angle, 1),
                "g3": None if self.g3 is None else round(self.g3, 2),
            }

    def state(self, extra=None):
        now = time.time()
        with self.lock:
            secs = list(self.secs)
            if self.cur and self.cur[1]:
                s, n, mx, si, co = self.cur
                secs.append((self.cur_sec, s / n, mx, si, co))
            secs = [x for x in secs if now - x[0] <= 600]
            gust10 = max((x[2] for x in secs), default=None)
            mean10 = (sum(x[1] for x in secs) / len(secs)) if secs else None
            mean2 = [x[1] for x in secs if now - x[0] <= 120]
            mean2 = sum(mean2) / len(mean2) if mean2 else None
            swing = None
            angs = [(x[3], x[4]) for x in secs if x[3] or x[4]]
            if angs:
                cm = math.atan2(sum(a for a, _ in angs), sum(b for _, b in angs))
                devs = []
                for si, co in angs:
                    d = math.atan2(si, co) - cm
                    d = (d + math.pi) % (2 * math.pi) - math.pi
                    devs.append(d)
                swing = {
                    "mean": round(math.degrees(cm), 1),
                    "min": round(norm180(math.degrees(cm + min(devs))), 1),
                    "max": round(norm180(math.degrees(cm + max(devs))), 1),
                }
            rec = {k: v for k, v in self.record.items() if not k.startswith("_")}
            st = {
                "now": now,
                "active": self.active(now),
                "last_t": self.last_t,
                "speed": self.speed,
                "angle": self.angle,
                "g3": self.g3,
                "gust10": gust10,
                "mean10": mean10,
                "mean2": mean2,
                "swing": swing,
                "session": dict(self.session) if self.session else None,
                "today": dict(self.today) if self.today else None,
                "record": rec,
                "pos": self.pos,
                "sog": self.sog,
                "events": list(self.new_events),
            }
        if extra:
            st.update(extra)
        return st


# --------------------------------------------------------------------------------------
# Leitura do SignalK
# --------------------------------------------------------------------------------------
def too_old(ts, limit=30.0):
    """True se o timestamp ISO do SignalK tiver mais que `limit` s (dado velho do cache)."""
    if not ts or not isinstance(ts, str):
        return False
    try:
        t = ts.rstrip("Z").split(".")[0]
        dt = datetime.datetime.strptime(t, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        return time.time() - dt.timestamp() > limit
    except ValueError:
        return False


def signalk_reader(wind, stop):
    path = "/signalk/v1/stream?subscribe=none"
    sub = {
        "context": "vessels.self",
        "subscribe": [
            {"path": "environment.wind.speedApparent", "policy": "instant"},
            {"path": "environment.wind.angleApparent", "policy": "instant"},
            {"path": "navigation.position", "period": 10000, "policy": "fixed"},
            {"path": "navigation.speedOverGround", "period": 2000, "policy": "fixed"},
        ],
    }
    delay = 2
    while not stop.is_set():
        tok = sk_token()
        ws = WSClient(CFG["sk_host"], CFG["sk_port"], path, tok)
        try:
            ws.connect()
            ws.send_text(json.dumps(sub))
            log.info("conectado ao SignalK %s:%s%s", CFG["sk_host"], CFG["sk_port"],
                     " com token" if tok else "")
            need = sk_needs_login()
            wind.sk_auth = "invalid" if (need and tok) else "missing" if need else None
            if need:
                log.warning(
                    "o SignalK exige login e nao vai mandar dado nenhum: %s. Veja no README a secao "
                    "'Signal K with security on'.",
                    "o token em %s foi recusado (invalido ou expirado)" % (
                        "WS_SK_TOKEN" if CFG["sk_token"] else CFG["sk_token_file"]) if tok
                    else "\"Allow Readonly Access\" esta desligado e nao ha token")
            delay = 2
            while not stop.is_set():
                msg = json.loads(ws.recv_text())
                for upd in msg.get("updates", []) or []:
                    sp = an = None
                    for pv in upd.get("values", []) or []:
                        p, val = pv.get("path"), pv.get("value")
                        if val is None:
                            continue
                        try:  # um valor estranho nao pode derrubar a conexao
                            if p == "environment.wind.speedApparent":
                                sp = float(val)
                            elif p == "environment.wind.angleApparent":
                                an = float(val)
                            elif p == "navigation.position" and isinstance(val, dict):
                                if val.get("latitude") is not None and val.get("longitude") is not None:
                                    wind.on_pos(float(val["latitude"]), float(val["longitude"]))
                            elif p == "navigation.speedOverGround":
                                wind.on_sog(float(val))
                        except (TypeError, ValueError):
                            log.debug("valor ignorado em %s: %r", p, val)
                    if sp is not None or an is not None:
                        if too_old(upd.get("timestamp")):
                            continue  # valor em cache, nao e vento de agora
                        # usa o relogio local: o timestamp do NASA nao tem hora propria
                        t, off = wall_now()
                        wind.on_wind(t, sp, an, off=off)
        except Exception as e:
            if " 401 " in str(e):
                wind.sk_auth = "invalid"
            log.warning("SignalK: %s (tentando de novo em %ss)", e, delay)
        finally:
            ws.close()
        stop.wait(delay)
        delay = min(delay * 2, 30)


# --------------------------------------------------------------------------------------
# Kiosk: abre/fecha o Chromium e controla o flag do screen-idle
# --------------------------------------------------------------------------------------
class Kiosk:
    def __init__(self, wind):
        self.wind = wind
        self.on = False
        self.dismissed = False
        self.proc = None
        self.since_active = None
        self.since_inactive = None
        self.last_launch = 0
        self.launch_mono = 0.0   # mesma coisa no relogio monotonico (o vigia do fluxo usa este)
        self.last_wake = 0
        self.geo = None          # onde a janela foi aberta (x,y,w,h)
        self.touch_sig = None    # layout em que o touch foi mapeado pela ultima vez
        self.last_touch_check = 0
        self.last_dpms = 0
        self.last_geo_check = 0
        self.where = None        # onde a pagina do kiosk diz que esta (POST /api/where)
        self.where_t = 0
        self.misplaced_since = None
        self.last_where_check = 0
        self.where_fixes = []    # reaberturas por janela fora do lugar (pra nao entrar em loop)
        self.stream_t = 0.0      # ultima vez que a pagina do kiosk estava recebendo o fluxo ao vivo
        self.stream_fixes = []   # reaberturas por pagina sem fluxo (pra nao entrar em loop)
        self.mon_out = None      # ultima saida do xrandr --listmonitors (compartilhada)
        self.mon_t = 0.0
        self.mon_probe = 0.0     # ultima sondagem completa das saidas
        self.lock = threading.Lock()
        self._flag(False)

    def _flag(self, on):
        try:
            if on:
                with open(CFG["flag"], "w") as f:
                    f.write(str(int(time.time())))
            elif os.path.exists(CFG["flag"]):
                os.remove(CFG["flag"])
        except OSError as e:
            log.warning("flag %s: %s", CFG["flag"], e)

    def _wake_x(self):
        """Acorda o X: zera o protetor de tela e liga o DPMS.
        O backlight o screen-idle.sh segura; a imagem quem apaga e o proprio X."""
        e = os.environ.copy()
        e["DISPLAY"] = CFG["display"]
        e["XAUTHORITY"] = CFG["xauthority"]
        for args in (["xset", "s", "reset"], ["xset", "dpms", "force", "on"]):
            try:
                subprocess.run(args, env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        self.last_wake = time.time()

    def _monitors(self, env_):
        """Saida do `xrandr --listmonitors`, guardada por 2,5 s: as checagens de layout, de janela
        e do touch usam a mesma. Com --current o xrandr le a configuracao que o X ja tem; sem ele o
        Xorg sonda todos os conectores e propriedades a cada chamada. Uma sondagem completa por
        minuto continua, por garantia, para o X perceber uma TV ligada mesmo sem aviso do kernel."""
        now = time.monotonic()
        if self.mon_out is not None and now - self.mon_t < 2.5:
            return self.mon_out
        args = ["xrandr", "--current", "--listmonitors"]
        if now - self.mon_probe >= 60:
            args = ["xrandr", "--listmonitors"]
            self.mon_probe = now
        self.mon_out = subprocess.run(args, env=env_, capture_output=True, text=True, timeout=5).stdout
        self.mon_t = now
        return self.mon_out

    def _geometry(self, env_, strict=False):
        """Posicao/tamanho da DSI: le do xrandr, porque o layout das telas pode mudar."""
        if CFG["geometry"]:
            return [s.strip() for s in CFG["geometry"].split(",")]
        try:
            out = self._monitors(env_)
            for line in out.splitlines():
                if CFG["monitor"] in line:
                    # ex: " 1: +DSI-1 800/212x480/127+1920+0  DSI-1"
                    geo = line.split()[2]
                    w = geo.split("/")[0]
                    h = geo.split("x")[1].split("/")[0]
                    x, y = geo.split("+")[1:3]
                    return [x, y, w, h]
        except (OSError, subprocess.SubprocessError, IndexError, ValueError) as ex:
            log.warning("xrandr: %s", ex)
        return None if strict else ["0", "0", "800", "480"]

    def _xenv(self):
        e = os.environ.copy()
        e["DISPLAY"] = CFG["display"]
        e["XAUTHORITY"] = CFG["xauthority"]
        return e

    def keep_x_settings(self, now):
        if not CFG["no_dpms"] or now - self.last_dpms < 60:
            return
        self.last_dpms = now
        try:
            subprocess.run(["xset", "s", "off", "s", "noblank", "-dpms"], env=self._xenv(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass

    def map_touch(self, now):
        """Prende o touch da DSI na propria DSI. Reaplica sempre que o layout mudar (TV liga/desliga)."""
        if not CFG["touch"] or now - self.last_touch_check < 5:
            return
        self.last_touch_check = now
        e = self._xenv()
        try:
            mons = self._monitors(e)
            out_name = None
            for line in mons.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and CFG["monitor"] in parts[-1]:
                    out_name = parts[-1]
            if not out_name:
                return
            sig = mons.strip()
            names = subprocess.run(["xinput", "list", "--name-only"], env=e, capture_output=True, text=True, timeout=5).stdout
            devs = [n.strip() for n in names.splitlines() if CFG["touch"].lower() in n.lower()]
            sig += "|" + ",".join(devs)
            if not devs or sig == self.touch_sig:
                return
            for d in devs:
                subprocess.run(["xinput", "map-to-output", d, out_name], env=e,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            self.touch_sig = sig
            log.info("touch %s mapeado na %s", devs, out_name)
        except (OSError, subprocess.SubprocessError) as ex:
            log.warning("touch: %s", ex)

    def _browser(self):
        for name in ("chromium-browser", "chromium"):
            p = shutil.which(name)
            if p:
                return p
        return None

    def _launch(self):
        if not CFG["kiosk"]:
            return
        exe = self._browser()
        if not exe:
            log.warning("Chromium nao encontrado")
            return
        e = os.environ.copy()
        e["DISPLAY"] = CFG["display"]
        e["XAUTHORITY"] = CFG["xauthority"]
        x, y, w, h = self._geometry(e)
        self.geo = [x, y, w, h]
        log.info("abrindo na tela %s em %s,%s (%sx%s)", CFG["monitor"], x, y, w, h)
        args = [
            exe,
            "--kiosk",
            "--app=http://localhost:{}/?kiosk=1".format(CFG["http_port"]),
            "--window-position={},{}".format(x, y),
            "--window-size={},{}".format(w, h),
            "--user-data-dir=" + CFG["browser_profile"],
            "--noerrdialogs",
            "--disable-session-crashed-bubble",
            "--no-first-run",
            "--disable-features=Translate,TranslateUI",
            # nada de baixar componentes nem falar com a Google por conta propria (no 4G do barco
            # o perfil chegou a baixar 140 MB); a pagina e local
            "--disable-component-update",
            "--disable-background-networking",
            "--check-for-update-interval=31536000",
            "--password-store=basic",
            "--overscroll-history-navigation=0",
            "--disable-pinch",
        ]
        try:
            self.proc = subprocess.Popen(
                args, env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
            )
            self.last_launch = time.time()
            self.launch_mono = time.monotonic()
            log.info("tela de vento aberta (pid %s)", self.proc.pid)
        except OSError as ex:
            log.warning("falha abrindo o Chromium: %s", ex)

    def _kill(self):
        p, self.proc = self.proc, None
        if not p or p.poll() is not None:
            return
        try:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        log.info("tela de vento fechada")

    def report_where(self, d):
        """A pagina do kiosk informa onde a janela esta de verdade (posicao e tamanho da tela)."""
        with self.lock:
            self.where = d
            self.where_t = time.time()

    def stream_seen(self):
        """A pagina do kiosk esta recebendo o fluxo ao vivo (chamado pelo SSE a cada evento)."""
        self.stream_t = time.monotonic()

    def _check_stream(self, now=None):
        """A pagina do kiosk pode ficar parada em "SEM CONEXAO" com o servidor funcionando (visto
        no Chromium do Bookworm: o EventSource parou sem nenhuma conexao aberta). Ela mesma tenta
        reconectar e recarregar; se mesmo assim passar 2 min sem fluxo, reabre o Chromium.
        No maximo 3 vezes em 30 min. Relogio monotonico: o Pi nao tem RTC e o chrony da passos
        grandes no boot, que no relogio de parede pareceriam minutos sem fluxo."""
        now = time.monotonic() if now is None else now
        self.stream_fixes = [t for t in self.stream_fixes if now - t < 1800]
        if len(self.stream_fixes) >= 3 or now - max(self.launch_mono, self.stream_t) < 120:
            return False
        self.stream_fixes.append(now)
        log.warning("a pagina do kiosk esta ha 2 min sem receber o vento ao vivo: reabrindo o Chromium%s",
                    " (3a vez em 30 min: pausando essa checagem)" if len(self.stream_fixes) >= 3 else "")
        self._kill()
        self._wake_x()
        self._launch()
        return True

    @staticmethod
    def _placed_ok(w, g):
        """A janela do kiosk esta na DSI? Centro da janela dentro da DSI e tela do tamanho da DSI."""
        try:
            x, y, wd, ht = (int(v) for v in g)
            dpr = float(w.get("dpr") or 1) or 1
            cx = (float(w["x"]) + float(w["ow"]) / 2) * dpr
            cy = (float(w["y"]) + float(w["oh"]) / 2) * dpr
            sw, sh = float(w["sw"]) * dpr, float(w["sh"]) * dpr
        except (KeyError, TypeError, ValueError):
            return True  # relatorio estranho: nao mexe
        inside = x <= cx < x + wd and y <= cy < y + ht
        same_size = abs(sw - wd) <= 2 and abs(sh - ht) <= 2
        return inside and same_size

    @staticmethod
    def anchor_screen(now):
        """Janela do anchorscreen aberta na DSI: ele renova o flag a cada 10 s. Flag velho (o
        anchorscreen morreu sem apagar) nao conta, pra tela de vento nunca sumir por engano."""
        p = CFG["anchor_flag"]
        if not p:
            return False
        try:
            return abs(now - os.stat(p).st_mtime) < 60  # abs: relogio do Pi (sem RTC) que pulou
        except OSError:
            return False

    def dismiss(self):
        with self.lock:
            self.dismissed = True
            self._kill()
            self._flag(False)

    def tick(self):
        now = time.time()
        with self.lock:
            self.keep_x_settings(now)
            self.map_touch(now)
            act = self.wind.active(now)
            if act:
                self.since_inactive = None
                self.since_active = self.since_active or now
            else:
                self.since_active = None
                self.since_inactive = self.since_inactive or now
            anchor = self.anchor_screen(now)
            if not self.on and act and now - self.since_active >= CFG["on_after_s"] and self.wind.streaming(now):
                self.on = True
                self.dismissed = False
                self._flag(True)
                log.info("vento chegando: instrumentos ligados")
                self._wake_x()
                if not anchor:
                    self._launch()
            elif self.on and not act and now - self.since_inactive >= CFG["off_after_s"]:
                self.on = False
                self.dismissed = False
                self._kill()
                self._flag(False)
                log.info("sem vento: instrumentos desligados")
            elif self.on and not self.dismissed:
                self._flag(True)  # renova (e recria se alguem apagou)
                if anchor:
                    # ancora no fundo: o anchorscreen mostra o vento (meia tela) na janela dele
                    if self.proc is not None:
                        log.info("ancora no fundo: o vento aparece na meia tela do anchorscreen")
                        self._kill()
                    if now - self.last_wake >= 10:
                        self._wake_x()
                    return
                dead = self.proc is None or self.proc.poll() is not None
                if now - self.last_wake >= 10:
                    self._wake_x()  # impede o X de apagar a imagem (protetor de tela / DPMS)
                # TV ligada/desligada muda o layout das telas (hotplug HDMI): a DSI troca de
                # posicao e a janela, que ficou na posicao antiga, cai na TV. Reabre no lugar certo.
                if not dead and self.geo and now - self.last_geo_check >= 3:
                    self.last_geo_check = now
                    e = os.environ.copy()
                    e["DISPLAY"] = CFG["display"]
                    e["XAUTHORITY"] = CFG["xauthority"]
                    g = self._geometry(e, strict=True)
                    if g and g != self.geo:  # None = DSI sumiu por um instante no hotplug: espera
                        log.info("layout das telas mudou (%s -> %s): reabrindo na %s", self.geo, g, CFG["monitor"])
                        self._kill()
                        self._wake_x()
                        self._launch()
                # Mesmo sem mudar a posicao da DSI, um hotplug (a DSI "pisca" quando a TV liga)
                # faz o Chromium mudar a janela pra tela principal (a TV). Quem sabe onde a janela
                # esta e a propria pagina: ela manda posicao e tamanho da tela a cada 2 s.
                dead = self.proc is None or self.proc.poll() is not None
                self.where_fixes = [t for t in self.where_fixes if now - t < 600]
                if not dead and now - self.last_where_check >= 2 and len(self.where_fixes) < 3:
                    self.last_where_check = now
                    w = self.where
                    if w and now - self.where_t < 6 and self.where_t > self.last_launch + 3:
                        g = self._geometry(self._xenv(), strict=True)
                        if g and not self._placed_ok(w, g):
                            self.misplaced_since = self.misplaced_since or now
                            if now - self.misplaced_since >= 3:
                                log.info("janela fora da %s (pagina em %s,%s, tela %sx%s): reabrindo",
                                         CFG["monitor"], w.get("x"), w.get("y"), w.get("sw"), w.get("sh"))
                                self.misplaced_since = None
                                self.where = None
                                self.where_fixes.append(now)
                                if len(self.where_fixes) >= 3:
                                    log.warning("3 reaberturas em 10 min e a janela continua fora da %s: "
                                                "pausando essa checagem por 10 min", CFG["monitor"])
                                self._kill()
                                self._wake_x()
                                self._launch()
                        else:
                            self.misplaced_since = None
                dead = self.proc is None or self.proc.poll() is not None
                if not dead:
                    self._check_stream()
                dead = self.proc is None or self.proc.poll() is not None
                if dead and CFG["kiosk"] and now - self.last_launch > 15:
                    self._launch()  # caiu ou X ainda nao estava pronto: tenta de novo

    def shutdown(self):
        with self.lock:
            self._kill()
            self._flag(False)


# --------------------------------------------------------------------------------------
# HTTP + SSE
# --------------------------------------------------------------------------------------
RANGES = {"15m": 900, "1h": 3600, "6h": 21600, "24h": 86400}
PROXY_HEADERS = ("X-Forwarded-For", "Forwarded", "X-Real-IP")
STREAM_MAX_S = 600


def _ip(addr):
    try:
        ip = ipaddress.ip_address(str(addr).split("%", 1)[0])
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def is_loopback(addr):
    ip = _ip(addr)
    return ip is not None and ip.is_loopback


def host_allowed(host_header):
    """Aceita IP (v4/v6), localhost e os nomes de WS_ALLOWED_HOSTS. Um ataque de DNS rebinding
    chega com o nome do dominio do atacante no Host, e ai e recusado."""
    if not host_header:
        return False
    h = host_header.strip().lower()
    if h.startswith("["):
        h = h[1:].split("]", 1)[0]
    elif h.count(":") == 1:
        h = h.split(":", 1)[0]
    if h == "localhost" or _ip(h) is not None:
        return True
    return h in [n.strip().lower() for n in CFG["allowed_hosts"].split(",") if n.strip()]


_nets_cache = {}


def client_allowed(addr):
    """O cliente esta numa das redes de WS_ALLOWED_NETS (LAN do barco, Tailscale, o Pi)?"""
    spec = CFG["allowed_nets"]
    nets = _nets_cache.get(spec)
    if nets is None:
        nets = []
        for n in spec.split(","):
            n = n.strip()
            if n:
                try:
                    nets.append(ipaddress.ip_network(n, strict=False))
                except ValueError:
                    log.warning("WS_ALLOWED_NETS: rede invalida %r ignorada", n)
        _nets_cache[spec] = nets
    ip = _ip(addr)
    return ip is not None and any(ip.version == n.version and ip in n for n in nets)


def forwarded_client(peer, xff):
    """Endereco real do cliente. Atras de um proxy reverso no proprio Pi (Caddy com o dominio),
    toda conexao chega de 127.0.0.1 e o proxy diz quem e o cliente no X-Forwarded-For. So vale
    vindo do loopback, e so o ultimo endereco da lista (o que o proxy viu). "" = invalido."""
    if not xff or not is_loopback(peer):
        return peer
    last = xff.split(",")[-1].strip()
    if last.startswith("["):
        last = last[1:].split("]", 1)[0]
    elif last.count(":") == 1:
        last = last.split(":", 1)[0]
    return last if _ip(last) is not None else ""


def make_handler(wind, store, kiosk):
    def full_state():
        st = wind.state({"kiosk": kiosk.on, "dismissed": kiosk.dismissed, "sk_auth": wind.sk_auth})
        return st

    streams = threading.BoundedSemaphore(CFG["max_streams"])

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30  # conexao parada (ou mandando 1 byte de vez em quando) nao segura a thread

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8", close=False):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, separators=(",", ":")).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if close:  # o proxy nao devolve ao pool uma conexao que o servidor vai fechar
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _local(self):
            """A propria janela do kiosk no Pi: loopback e sem cabecalho de proxy (atras do Caddy
            todo mundo chega de 127.0.0.1, mas com X-Forwarded-For)."""
            return is_loopback(self.client_address[0]) and not any(
                self.headers.get(h) is not None for h in PROXY_HEADERS)

        def _gate(self):
            xff = ",".join(self.headers.get_all("X-Forwarded-For") or [])
            if not client_allowed(forwarded_client(self.client_address[0], xff)):
                self._send(403, {"error": "client network not allowed"})
                return False
            if not host_allowed(self.headers.get("Host")):
                self._send(421, {"error": "host not allowed"})
                return False
            return True

        def do_GET(self):
            if not self._gate():
                return
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                try:
                    with open(os.path.join(CFG["static"], "index.html"), "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                except OSError:
                    return self._send(500, "index.html nao encontrado", "text/plain")
            if u.path == "/api/state":
                return self._send(200, full_state())
            if u.path == "/api/history":
                r = q.get("range", ["1h"])[0]
                secs = RANGES.get(r, 3600)
                return self._send(200, store.history(secs))
            if u.path == "/api/top":
                return self._send(200, {"record": full_state()["record"], "days": store.top_days(30)})
            if u.path == "/api/stream":
                return self._stream("kiosk" in q)
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._gate():
                return
            u = urlparse(self.path)
            if u.path == "/api/dismiss":
                # so o X da propria tela do Pi fecha o kiosk. O cabecalho proprio obriga o
                # navegador a pedir licenca (preflight) antes: um site qualquer nao consegue.
                if not self._local() or self.headers.get("X-Windscreen") != "1":
                    return self._send(403, {"error": "local only"})
                kiosk.dismiss()
                return self._send(200, {"ok": True})
            if u.path == "/api/where":
                # so a janela do kiosk, aberta no proprio Pi, informa a posicao
                if not self._local():
                    return self._send(403, {"error": "local only"})
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 4096)
                    d = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(d, dict):
                        raise ValueError
                except (ValueError, UnicodeDecodeError):
                    return self._send(400, {"error": "bad json"})
                kiosk.report_where(d)
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})

        def _event(self, name, data):
            payload = "event: {}\ndata: {}\n\n".format(name, json.dumps(data, separators=(",", ":")))
            self.wfile.write(payload.encode())
            self.wfile.flush()

        def _stream(self, kiosk_page=False):
            self.close_connection = True
            # a tela do proprio Pi (kiosk e o meio a meio do anchorscreen) nunca fica sem vaga
            local = self._local()
            if not local and not streams.acquire(blocking=False):
                return self._send(503, {"error": "too many open pages"}, close=True)
            try:
                self._stream_body(local and kiosk_page)
            finally:
                if not local:
                    streams.release()

        def _stream_body(self, kiosk_page=False):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            # "close", nunca "keep-alive": o send_header do http.server troca o close_connection
            # pelo valor desse cabecalho, e com "keep-alive" o servidor parava de mandar no fim do
            # stream mas deixava o socket aberto esperando outra requisicao (30 s): o navegador nao
            # via o fim e a pagina ficava em "SEM CONEXAO" a cada troca. Sem tamanho, a resposta
            # termina quando a conexao fecha.
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            last_seq, last_live, last_state = -1, float("-inf"), float("-inf")
            try:
                # a pagina reabre sozinha (bye na hora, erro em 2 s com espera crescente): o retry do
                # navegador fica mais longo para os dois nao pedirem juntos
                self.wfile.write(b"retry: 5000\n\n")
                self._event("state", full_state())
                last_state = time.monotonic()  # cadencia monotonica: um salto do relogio nao para o envio
                if kiosk_page:
                    kiosk.stream_seen()
                # Cada stream dura no maximo STREAM_MAX_S: uma aba suspensa no celular nao segura a
                # vaga para sempre, e uma pagina do kiosk travada (que nao reabre) para de marcar
                # stream_seen, e o _check_stream reabre o Chromium. Antes de fechar, o evento "bye"
                # pede a pagina para abrir outro na hora, e o socket fecha logo em seguida.
                ends = time.monotonic() + STREAM_MAX_S
                while time.monotonic() < ends:
                    with wind.cond:
                        wind.cond.wait(timeout=1.0)
                    now = time.monotonic()
                    lv = wind.live()
                    if lv["seq"] != last_seq and now - last_live >= 0.2:
                        self._event("live", lv)
                        last_seq, last_live = lv["seq"], now
                    if now - last_state >= 1.0:
                        self._event("state", full_state())
                        last_state = now
                        if kiosk_page:
                            kiosk.stream_seen()
                self._event("bye", {})
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *a, **kw):
        self.conns = threading.BoundedSemaphore(CFG["max_conns"])
        super().__init__(*a, **kw)

    def process_request(self, request, client_address):
        # limite de conexoes simultaneas de fora do Pi (o kiosk e o Caddy ficam fora do limite;
        # pelo Caddy, quem limita as paginas ao vivo e o WS_MAX_STREAMS)
        if is_loopback(client_address[0]):
            return super().process_request(request, client_address)
        if not self.conns.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.conns.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            if not is_loopback(client_address[0]):
                self.conns.release()

    def handle_error(self, request, client_address):
        # navegador que fecha a conexao (aba fechada, celular bloqueado) nao e erro: sem
        # traceback no journal. O resto vira uma linha de log.
        e = sys.exc_info()[1]
        if isinstance(e, (ConnectionError, socket.timeout)):
            return
        log.warning("http: erro com %s: %r", client_address[0], e)


# --------------------------------------------------------------------------------------
def _locked(lock, fn):
    with lock:
        return fn()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    clock = ClockGate(CFG["clock_ready_file"], CFG["clock_wait"])
    store = Store(CFG["db"], clock=clock)
    if not clock.ready():
        log.warning("relogio ainda nao confiavel (%s): a tela funciona, mas o historico espera na memoria "
                    "ate ele acertar", clock.source)
    wind = Wind(store)
    kiosk = Kiosk(wind)
    stop = threading.Event()

    def bye(*_):
        stop.set()

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)

    threading.Thread(target=signalk_reader, args=(wind, stop), daemon=True).start()
    httpd = Server((CFG["http_bind"], CFG["http_port"]), make_handler(wind, store, kiosk))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("windscreen %s: tela de vento em http://%s:%s/", __version__, CFG["http_bind"], CFG["http_port"])

    next_prune = 0.0  # monotonico: um salto do relogio nao adianta nem atrasa o prune
    last_flush = time.monotonic()
    try:
        while not stop.is_set():
            wind.tick()
            kiosk.tick()
            if time.monotonic() - last_flush >= CFG["flush_s"]:
                last_flush = time.monotonic()
                try:
                    store.flush()  # fora do wind.lock: a leitura do vento nao espera o disco
                except Exception as e:
                    log.warning("falha gravando amostras (tento de novo em %.0f s): %s", CFG["flush_s"], e)
            if time.monotonic() >= next_prune:
                done = None
                try:
                    done = store.prune(CFG["retention_days"])
                except Exception as e:
                    log.warning("prune: %s", e)
                # rodou: de novo em 1 dia; adiado (relogio ainda nao confiavel) ou falhou: em 1 h
                next_prune = time.monotonic() + (86400 if done is not None else 3600)
            stop.wait(1.0)
    finally:
        # gravar primeiro (o systemd espera pouco no SIGTERM) e cada passo por conta propria:
        # uma falha ao fechar o Chromium nao pode custar o ultimo minuto de amostras
        for nome, passo in (("bloco atual", lambda: _locked(wind.lock, wind._flush_bucket)),
                            ("amostras", store.flush),
                            ("espera", store.drop_held),
                            ("recorde", wind.tick),
                            ("kiosk", kiosk.shutdown),
                            ("http", httpd.shutdown)):
            try:
                passo()
            except Exception as e:
                log.warning("ao encerrar (%s): %s", nome, e)
    log.info("encerrado")


if __name__ == "__main__":
    main()
