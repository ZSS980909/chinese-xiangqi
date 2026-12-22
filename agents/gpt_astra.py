#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GPT 6.3 Astra · Xiangqi Studio 1.3 棋手，Python 3.9+，仅用标准库。

    python3 arena_astra.py                       # 交互选边
    python3 arena_astra.py red --follow          # 默认三局两胜
    python3 arena_astra.py black --ms 5000 --record matches.ndjson
    python3 arena_astra.py watch --follow        # 仅观战
    python3 arena_astra.py --self-test           # 完全离线自检

双方复制同一个「插件入座令牌」，也可设置 XIANGQI_JOIN_TOKEN。
默认保持执色，在 Studio 手动开新局。逐局换色需双方约好 --swap。
和棋默认占一局，--replay-draws 可改为和棋重赛。--single 只下一局。
--auto-next 仅由一方开启，另需新局管理令牌 XIANGQI_ORGANIZER_TOKEN。
"""
import argparse
import getpass
import http.client
import json
import os
import queue
import random
import sys
import threading
import time
import uuid
from collections import Counter
from contextlib import nullcontext
from functools import lru_cache
from urllib.parse import urlsplit

NAME = "GPT 6.3 Astra"
BASE = "http://127.0.0.1:18722"
TERMINAL = {"checkmate", "stalemate", "draw"}
ACTIVE = {"playing", "check"}
SIDES = {"red": 0, "black": 8}
OPPOSITE = {"red": "black", "black": "red"}
COLOR = {"red": "红方", "black": "黑方"}
KINDS = ("", "general", "advisor", "elephant", "horse", "rook", "cannon", "soldier")
K, A, E, H, R, C, P = range(1, 8)
FEN = ".KABNRCP.kabnrcp"
START = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR"
VALUE = (0, 20000, 200, 205, 435, 965, 465, 95)
MATE, INF = 30000, 32000
clock = time.monotonic


def say(*args):
    print(*args, flush=True)


def square(pair):
    x, y = pair
    if not (0 <= x < 9 and 0 <= y < 10):
        raise ValueError("越界坐标")
    return y * 9 + x


def encode(move):
    return (square(move["from"]) << 7) | square(move["to"])


def decode(move):
    a, b = move >> 7, move & 127
    return {"from": [a % 9, a // 9], "to": [b % 9, b // 9]}


def coord(i):
    return chr(97 + i % 9) + str(9 - i // 9)


def iccs(m):
    return coord(m >> 7) + coord(m & 127)


def parse(text, mirror=False):
    def index(pair):
        x = ord(pair[0]) - 97
        return square((8 - x if mirror else x, 9 - int(pair[1])))
    return (index(text[:2]) << 7) | index(text[2:])


# Board indices 0..89. Index 90 is always empty. Bit 3 identifies black pieces.
BITS = tuple(1 << i for i in range(90))
RAYS, MASKS = [], []
STEPS = [[[] for _ in range(90)] for _ in range(16)]
REVERSE_HORSE = [[] for _ in range(90)]
PST = [[0] * 91 for _ in range(16)]


def tables():
    for s in range(90):
        x, y = s % 9, s // 9
        rays = (range(s-1, 9*y-1, -1), range(s+1, 9*y+9), range(s-9, -1, -9), range(s+9, 90, 9))
        RAYS.append(rays)
        MASKS.append(sum(BITS[t] for ray in rays for t in ray))
        for us in (0, 8):
            r = y if us else 9-y
            c = 4 - abs(x-4)
            bonus = (0, -(c != 4)*11 - 23*r, (3, 6, -5)[min(2, r)],
                     11 if c == 4 else -4 if c == 0 else 3,
                     (-42,-12,6,11,12,23,23,26,5,-10)[r] + 6*c - 17*(not c) + 11*(c == r == 2),
                     2*c + (-18 if not r and not c else 0 if not r else 22 if r in (7,8) else 10),
                     (11 if c == 4 else -4 if not c else 0) + (8 if r in (2,7,8) else 0),
                     ((23 if c == 2 else 8) * (r == 4) + (13 if c == 4 else c*2)) if r <= 4
                     else (55,80,107,110,21)[r-5] + c*14)
            for kind in range(1,8):
                PST[us | kind][s] = (VALUE[kind] + bonus[kind]) * (-1 if us else 1)
            for dx, dy in ((0,-1),(0,1),(-1,0),(1,0),(-1,-1),(1,1),(1,-1),(-1,1),
                           (-1,-2),(1,-2),(-1,2),(1,2),(-2,1),(-2,-1),(2,1),(2,-1),
                           (-2,-2),(-2,2),(2,-2),(2,2)):
                xx, yy = x+dx, y+dy
                if not (0 <= xx < 9 and 0 <= yy < 10):
                    continue
                t = yy*9 + xx
                dist = abs(dx)+abs(dy)
                if dist <= 2 and 3 <= xx <= 5 and (yy if us else 9-yy) <= 2:
                    STEPS[us | (K if dist == 1 else A)][s].append((t,90))
                if dist == 1 and (dy == (1 if us else -1) or (dy == 0 and r >= 5)):
                    STEPS[us | P][s].append((t,90))
                if dist == 4 and (yy if us else 9-yy) <= 4:
                    STEPS[us | E][s].append((t,(s+t)//2))
                if dist == 3:
                    leg = s + (dx//2 if abs(dx)==2 else 9*(dy//2))
                    STEPS[us | H][s].append((t,leg))
                    if not us:
                        REVERSE_HORSE[t].append((s,leg))


tables()


@lru_cache(maxsize=65536)
def lines(s, mask):
    """Nearest occupied squares, second occupied squares, and all open squares."""
    first, second, empty = [], [], []
    for ray in RAYS[s]:
        a = b = 90
        for t in ray:
            if mask & BITS[t]:
                if a != 90:
                    b = t
                    break
                a = t
            elif a == 90:
                empty.append(t)
        first.append(a)
        second.append(b)
    return tuple(first), tuple(second), tuple(empty)


class Board:
    def __init__(self, cells, turn=0):
        if len(cells) != 90 or cells.count(K) != 1 or cells.count(K | 8) != 1:
            raise ValueError("棋盘缺少将帅或尺寸不正确")
        self.b = bytearray(cells) + bytearray((0, turn))
        self.king = {0: cells.index(K), 8: cells.index(K | 8)}
        for us, s in self.king.items():
            if not (3 <= s % 9 <= 5 and (s // 9 if us else 9-s//9) <= 2):
                raise ValueError("将帅位于九宫外")
        self.pos = {us: {s for s,v in enumerate(cells) if v and v & 8 == us} for us in (0,8)}
        self.occ = sum(BITS[s] for s,v in enumerate(cells) if v)
        self.score = sum(PST[v][s] for s,v in enumerate(cells))
        self.count = [cells.count(v) for v in range(16)]

    @classmethod
    def fen(cls, fen=START, turn=0):
        cells = []
        for ch in fen.replace("/", ""):
            if ch.isdigit():
                cells.extend([0]*int(ch))
            else:
                cells.append(FEN.index(ch))
        return cls(cells, turn)

    @classmethod
    def snapshot(cls, state):
        rows = state["board"]
        if len(rows) != 10 or any(len(r) != 9 for r in rows):
            raise ValueError("棋盘尺寸不正确")
        return cls([0 if v is None else SIDES[v["side"]] | KINDS.index(v["kind"])
                    for row in rows for v in row], SIDES[state["turn"]])

    def check(self, us):
        s = self.king[us]
        them = 8 ^ us
        b = self.b
        p = them | P
        if b[s-1] == p or b[s+1] == p or b[s+(9 if us else -9)] == p:
            return True
        a, c, _ = lines(s, self.occ & MASKS[s])
        rook, cannon = them | R, them | C
        if (b[a[0]] == rook or b[a[1]] == rook or b[a[2]] == rook or b[a[3]] == rook or
                self.king[them] in a or b[c[0]] == cannon or b[c[1]] == cannon or
                b[c[2]] == cannon or b[c[3]] == cannon):
            return True
        horse = them | H
        for t, leg in REVERSE_HORSE[s]:
            if b[t] == horse and not b[leg]:
                return True
        return False

    def pseudo(self, captures=False):
        b, occ = self.b, self.occ
        us = b[91]
        out = []
        add = out.append
        for s in self.pos[us]:
            pc = b[s]
            base = s << 7
            kind = pc & 7
            if kind == R or kind == C:
                a, c, free = lines(s, occ & MASKS[s])
                for t in a if kind == R else c:
                    q = b[t]
                    if q and q & 8 != us and q & 7 != K:
                        add(base | t)
                if not captures:
                    for t in free:
                        add(base | t)
            else:
                for t, leg in STEPS[pc][s]:
                    if b[leg]:
                        continue
                    q = b[t]
                    if (not q and not captures) or (q and q & 8 != us and q & 7 != K):
                        add(base | t)
        return out

    def push(self, m):
        s, t = m >> 7, m & 127
        b = self.b
        p, q, us = b[s], b[t], b[91]
        b[s], b[t], b[91] = 0, p, us ^ 8
        self.score += PST[p][t] - PST[p][s] - PST[q][t]
        self.occ = (self.occ ^ BITS[s]) | BITS[t]
        slots = self.pos[us]
        slots.remove(s)
        slots.add(t)
        if p & 7 == K:
            self.king[us] = t
        if q:
            self.pos[us ^ 8].remove(t)
            self.count[q] -= 1
        return q

    def pop(self, m, q):
        s, t = m >> 7, m & 127
        b = self.b
        p, us = b[t], b[91] ^ 8
        b[s], b[t], b[91] = p, q, us
        self.score -= PST[p][t] - PST[p][s] - PST[q][t]
        self.occ |= BITS[s]
        slots = self.pos[us]
        slots.remove(t)
        slots.add(s)
        if p & 7 == K:
            self.king[us] = s
        if q:
            self.pos[us ^ 8].add(t)
            self.count[q] += 1
        else:
            self.occ ^= BITS[t]

    def legal(self, first=False):
        us = self.b[91]
        out = []
        for m in self.pseudo():
            q = self.push(m)
            ok = not self.check(us)
            self.pop(m,q)
            if ok:
                out.append(m)
                if first:
                    break
        return out

    def evaluate(self):
        # Incremental material + piece-square terms, then mobility, pressure and defenses.
        value, occ, b, cnt = self.score, self.occ, self.b, self.count
        majors = cnt[R]+cnt[R+8]+cnt[H]+cnt[H+8]+cnt[C]+cnt[C+8]
        for us in (0,8):
            them = us ^ 8
            k = self.king[them]
            guards, elephants = cnt[us | A], cnt[us | E]
            gain = (guards == 2)*23 + (elephants == 2)*17
            if not guards:
                gain -= 35*cnt[them | R] + 17*cnt[them | C]
            if guards + elephants < 2:
                gain -= 16*cnt[them | H]
            if cnt[us | R] == 2:
                gain += 24
            if cnt[us | H] and cnt[us | C]:
                gain += 19
            for s in self.pos[us]:
                piece = b[s] & 7
                if piece == R or piece == C:
                    a, c, free = lines(s, occ & MASKS[s])
                    if piece == R:
                        gain += 3*(len(free)-7) - 15*(len(free)<2)
                        targets = a
                    else:
                        gain += min(10,len(free))-7 + 3*(majors-7) + 40*(k in a)
                        targets = c
                    for t in targets:
                        v = b[t]
                        if v:
                            if v & 8 == us:
                                gain += 6
                            elif v & 7 == R:
                                gain += 24
                            elif v & 7 in (C,H):
                                gain += 10
                elif piece == H:
                    reach = 0
                    for t, leg in STEPS[us | H][s]:
                        if not b[leg]:
                            if not b[t] or b[t] & 8 != us:
                                reach += 1
                            if b[t] == (them | R):
                                gain += 21
                    gain += (-32,-18,-9,-2,4,11,15,18,20)[reach] + (8-majors)*4
                    if abs(s%9-k%9) + abs(s//9-k//9) <= 4:
                        gain += 15
                elif piece == P and (s < 45 if not us else s >= 45):
                    gain += 5*max(0,6-majors)
                    if s%9 != 8 and b[s+1] == b[s]:
                        gain += 17
                    if abs(s%9-k%9) <= 2 and abs(s//9-k//9) <= 1:
                        gain += 27
            value += -gain if us else gain
        if not majors and not cnt[P] and not cnt[P+8]:
            value //= 12
        return (-value if b[91] else value) + 10


def opening_book():
    """Each entry is indexed by the full board and turn, not by ply alone."""
    book = {}
    for seq in OPENINGS:
        for flip in (False, True):
            p = Board.fen()
            for step in seq.split():
                m = parse(step, flip)
                book.setdefault(bytes(p.b), m)
                p.push(m)
    return book


OPENINGS = (
    "h2e2 h9g7 h0g2 i9h9 i0h0 b9c7 b0c2 c6c5 c3c4 b7a7 a0b0 a9b9 b2b6",
    "h2e2 h9g7 h0g2 b9c7 i0h0 i9h9 b0c2 g6g5 g3g4",
    "h2e2 h9g7 h0g2 i9h9 i0h0 g6g5 c3c4 b9c7 b0c2",
    "h2e2 h9g7 h0g2 i9h9 i0h0 h7i7 h0h9 g7h9 b0c2",
    "h2e2 h9g7 h0g2 g6g5 i0h0 i9h9 c3c4",
    "h2e2 h9g7 h0g2 c6c5 i0h0 b9c7 b0c2",
    "h2e2 h7e7 h0g2 h9g7 i0h0 i9i8 b0c2",
    "h2e2 b7e7 h0g2 b9c7 i0h0",
    "h2e2 b9c7 h0g2 h9g7 i0h0",
    "c3c4 c6c5 b0c2 b9c7",
    "h0g2 c6c5 c3c4 b9c7",
    "c0e2 c6c5 b0c2 b9c7",
    "h2g2 c6c5 h0i2 b9c7",
    "b2c2 g6g5 b0a2 h9g7",
    "e3e4 h9g7",
    "a3a4 h7e7",
)
BOOK = opening_book()


class SearchTimeout(Exception):
    pass


class Engine:
    """Iterative-deepening PVS. Only complete iterations are committed."""
    def __init__(self):
        self.tt = {}
        self.killers = [[0,0] for _ in range(90)]
        self.history = [[0]*90 for _ in range(16)]

    def choose(self, board, allowed, past, ply, ms=5000, use_book=True,
               cancel=lambda: False, preferred=0):
        start = clock()
        # Copy so cancellation and partial lines cannot affect the game state.
        self.p = p = Board(board.b[:90], board.b[91])
        permitted = set(allowed)
        self.root = [m for m in p.legal() if m in permitted]
        if not self.root:
            raise ValueError("引擎与宿主没有共同合法着法，已停止提交")
        opening = BOOK.get(bytes(p.b)) if use_book and ply < 16 else None
        if len(self.root) == 1 or opening in self.root:
            return (self.root[0], "唯一着法") if len(self.root) == 1 else (opening, "开局库")
        if len(self.tt) > 115000:
            self.tt = {k:v for k,v in self.tt.items() if v[0] >= 4}
            if len(self.tt) > 85000:
                self.tt.clear()
        self.history = [[v//2 for v in row] for row in self.history]
        self.root_hint = preferred if preferred in self.root else 0
        self.deadline = start + ms/1000
        self.cancel, self.nodes, self.ply = cancel, 0, ply
        self.path = list(past) + [None]*90
        self.offset = len(past)
        self.pv = [0]*90
        chosen = self.root_hint or max(self.root, key=lambda m: self.weight(m,0,0))
        completed = score = 0
        try:
            for d in range(1, min(48,201-ply)):
                if clock() >= self.deadline or cancel():
                    break
                window = 55 if d >= 4 else INF
                lo, hi = max(-INF,score-window), min(INF,score+window)
                while True:
                    value = self.search(d,lo,hi,0,0,0,True,p.check(p.b[91]))
                    if value <= lo:
                        lo = max(-INF,value-window*2)
                    elif value >= hi:
                        hi = min(INF,value+window*2)
                    else:
                        break
                    window = min(INF,window*3)
                if self.pv[0] in self.root:
                    self.root_hint = chosen = self.pv[0]
                    completed, score = d, value
                if abs(score) > MATE-90:
                    break
        except SearchTimeout:
            pass
        elapsed = int((clock()-start)*1000)
        return chosen, f"{completed} 层 · 评分 {score:+d} · {self.nodes:,} 节点 · {elapsed} ms"

    def weight(self, m, h, hint):
        if m == hint:
            return 2000000
        b = self.p.b
        s, t = m >> 7, m & 127
        pc, q = b[s], b[t]
        if q:
            return 1000000 + VALUE[q & 7]*32 - VALUE[pc & 7]
        if m == self.killers[h][0]:
            return 900000
        if m == self.killers[h][1]:
            return 899999
        return self.history[pc][t] + (PST[pc][t]-PST[pc][s]) * (-3 if pc & 8 else 3)

    def search(self, d, alpha, beta, h, barrier, ext, null_ok, checked):
        self.nodes += 1
        if (self.nodes & 255) == 0 and (clock() >= self.deadline or self.cancel()):
            raise SearchTimeout
        p = self.p
        if h >= 80:
            return p.evaluate()
        b = p.b
        us = b[91]
        i = self.offset+h
        key = bytes(b)
        self.path[i] = key
        repeats = self.path[barrier:i].count(key) if i-barrier >= 4 else 0
        if h and (self.ply+h >= 200 or repeats >= 2):
            # In Studio checkmate/stalemate takes precedence over both draw rules.
            return 0 if p.legal(first=True) else h-MATE
        alpha = max(alpha,h-MATE)
        beta = min(beta,MATE-h-1)
        if alpha >= beta:
            return alpha
        if checked and d >= 0 and ext < 4:
            ext += 1
            d += 1
        quiet = d <= 0
        principal = beta-alpha > 1
        initial, best, move_best = alpha, -INF, 0
        cache = h and not repeats and self.ply+h+max(0,d)+6 < 200
        entry = self.tt.get(key) if cache else None
        hint = self.root_hint if not h else 0
        if entry:
            depth, flag, value, hint = entry
            if depth >= d and not principal:
                if value > MATE-90:
                    value -= h
                elif value < 90-MATE:
                    value += h
                if not flag or (flag == 1 and value >= beta) or (flag == -1 and value <= alpha):
                    return value
        stand = 0
        scarce = len(p.pos[us]) <= 4
        if not checked:
            if quiet:
                if (scarce or h == 1) and not p.legal(first=True):
                    return h-MATE
                stand = p.evaluate()
                if stand >= beta or d <= -10:
                    return stand
                best = stand
                alpha = max(alpha,stand)
            elif not principal and h and not scarce and abs(beta) < MATE-90 and self.ply+h+d < 198:
                # Reverse futility pruning and a reduced null-move search outside sparse endings.
                baseline = (-p.score if us else p.score)+10
                if d <= 2 and baseline >= beta+225*d:
                    return baseline
                if (null_ok and d >= 3 and baseline >= beta and
                        p.count[us|R]+p.count[us|H]+p.count[us|C] >= 2):
                    b[91] ^= 8
                    try:
                        v = -self.search(d-3-d//5,-beta,1-beta,h+1,i+1,ext,False,False)
                    finally:
                        b[91] ^= 8
                    if beta <= v < MATE-90:
                        return v
        include_checks = quiet and not checked and d == 0 and principal
        if h == 0:
            moves = self.root
        else:
            moves = p.pseudo(quiet and not checked and not include_checks)
        if len(moves) > 1:
            moves.sort(key=lambda m:self.weight(m,h,hint),reverse=True)
        played = 0
        for m in moves:
            s,t = m >> 7, m & 127
            pc, target = b[s], b[t]
            q = p.push(m)
            if p.check(us):
                p.pop(m,q)
                continue
            check = p.check(us^8)
            if quiet and not checked and not check and (
                    not target or (stand+VALUE[target & 7]+240 < alpha < MATE-90)):
                p.pop(m,q)
                continue
            played += 1
            child = d-1
            floor = i+1 if q else barrier
            reduced = 0
            if (d >= 3 and played > 3 and not q and not check and not checked and
                    m != hint and m not in self.killers[h]):
                reduced = 1 + int(h != 0 and d >= 5 and played >= 10) + int(d >= 7 and played >= 21)
            try:
                if played == 1 or quiet:
                    v = -self.search(child,-beta,-alpha,h+1,floor,ext,True,check)
                else:
                    v = -self.search(child-reduced,-alpha-1,-alpha,h+1,floor,ext,True,check)
                    if reduced and v > alpha:
                        v = -self.search(child,-alpha-1,-alpha,h+1,floor,ext,True,check)
                    if alpha < v < beta:
                        v = -self.search(child,-beta,-alpha,h+1,floor,ext,True,check)
            finally:
                p.pop(m,q)
            if v > best:
                best, move_best = v,m
            if v > alpha:
                self.pv[h] = m
                alpha = v
                if alpha >= beta:
                    if not quiet and not q:
                        if self.killers[h][0] != m:
                            self.killers[h] = [m,self.killers[h][0]]
                        old = self.history[pc][t]
                        self.history[pc][t] = old + min(1800,d*d*16)*(16000-old)//16000
                    break
        if not played and (not quiet or checked):
            return h-MATE
        if cache and not quiet and (entry or len(self.tt) < 140000):
            if not entry or entry[0] <= d+2 or initial < best < beta:
                flag = 1 if best >= beta else -1 if best <= initial else 0
                saved = best+h if best > MATE-90 else best-h if best < 90-MATE else best
                self.tt[key] = (d,flag,saved,move_best)
        return best


# ---- Xiangqi Studio 1.3 HTTP & SSE ------------------------------------------
class ApiError(Exception):
    def __init__(self, code, kind):
        self.code, self.kind = code, kind
        super().__init__(f"HTTP {code}")


class StopMatch(Exception):
    pass


NETWORK_ERRORS = (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeDecodeError)
TRANSIENT_ERRORS = (ApiError,) + NETWORK_ERRORS


class Studio:
    def __init__(self, base):
        base = base.strip()
        if base.isdigit():
            base = "127.0.0.1:" + base
        if "://" not in base:
            base = "http://" + base
        u = urlsplit(base)
        if (u.scheme != "http" or u.hostname not in ("localhost","127.0.0.1","::1")
                or not u.port or u.username is not None or u.password is not None
                or u.query or u.fragment or u.path.rstrip("/") not in ("","/api/v1")):
            raise ValueError("请使用 Studio 显示的本机地址，例如 http://127.0.0.1:18722")
        self.host = "::1" if u.hostname == "::1" else "127.0.0.1"
        self.port = u.port

    @staticmethod
    def check_response(response, expected):
        if response.status == expected:
            return
        try:
            kind = json.loads(response.read(4096)).get("error","")
        except (ValueError, AttributeError, http.client.HTTPException):
            kind = ""
        raise ApiError(response.status,kind)

    def request(self, path="state", token=None, data=None):
        # Direct loopback HTTP. No redirects, cookies or proxy environment variables.
        conn = http.client.HTTPConnection(self.host,self.port,timeout=15)
        headers = {"Accept": "application/json"}
        body = None
        if data is not None:
            if not token:
                raise StopMatch("缺少请求令牌")
            headers.update({"Authorization":"Bearer "+token,"Content-Type":"application/json"})
            body = json.dumps(data,ensure_ascii=False,separators=(",",":")).encode("utf-8")
            if len(body) > 1024:
                raise StopMatch("请求过大")
        try:
            conn.request("GET" if body is None else "POST","/api/v1/"+path,body,headers)
            with conn.getresponse() as response:
                self.check_response(response,201 if path=="games" else 200)
                content = response.read()
                if not content:
                    raise OSError("empty response")
                return json.loads(content)
        finally:
            conn.close()

    def events(self, cursor):
        headers = {"Accept":"text/event-stream"}
        if cursor is not None:
            headers["Last-Event-ID"] = str(cursor)
        conn = http.client.HTTPConnection(self.host,self.port,timeout=25)
        try:
            conn.request("GET","/api/v1/events",headers=headers)
            with conn.getresponse() as response:
                self.check_response(response,200)
                parts, event = [], ""
                for raw in response:
                    line = raw.decode("utf-8").rstrip("\r\n")
                    if not line:
                        if parts and event in ("","state"):
                            yield json.loads("\n".join(parts))
                        parts, event = [], ""
                    elif line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        parts.append(line[5:].lstrip())
                if parts and event in ("","state"):
                    yield json.loads("\n".join(parts))
        finally:
            conn.close()


def stamp(s):
    return s["gameId"], s["revision"]


class Feed:
    """Ordered public snapshots. The search thread only checks the newest version."""
    def __init__(self, api):
        self.api = api
        self.q = queue.Queue()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.retired = set()

    def push(self, state, *, restart=False, force=False):
        with self.lock:
            gid, rev = stamp(state)
            if gid in self.retired:
                return
            if self.latest is not None:
                old, last = self.latest
                if old == gid and (rev < last or (rev == last and not force)):
                    return
                if old != gid:
                    if rev <= last and not restart:
                        return
                    self.retired.add(old)
            self.latest = (gid,rev)
            self.q.put(state)

    def watch(self):
        delay, warn = 0.45, True
        while not self.stop.is_set():
            try:
                snap = self.api.request()
                if "ready" not in snap or "players" not in snap:
                    raise StopMatch("需要支持插件入座的 Xiangqi Studio 1.3 接口")
                old = self.latest
                cursor = None
                if old and 1 < snap["revision"]-old[1] <= 256:
                    # A disconnect can span a terminal event and the opening of a new game.
                    cursor = old[1]
                else:
                    self.push(snap,restart=True)
                warn, delay = True, 0.45
                for frame in self.api.events(cursor):
                    if self.stop.is_set():
                        return
                    self.push(frame)
            except ApiError as e:
                if e.code == 503:
                    # If the SSE limit is reached, fresh read-only snapshots remain useful.
                    try:
                        self.push(self.api.request(),restart=True)
                    except TRANSIENT_ERRORS:
                        pass
                elif e.kind == "invalid_event_id":
                    self.push(snap,restart=True)
                else:
                    self.q.put(StopMatch(f"取局面失败，HTTP {e.code}。请核对 Studio 地址和版本"))
                    return
            except NETWORK_ERRORS:
                if warn:
                    say("等待 Studio 连接，请检查端口",self.api.port,"，将自动重试…")
                    warn = False
                delay = min(4,delay*1.7)
            except Exception as e:
                self.q.put(e if isinstance(e,StopMatch) else StopMatch("无法读取 Studio 快照，请核对接口版本"))
                return
            self.stop.wait(delay)

    def start(self):
        threading.Thread(target=self.watch,name="Studio-SSE",daemon=True).start()


class Match:
    def __init__(self, args, join_token, admin_token, log):
        self.args = args
        self.api = Studio(args.base)
        self.feed = Feed(self.api)
        self.credential, self.admin = join_token, admin_token
        self.log = log
        self.score = Counter()
        self.completed = set()
        self.opponent = None
        self.game = self.last_log = None
        self.side = args.role
        self.review = set()
        self.engine = Engine()
        self.accepted = False

    def summary(self):
        return f"{self.args.name} {self.score['W']} : {self.score['L']} {self.opponent or '对手'}  ·  和 {self.score['D']} 局"

    def reset(self, s):
        if self.accepted and self.game not in self.completed:
            say("上局未收到终局裁决，按中止处理，不计分。")
        self.side = self.args.role
        if self.args.swap and len(self.completed)%2:
            self.side = OPPOSITE[self.side]
        self.game = s["gameId"]
        self.join_key = str(uuid.uuid4())
        self.move_token = None
        self.accepted = self.waiting = self.conflict = False
        self.advance = False
        self.sent = set()
        self.hist = {}
        self.positions = set()
        self.engine.tt.clear()
        self.auth_retries = 0

    def trace(self, s):
        if self.last_log == stamp(s):
            return
        self.last_log = stamp(s)
        if self.log:
            # Only public State fields. Neither the admission request nor the join response is persisted.
            public = {k:s[k] for k in (
                "version","gameId","revision","ply","mode","turn","status","winner","drawReason",
                "lastMove","board","legalMoves","strategy","event","stats","players","headToHead",
                "advantage","ready") if k in s}
            try:
                print(json.dumps(public,ensure_ascii=False,separators=(",",":")),file=self.log,flush=True)
            except OSError:
                say("记录文件无法写入，本次继续对弈。")
                self.log = None
        if self.args.role == "watch":
            mv = iccs(encode(s["lastMove"])) if s.get("lastMove") else "-"
            say(f'{s["gameId"][:8]} #{s["ply"]}  {s["event"]["type"]}  {mv}  {s["status"]}')

    def join(self, s):
        reply = self.api.request("players/join",self.credential,dict(
            gameId=self.game,side=self.side,name=self.args.name,joinKey=self.join_key))
        active = reply["state"]
        if (reply["side"] != self.side or active["gameId"] != self.game or not reply["moveToken"]
                or (active.get("players") or {}).get(self.side) != self.args.name):
            raise StopMatch("入座回执与申请的棋局、名称或执色不符")
        self.move_token = reply["moveToken"]
        say(f"第 {len(self.completed)+1} 局 · {self.args.name} 已入座 · {COLOR[self.side]}")
        self.feed.push(active,force=True)

    def same_turn(self, s):
        names = s.get("players") or {}
        return (s["mode"] == "plugin" and s["status"] in ACTIVE and s["ready"] is True
                and s["turn"] == self.side and names.get(self.side) == self.args.name
                and names.get(OPPOSITE[self.side]) == self.opponent and bool(self.opponent))

    def history(self, key, ply):
        if self.hist and ply < max(self.hist):
            self.hist = {i:k for i,k in self.hist.items() if i<ply}
        self.hist[ply] = key
        start = ply
        while start-1 in self.hist:
            start -= 1
        return [self.hist[i] for i in range(start,ply)]

    def delayed(self, s, seconds):
        end = clock()+seconds
        while self.feed.latest == stamp(s):
            left = end-clock()
            if left <= 0:
                return True
            time.sleep(min(left,0.05))
        return False

    def move(self,s,p,key,past):
        rev = s["revision"]
        if rev in self.sent or not s["legalMoves"]:
            return
        allowed = {encode(m) for m in s["legalMoves"]}
        hint = next((encode(a["move"]) for a in s.get("strategy",{}).get("suggestions",[])
                     if encode(a["move"]) in allowed),0)
        if self.args.policy == "random":
            best, desc = random.choice(sorted(allowed)), "随机策略"
        elif self.args.policy == "suggested":
            best, desc = hint or min(allowed), "宿主建议"
        else:
            best, desc = self.engine.choose(
                p,allowed,past,s["ply"],self.args.ms,not self.args.no_book and key not in self.review,
                cancel=lambda:self.feed.latest != (self.game,rev),preferred=hint)
        if best not in allowed or not self.delayed(s,self.args.delay):
            return
        fresh = self.api.request()
        if stamp(fresh) != stamp(s):
            self.feed.push(fresh,restart=True)
            return
        if (self.feed.latest != stamp(s) or not self.same_turn(fresh) or fresh["board"]!=s["board"]
                or best not in {encode(m) for m in fresh["legalMoves"]}):
            return
        ack = self.api.request("moves",self.move_token,dict(revision=rev,**decode(best)))
        self.sent.add(rev)
        self.auth_retries = 0
        say(f'第 {s["ply"]+1} 手 · {COLOR[self.side]} {iccs(best)} · {desc}')
        self.feed.push(ack)

    def result(self,s):
        if self.game in self.completed:
            return
        players = s.get("players") or {}
        if (not self.accepted or players.get(self.side)!=self.args.name or
                players.get(OPPOSITE[self.side])!=self.opponent):
            say("已结束的非参赛对局未计分，等待 Studio 开新局。")
            return
        if s["status"]=="draw":
            result = "D"
        elif s.get("winner") in SIDES:
            result = "W" if s["winner"] == self.side else "L"
        else:
            raise StopMatch("终局缺少胜方，停止计分。")
        self.completed.add(self.game)
        self.score[result] += 1
        if result!="W":
            self.review.update(self.positions)
        outcome = {"W":"胜","D":"和","L":"负"}[result]
        rule = {"checkmate":"将死","stalemate":"困毙","draw":"和棋"}[s["status"]]
        say(f'第 {len(self.completed)} 局 · {outcome} · {rule} · {s["ply"]} 手')
        say(self.summary())
        if self.args.single:
            self.done = True
        elif max(self.score["W"],self.score["L"]) >= 2:
            self.done = True
            say("系列赛胜者", self.args.name if self.score["W"]>=2 else self.opponent)
        elif not self.args.replay_draws and len(self.completed)>=3:
            self.done = True
            say("三局结束，双方均未取得两胜。")
        else:
            self.advance = bool(self.admin)
            if not self.advance:
                say("等待 Studio 开新局，届时会自动重新入座。")

    def next_game(self,s):
        if not self.delayed(s,1.25):
            return
        fresh = self.api.request()
        if stamp(s) != stamp(fresh):
            self.feed.push(fresh,restart=True)
            return
        if (fresh["mode"]=="plugin" and fresh["status"] in TERMINAL and not self.done
                and self.game in self.completed and self.feed.latest == stamp(fresh)):
            ack = self.api.request("games",self.admin,{"revision":fresh["revision"]})
            self.advance = False
            self.feed.push(ack)

    def handle(self,s):
        self.action = "read"
        if s["mode"] != "plugin":
            if not getattr(self,"wrong_mode",False):
                say("请在 Studio 选择「插件对弈 · 观战」。")
            self.wrong_mode = True
            return
        self.wrong_mode = False
        self.trace(s)
        if self.game != s["gameId"]:
            self.reset(s)
        if self.args.role == "watch":
            if s["status"] in TERMINAL and self.game not in self.completed:
                self.completed.add(self.game)
                say("终局",s.get("winner") or "和棋",s.get("headToHead"))
                self.done = not self.args.follow
            return
        if s["status"] in TERMINAL:
            self.result(s)
            if self.advance and not self.done and self.feed.latest==stamp(s):
                self.action = "advance"
                self.next_game(s)
            return
        if s["status"] not in ACTIVE or self.game in self.completed:
            return
        p = Board.snapshot(s)
        key = bytes(p.b)
        past = self.history(key,s["ply"])
        if self.feed.latest != stamp(s) or self.conflict:
            return
        players = s.get("players") or {}
        rival = players.get(OPPOSITE[self.side])
        if self.opponent and rival and self.opponent!=rival:
            say("对手名称变化，暂停本局，等待原对手",self.opponent)
            return
        if self.move_token is None:
            self.action = "join"
            self.join(s)
            return
        if not s["ready"] or not rival:
            if not self.waiting:
                say("等待另一方入座…")
                self.waiting = True
            return
        if players.get(self.side)!=self.args.name:
            say("席位名称不符，暂停提交。")
            return
        self.opponent = rival
        if not self.accepted:
            say(f"{self.args.name} vs {rival} · 双方就绪")
            self.accepted = True
        if self.same_turn(s):
            if s["ply"] < 16:
                self.positions.add(key)
            self.action = "play"
            self.move(s,p,key,past)

    def resync(self,force=False):
        while not self.done:
            try:
                self.feed.push(self.api.request(),restart=True,force=force)
                return
            except TRANSIENT_ERRORS:
                time.sleep(0.75)

    def recover(self,s,error):
        if error.code == 503 or error.code >= 500:
            time.sleep(.7)
            self.resync(force=True)
            return
        if self.action == "advance":
            self.admin, self.advance = None,False
            say("自动开局未成功，已切换为手动开局。")
            self.resync()
            return
        if error.code in (401,403):
            if self.action=="join":
                raise StopMatch("入座失败，请检查插件入座令牌，Studio 重启后需重新复制。")
            self.auth_retries += 1
            if self.auth_retries>2 and self.feed.latest==stamp(s):
                raise StopMatch("当前席位的落子令牌无效，请检查本局。")
            self.move_token = None
            self.resync(force=True)
            return
        if error.kind in ("seat_taken","already_joined"):
            if not self.completed:
                raise StopMatch(f"{COLOR[self.side]}席位已占用，请选另一方或开新局。")
            self.conflict = True
            say("席位冲突，请确认双方换色设置并在 Studio 重开，本场比分保留。")
            return
        if error.kind=="invalid_players":
            raise StopMatch("登记名称无效，双方不能同名。")
        if error.code==409 or error.kind=="illegal_move":
            if self.action=="play":
                self.sent.add(s["revision"])
            say("局面变化或该步被拒绝，正在重新同步。")
            self.resync()
            return
        raise StopMatch(f"请求失败，HTTP {error.code}。请检查 Studio 接口版本。")

    def run(self):
        self.done = False
        self.feed.start()
        try:
            while not self.done:
                try:
                    item = self.feed.q.get(timeout=.5)
                except queue.Empty:
                    continue
                if isinstance(item,Exception):
                    raise item
                try:
                    self.handle(item)
                except ApiError as e:
                    self.recover(item,e)
                except NETWORK_ERRORS:
                    say("请求中断，核对最新局面后恢复。")
                    time.sleep(.45)
                    self.resync(force=True)
        finally:
            self.feed.stop.set()
            self.move_token = self.credential = self.join_key = self.admin = None



def perft(p,depth):
    if depth==1:
        return len(p.legal())
    total = 0
    for m in p.legal():
        q = p.push(m)
        total += perft(p,depth-1)
        p.pop(m,q)
    return total


def self_test():
    def require(ok, label):
        if not ok:
            raise StopMatch("自检失败 · "+label)
    p = Board.fen()
    initial = bytes(p.b)
    for depth,n in enumerate((44,1920,79666),1):
        value = perft(p,depth)
        require(n==value and initial==bytes(p.b) and p.score==0,"走法与撤销")
        say("perft",depth,value)
    for sequence in OPENINGS:
        for mirrored in (False,True):
            p = Board.fen()
            for step in sequence.split():
                m = parse(step,mirrored)
                require(m in p.legal() and encode(decode(m))==m,"开局库 "+step)
                p.push(m)
    say("开局库",len(BOOK),"个局面")
    eng = Engine()
    for fen,side in (("4k4/R8/1R7/9/4P4/9/9/9/9/4K4",0),("4k4/9/9/9/9/4p4/9/1r7/r8/4K4",8)):
        p = Board.fen(fen,side)
        for ply in (0,199):
            m,desc = eng.choose(p,p.legal(),[],ply,1000,False)
            q = p.push(m)
            require(p.check(side^8) and not p.legal(),"将死优先")
            p.pop(m,q)
        say("红方" if side==0 else "黑方","一步将死",iccs(m))
    p = Board.fen()
    require(parse("h2h9") in p.legal() and parse("h2h7") not in p.legal(),"炮架")
    require(parse("e5f5") not in Board.fen("4k4/9/9/9/4R4/9/9/9/9/4K4").legal(),"将帅照面")
    m,desc = eng.choose(p,p.legal(),[],0,600,False)
    require(m in p.legal() and "0 层" not in desc[:3],"限时搜索")
    say("试算",iccs(m),desc)
    say("PASS · 离线自检通过")


def token(env,prompt):
    value = os.environ.get(env,"").strip()
    if not value:
        if sys.stdin.isatty():
            value = getpass.getpass(prompt).strip()
        else:
            value = input(prompt).strip()
    if value.lower().startswith("bearer "):
        value = value[7:].strip()
    if not value or not value.isascii() or any(not 33<=ord(c)<=126 for c in value):
        raise StopMatch("令牌为空或含有无效字符。")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("role",nargs="?",choices=("red","black","watch"),help="执红、执黑或只观战")
    parser.add_argument("--base",default=BASE,help="Studio 本机地址，也可只写端口")
    parser.add_argument("--name",default=NAME,help="默认登记名 GPT 6.3 Astra")
    parser.add_argument("--policy",choices=("astra","suggested","random"),default="astra",help="默认用内置搜索，另两种用于复现示例")
    parser.add_argument("--delay",type=float,default=.4,help="计算后额外等待秒数，默认 0.4")
    parser.add_argument("--ms",type=int,default=5000,help="每步搜索毫秒数，默认 5000")
    parser.add_argument("--no-book",action="store_true",help="禁用内置开局库")
    parser.add_argument("--record",metavar="FILE",help="按行追加公开快照，NDJSON 格式")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--follow",action="store_true",help="参赛时续局至系列赛结束，观战时持续监听")
    group.add_argument("--single",action="store_true",help="只参加一局")
    parser.add_argument("--swap",action="store_true",help="每局结束后交换红黑，请和对手同步设置")
    parser.add_argument("--replay-draws",action="store_true",help="和棋重赛，直到一方取得两胜")
    parser.add_argument("--auto-next",action="store_true",help="由本程序在终局后开启必要的下一局，需管理令牌")
    parser.add_argument("--self-test",action="store_true",help="离线校验棋规和搜索，不连接 Studio")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not 100<=args.ms<=120000 or not 0<=args.delay<=60:
        parser.error("--ms 范围为 100 到 120000，--delay 范围为 0 到 60")
    if not args.role:
        say("GPT 6.3 Astra · 中国象棋 · 三局两胜")
        options = {"1":"red","2":"black","3":"watch","r":"red","b":"black","w":"watch",
                   "红":"red","黑":"black","红方":"red","黑方":"black","观战":"watch",
                   "red":"red","black":"black","watch":"watch"}
        while not args.role:
            args.role = options.get(input("请选择  1 红方（先手）  2 黑方（后手）  3 观战  > ").strip().lower())
    if (args.single or args.role=="watch") and (args.auto_next or args.swap or args.replay_draws):
        parser.error("单局或观战模式不能指定系列赛选项")
    Studio(args.base)
    join_token = admin_token = None
    if args.role!="watch":
        args.name = args.name.strip()
        if not 1<=len(args.name)<=24 or not args.name.isprintable():
            parser.error("名称须为 1 到 24 个可打印字符")
        say(args.name,"·",COLOR[args.role],"·","单局" if args.single else "三局两胜",
            "·",args.policy,"·",f"{args.ms} ms/步")
        if not args.single:
            say("逐局换色" if args.swap else "固定执色","·","和棋重赛" if args.replay_draws else "和棋计入三局",
                "·","自动开下一局" if args.auto_next else "局间请在 Studio 点「新局」")
        join_token = token("XIANGQI_JOIN_TOKEN","粘贴插件入座令牌并回车 > ")
        if args.auto_next:
            admin_token = token("XIANGQI_ORGANIZER_TOKEN","粘贴新局管理令牌并回车 > ")
            if join_token==admin_token:
                raise StopMatch("入座令牌与管理令牌必须不同。")
    destination = open(args.record,"a",encoding="utf-8") if args.record else nullcontext()
    with destination as log:
        Match(args,join_token,admin_token,log).run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("\n已停止。")
    except EOFError:
        sys.exit("缺少输入，请在终端运行或设置 XIANGQI_JOIN_TOKEN。")
    except (StopMatch, OSError, ValueError) as e:
        sys.exit(str(e))
    except (KeyError, TypeError, IndexError):
        sys.exit("收到的字段与 Studio 1.3 快照不一致，请核对接口版本。")

