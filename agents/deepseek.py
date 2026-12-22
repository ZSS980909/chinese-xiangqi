#!/usr/bin/env python3
"""
DeepSeek Xiangqi Engine — 为中国象棋而战。

用法:
    python3 deepseek_arena.py red   --name DeepSeek --time 2.0
    python3 deepseek_arena.py black --name DeepSeek --time 2.0
    python3 deepseek_arena.py watch --record matches.ndjson --follow

环境变量:
    XIANGQI_JOIN_TOKEN   插件入座令牌（未设置时会提示输入）
"""
import argparse
import getpass
import json
import os
import random
import sys
import time
import uuid
from contextlib import nullcontext
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# ============================================================
# 常量
# ============================================================
GENERAL, ADVISOR, ELEPHANT, HORSE, ROOK, CANNON, SOLDIER = 1, 2, 3, 4, 5, 6, 7
RED, BLACK = 1, -1

PIECE_VALUE = {
    GENERAL: 10000, ADVISOR: 200, ELEPHANT: 200,
    HORSE: 400, ROOK: 900, CANNON: 450, SOLDIER: 100,
}

KIND_MAP = {
    'general': GENERAL, 'advisor': ADVISOR, 'elephant': ELEPHANT,
    'horse': HORSE, 'rook': ROOK, 'cannon': CANNON, 'soldier': SOLDIER,
}

# 马走法: (dr, dc, 蹩马腿相对偏移 br, bc)
HORSE_LEGS = [
    (-2, -1, -1, 0), (-2, 1, -1, 0),
    (2, -1, 1, 0),  (2, 1, 1, 0),
    (-1, -2, 0, -1), (-1, 2, 0, -1),
    (1, -2, 0, 1),  (1, 2, 0, 1),
]
# 反向: 从将的位置看马的位置 (dr, dc) 以及马腿相对马的偏移 (lr, lc)
HORSE_ATTACKS = [
    (-2, -1, 1, 0), (-2, 1, 1, 0),
    (2, -1, -1, 0), (2, 1, -1, 0),
    (-1, -2, 0, 1), (-1, 2, 0, -1),
    (1, -2, 0, 1),  (1, 2, 0, -1),
]


def position_bonus(piece, idx):
    """位置加成（按己方底线起算的 fwd 与中心度 cc 计分）。"""
    kind = abs(piece)
    r, c = idx // 9, idx % 9
    if piece > 0:      # 红方：底线在 row 9
        fwd = 9 - r
        cc = 8 - c
    else:              # 黑方：底线在 row 0
        fwd = r
        cc = c
    if kind == SOLDIER:
        if fwd >= 5:   # 过河兵
            return 30 + (fwd - 5) * 20
        return 0
    if kind == HORSE:
        return 25 if 2 <= fwd <= 6 and 2 <= cc <= 6 else 0
    if kind == CANNON:
        return 20 if 2 <= cc <= 6 and 1 <= fwd <= 7 else 0
    if kind == ROOK:
        return 15 if 1 <= cc <= 7 else 0
    return 0


def encode_move(frm, to):
    return frm * 90 + to


# ============================================================
# 走法生成
# ============================================================
def gen_pseudo_moves(board, side):
    """生成伪合法走法（不检查将军），返回编码列表。"""
    moves = []
    is_red = side > 0
    for idx in range(90):
        p = board[idx]
        if p == 0 or (p > 0) != is_red:
            continue
        kind = abs(p)
        r, c = idx // 9, idx % 9

        if kind == GENERAL:
            rmin, rmax = (7, 9) if is_red else (0, 2)
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if rmin <= nr <= rmax and 3 <= nc <= 5:
                    ni = nr * 9 + nc
                    tp = board[ni]
                    if tp == 0 or (tp > 0) != is_red:
                        moves.append(encode_move(idx, ni))

        elif kind == ADVISOR:
            rmin, rmax = (7, 9) if is_red else (0, 2)
            for dr, dc in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
                nr, nc = r + dr, c + dc
                if rmin <= nr <= rmax and 3 <= nc <= 5:
                    ni = nr * 9 + nc
                    tp = board[ni]
                    if tp == 0 or (tp > 0) != is_red:
                        moves.append(encode_move(idx, ni))

        elif kind == ELEPHANT:
            rmin, rmax = (5, 9) if is_red else (0, 4)
            for dr, dc in ((-2, -2), (-2, 2), (2, -2), (2, 2)):
                nr, nc = r + dr, c + dc
                if rmin <= nr <= rmax and 0 <= nc <= 8:
                    if board[(r + dr // 2) * 9 + (c + dc // 2)] != 0:
                        continue  # 塞象眼
                    ni = nr * 9 + nc
                    tp = board[ni]
                    if tp == 0 or (tp > 0) != is_red:
                        moves.append(encode_move(idx, ni))

        elif kind == HORSE:
            for dr, dc, br, bc in HORSE_LEGS:
                nr, nc = r + dr, c + dc
                if 0 <= nr <= 9 and 0 <= nc <= 8:
                    if board[(r + br) * 9 + (c + bc)] != 0:
                        continue  # 蹩马腿
                    ni = nr * 9 + nc
                    tp = board[ni]
                    if tp == 0 or (tp > 0) != is_red:
                        moves.append(encode_move(idx, ni))

        elif kind == ROOK:
            for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nr, nc = r + dr, c + dc
                while 0 <= nr <= 9 and 0 <= nc <= 8:
                    ni = nr * 9 + nc
                    tp = board[ni]
                    if tp == 0:
                        moves.append(encode_move(idx, ni))
                    else:
                        if (tp > 0) != is_red:
                            moves.append(encode_move(idx, ni))
                        break
                    nr += dr
                    nc += dc

        elif kind == CANNON:
            for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nr, nc = r + dr, c + dc
                jumped = False
                while 0 <= nr <= 9 and 0 <= nc <= 8:
                    ni = nr * 9 + nc
                    tp = board[ni]
                    if not jumped:
                        if tp == 0:
                            moves.append(encode_move(idx, ni))
                        else:
                            jumped = True
                    else:
                        if tp != 0:
                            if (tp > 0) != is_red:
                                moves.append(encode_move(idx, ni))
                            break
                    nr += dr
                    nc += dc

        elif kind == SOLDIER:
            fwd = -1 if is_red else 1
            nr = r + fwd
            if 0 <= nr <= 9:
                ni = nr * 9 + c
                tp = board[ni]
                if tp == 0 or (tp > 0) != is_red:
                    moves.append(encode_move(idx, ni))
            crossed = (r <= 4) if is_red else (r >= 5)
            if crossed:
                for dc in (-1, 1):
                    nc = c + dc
                    if 0 <= nc <= 8:
                        ni = r * 9 + nc
                        tp = board[ni]
                        if tp == 0 or (tp > 0) != is_red:
                            moves.append(encode_move(idx, ni))
    return moves


# ============================================================
# 将军检查
# ============================================================
def in_check(board, side):
    """side 方的将是否被将军。"""
    target = GENERAL if side > 0 else -GENERAL
    try:
        general_idx = board.index(target)
    except ValueError:
        return True
    gr, gc = general_idx // 9, general_idx % 9
    enemy_is_red = side < 0

    for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nr, nc = gr + dr, gc + dc
        first = 0
        while 0 <= nr <= 9 and 0 <= nc <= 8:
            p = board[nr * 9 + nc]
            if p != 0:
                if first == 0:
                    first = p
                    if (p > 0) == enemy_is_red:
                        k = abs(p)
                        if k == ROOK or k == GENERAL:
                            return True
                        if k == SOLDIER:
                            if enemy_is_red:
                                if nr == gr + 1 and nc == gc:
                                    return True
                                if nr == gr and abs(nc - gc) == 1 and nr <= 4:
                                    return True
                            else:
                                if nr == gr - 1 and nc == gc:
                                    return True
                                if nr == gr and abs(nc - gc) == 1 and nr >= 5:
                                    return True
                else:
                    if (p > 0) == enemy_is_red and abs(p) == CANNON:
                        return True
                    break
            nr += dr
            nc += dc

    for dr, dc, lr, lc in HORSE_ATTACKS:
        nr, nc = gr + dr, gc + dc
        if 0 <= nr <= 9 and 0 <= nc <= 8:
            p = board[nr * 9 + nc]
            if p != 0 and (p > 0) == enemy_is_red and abs(p) == HORSE:
                if board[(nr + lr) * 9 + (nc + lc)] == 0:
                    return True
    return False


def gen_legal_moves(board, side):
    """生成完全合法走法。"""
    legal = []
    for m in gen_pseudo_moves(board, side):
        frm, to = m // 90, m % 90
        moving = board[frm]
        captured = board[to]
        board[to] = moving
        board[frm] = 0
        ok = not in_check(board, side)
        board[frm] = moving
        board[to] = captured
        if ok:
            legal.append(m)
    return legal


# ============================================================
# 评估
# ============================================================
def evaluate(board, side):
    score = 0
    red_adv = red_ele = black_adv = black_ele = 0
    for idx in range(90):
        p = board[idx]
        if p == 0:
            continue
        val = PIECE_VALUE[abs(p)] + position_bonus(p, idx)
        if p > 0:
            score += val
            k = abs(p)
            if k == ADVISOR:
                red_adv += 1
            elif k == ELEPHANT:
                red_ele += 1
        else:
            score -= val
            k = abs(p)
            if k == ADVISOR:
                black_adv += 1
            elif k == ELEPHANT:
                black_ele += 1
    # 士象完整加分
    if red_adv == 2:
        score += 15
    if red_ele == 2:
        score += 15
    if black_adv == 2:
        score -= 15
    if black_ele == 2:
        score -= 15
    return score if side > 0 else -score


# ============================================================
# Zobrist
# ============================================================
_rng = random.Random(20240101)
ZOBRIST = {}
for _p in (1, 2, 3, 4, 5, 6, 7, -1, -2, -3, -4, -5, -6, -7):
    for _i in range(90):
        ZOBRIST[(_p, _i)] = _rng.getrandbits(64)
ZOBRIST_SIDE = _rng.getrandbits(64)


def board_hash(board, side):
    h = 0
    for idx in range(90):
        p = board[idx]
        if p != 0:
            h ^= ZOBRIST[(p, idx)]
    if side < 0:
        h ^= ZOBRIST_SIDE
    return h


# ============================================================
# 搜索
# ============================================================
INF = 1_000_000
MATE_SCORE = 900_000


class Searcher:
    def __init__(self, board, side, time_limit=2.0):
        self.board = board[:]
        self.side = side
        self.time_limit = time_limit
        self.start = 0.0
        self.tt = {}
        self.history = {}
        self.nodes = 0

    def search(self, max_depth=16):
        self.start = time.time()
        best_move = None
        best_score = -INF
        for depth in range(1, max_depth + 1):
            if time.time() - self.start > self.time_limit:
                break
            score, move = self._root(depth)
            if move is not None:
                best_move = move
                best_score = score
            if time.time() - self.start > self.time_limit:
                break
            if best_move is not None and abs(best_score) > MATE_SCORE - 10000:
                break
        return best_move, best_score

    def _root(self, depth):
        best = None
        best_score = -INF
        alpha, beta = -INF, INF
        moves = gen_legal_moves(self.board, self.side)
        if not moves:
            return (-MATE_SCORE + 1 if in_check(self.board, self.side) else 0), None
        h = board_hash(self.board, self.side)
        entry = self.tt.get(h)
        tt_move = entry[3] if entry else None
        moves = self._order_moves(moves, tt_move, self.side)
        for m in moves:
            if time.time() - self.start > self.time_limit:
                break
            frm, to = m // 90, m % 90
            moving = self.board[frm]
            captured = self.board[to]
            self.board[to] = moving
            self.board[frm] = 0
            score = -self._alphabeta(depth - 1, -beta, -alpha, -self.side, 1)
            self.board[frm] = moving
            self.board[to] = captured
            if score > best_score:
                best_score = score
                best = m
            if score > alpha:
                alpha = score
        return best_score, best

    def _alphabeta(self, depth, alpha, beta, side, ply):
        self.nodes += 1
        if (self.nodes & 1023) == 0 and time.time() - self.start > self.time_limit:
            return evaluate(self.board, side)
        if depth <= 0:
            return self._quiescence(alpha, beta, side, ply)

        h = board_hash(self.board, side)
        entry = self.tt.get(h)
        tt_move = None
        if entry is not None:
            tt_depth, tt_score, tt_flag, tt_move = entry
            if tt_depth >= depth:
                if tt_flag == 0:
                    return tt_score
                if tt_flag == 1 and tt_score >= beta:
                    return tt_score
                if tt_flag == 2 and tt_score <= alpha:
                    return tt_score

        moves = gen_legal_moves(self.board, side)
        if not moves:
            return (-MATE_SCORE + ply) if in_check(self.board, side) else 0

        moves = self._order_moves(moves, tt_move, side)
        best_score = -INF
        best_move = moves[0]
        orig_alpha = alpha

        for m in moves:
            frm, to = m // 90, m % 90
            moving = self.board[frm]
            captured = self.board[to]
            self.board[to] = moving
            self.board[frm] = 0
            score = -self._alphabeta(depth - 1, -beta, -alpha, -side, ply + 1)
            self.board[frm] = moving
            self.board[to] = captured

            if score > best_score:
                best_score = score
                best_move = m
            if score > alpha:
                alpha = score
            if alpha >= beta:
                self.history[(side, frm, to)] = (
                        self.history.get((side, frm, to), 0) + depth * depth
                )
                break

        if best_score <= orig_alpha:
            flag = 2
        elif best_score >= beta:
            flag = 1
        else:
            flag = 0
        self.tt[h] = (depth, best_score, flag, best_move)
        return best_score

    def _quiescence(self, alpha, beta, side, ply):
        if (self.nodes & 1023) == 0 and time.time() - self.start > self.time_limit:
            return evaluate(self.board, side)
        stand_pat = evaluate(self.board, side)
        if stand_pat >= beta:
            return beta
        if stand_pat > alpha:
            alpha = stand_pat

        pseudo = gen_pseudo_moves(self.board, side)
        captures = []
        for m in pseudo:
            to = m % 90
            if self.board[to] == 0:
                continue
            frm = m // 90
            moving = self.board[frm]
            captured = self.board[to]
            self.board[to] = moving
            self.board[frm] = 0
            if not in_check(self.board, side):
                captures.append(m)
            self.board[frm] = moving
            self.board[to] = captured

        captures.sort(key=lambda m: -PIECE_VALUE[abs(self.board[m % 90])])

        for m in captures:
            frm, to = m // 90, m % 90
            moving = self.board[frm]
            captured = self.board[to]
            self.board[to] = moving
            self.board[frm] = 0
            score = -self._quiescence(-beta, -alpha, -side, ply + 1)
            self.board[frm] = moving
            self.board[to] = captured
            if score >= beta:
                return beta
            if score > alpha:
                alpha = score
        return alpha

    def _order_moves(self, moves, tt_move, side):
        def key(m):
            if m == tt_move:
                return -10_000_000
            frm, to = m // 90, m % 90
            captured = self.board[to]
            if captured != 0:
                return -PIECE_VALUE[abs(captured)] * 10 + PIECE_VALUE[abs(self.board[frm])]
            return -self.history.get((side, frm, to), 0)
        return sorted(moves, key=key)


# ============================================================
# 快照 <-> 内部棋盘
# ============================================================
def decode_board(api_board):
    board = [0] * 90
    for r in range(10):
        for c in range(9):
            cell = api_board[r][c]
            if cell is None:
                continue
            kind = KIND_MAP[cell["kind"]]
            board[r * 9 + c] = kind if cell["side"] == "red" else -kind
    return board


def move_from_api(mv):
    fc, fr = mv["from"]
    tc, tr = mv["to"]
    return (fr * 9 + fc) * 90 + (tr * 9 + tc)


def move_to_api(m):
    frm, to = m // 90, m % 90
    return {"from": [frm % 9, frm // 9], "to": [to % 9, to // 9]}


def choose_move(api_board, turn, legal_moves, time_limit=2.0):
    """从服务端快照选择一步棋。保证返回的走法一定在 legal_moves 内。"""
    if not legal_moves:
        return None
    board = decode_board(api_board)
    side = RED if turn == "red" else BLACK
    legal_set = set(move_from_api(mv) for mv in legal_moves)

    # 搜索引擎
    if time_limit > 0:
        searcher = Searcher(board, side, time_limit)
        move, score = searcher.search(max_depth=16)
        if move is not None and move in legal_set:
            return move_to_api(move)

    # 回退：优先吃子价值高的，其次第一个合法走法
    best_val = -INF
    best_mv = legal_moves[0]
    for mv in legal_moves:
        m = move_from_api(mv)
        to = m % 90
        captured = board[to]
        if captured != 0:
            val = PIECE_VALUE[abs(captured)] * 10 - PIECE_VALUE[abs(board[m // 90])]
            if val > best_val:
                best_val = val
                best_mv = mv
    return best_mv


# ============================================================
# 协议客户端
# ============================================================
TERMINAL = {"checkmate", "stalemate", "draw"}


def read_state(base):
    with urlopen(base + "/api/v1/state", timeout=15) as response:
        return json.load(response)


def states(base, revision):
    headers = {"Accept": "text/event-stream"}
    if revision is not None:
        headers["Last-Event-ID"] = str(revision)
    with urlopen(Request(base + "/api/v1/events", headers=headers), timeout=25) as stream:
        for line in stream:
            if line.startswith(b"data: "):
                yield json.loads(line[6:])


def submit_move(base, token, state, move):
    body = json.dumps({"revision": state["revision"], **move}).encode()
    request = Request(
        base + "/api/v1/moves",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        )
    with urlopen(request, timeout=15) as response:
        json.load(response)


def join_game(base, role, credential, state, name, join_key):
    body = json.dumps({
        "gameId": state["gameId"],
        "side": role,
        "name": name,
        "joinKey": join_key,
    }).encode()
    request = Request(
        base + "/api/v1/players/join",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {credential}",
        },
        )
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        detail = json.load(error)["error"]
        if detail in ("stale_game", "wrong_mode"):
            return None
        raise SystemExit(f"Could not join as {role} ({error.code}): {detail}") from error


def run(args, credential, log):
    base = args.base.rstrip("/")
    revision = None
    game_id = None
    registered_game = None
    move_token = None
    join_key = str(uuid.uuid4())
    print("=" * 60, flush=True)
    print("  DeepSeek Xiangqi Engine — 为中国象棋而战", flush=True)
    print(f"  role={args.role}  name={args.name}  time={args.time}s", flush=True)
    print("=" * 60, flush=True)

    while True:
        try:
            current = read_state(base)
            if revision is not None and current["revision"] <= revision and current["gameId"] != game_id:
                revision = None
            cursor = revision if args.role == "watch" else None
            for state in states(base, cursor):
                new_revision = state["revision"]
                if revision is not None and new_revision not in (revision, revision + 1):
                    print(f"Resynced from revision {revision} to {new_revision}", flush=True)
                revision, game_id = new_revision, state["gameId"]
                if state["mode"] != "plugin":
                    continue
                if log is not None:
                    print(json.dumps(state, ensure_ascii=False), file=log, flush=True)
                event = state["event"]
                print(
                    f'{game_id[:8]} #{state["ply"]}  {event["type"]}  '
                    f'{event["side"] or "-"}  {state["lastMove"]}  {state["status"]}',
                    flush=True,
                )
                if state["status"] in TERMINAL:
                    print(
                        f'Winner: {state["winner"] or "-"}  Results: {state["stats"]}',
                        flush=True,
                    )
                    if not args.follow:
                        return
                    continue
                if args.role == "watch":
                    continue
                if registered_game != game_id:
                    joined = join_game(base, args.role, credential, state, args.name, join_key)
                    if joined is None:
                        continue
                    registered_game = game_id
                    move_token = joined["moveToken"]
                    state = joined["state"]
                    print(f"Joined as {joined['side']}: {args.name}", flush=True)
                if not state["ready"] or state["turn"] != args.role:
                    continue
                # 选走法
                if args.policy == "random":
                    move = random.choice(state["legalMoves"])
                else:
                    move = choose_move(
                        state["board"], state["turn"], state["legalMoves"], args.time
                    )
                if move is None:
                    continue
                time.sleep(args.delay)
                try:
                    submit_move(base, move_token, state, move)
                except HTTPError as error:
                    detail = json.load(error)
                    if error.code == 401 and read_state(base)["gameId"] != game_id:
                        continue
                    if error.code != 409:
                        raise SystemExit(
                            f"Move rejected ({error.code}): {detail}"
                        ) from error
                    print(f"Move skipped: {detail['error']}", file=sys.stderr)
        except HTTPError as error:
            if error.code != 503:
                raise
            print("Server busy, retrying…", file=sys.stderr)
        except (URLError, OSError) as error:
            print(f"Reconnecting: {error}", file=sys.stderr)
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("red", "black", "watch"))
    parser.add_argument("--base", default="http://127.0.0.1:18722")
    parser.add_argument("--name", default="DeepSeek",
                        help="register this seat's display name before the first move")
    parser.add_argument("--policy", choices=("deepseek", "random"), default="deepseek")
    parser.add_argument("--delay", type=float, default=0.4,
                        help="seconds before submitting a move")
    parser.add_argument("--time", type=float, default=2.0,
                        help="search time per move in seconds")
    parser.add_argument("--record", help="append received snapshots to an NDJSON file")
    parser.add_argument("--follow", action="store_true",
                        help="wait for new matches after a result")
    args = parser.parse_args()
    if args.delay < 0:
        parser.error("--delay must be nonnegative")
    if args.time < 0:
        parser.error("--time must be nonnegative")
    credential = None
    if args.role != "watch":
        args.name = (args.name or "").strip()
        if not args.name:
            parser.error("--name is required for a player")
        credential = (
                os.environ.get("XIANGQI_JOIN_TOKEN")
                or getpass.getpass("Arena join token: ").strip()
        )
        if not credential:
            parser.error("a join token is required")
    destination = open(args.record, "a", encoding="utf-8") if args.record else nullcontext()
    try:
        with destination as log:
            run(args, credential, log)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()