#!/usr/bin/env python3
"""Run one plugin player or follow a match using only the Python standard library."""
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
    request = Request(base + "/api/v1/moves", data=body, method="POST",
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {token}"})
    with urlopen(request, timeout=15) as response:
        json.load(response)



def join_game(base, role, credential, state, name, join_key):
    body = json.dumps({"gameId": state["gameId"], "side": role, "name": name,
                       "joinKey": join_key}).encode()
    request = Request(base + "/api/v1/players/join", data=body, method="POST",
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {credential}"})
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
                print(f'{game_id[:8]} #{state["ply"]}  {event["type"]}  '
                      f'{event["side"] or "-"}  {state["lastMove"]}  {state["status"]}', flush=True)
                if state["status"] in TERMINAL:
                    print(f'Winner: {state["winner"] or "-"}  Results: {state["stats"]}', flush=True)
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
                # Replace this selection policy with your own engine.
                if args.policy == "random":
                    move = random.choice(state["legalMoves"])
                else:
                    move = state["strategy"]["suggestions"][0]["move"]
                time.sleep(args.delay)
                try:
                    submit_move(base, move_token, state, move)
                except HTTPError as error:
                    detail = json.load(error)
                    if error.code == 401 and read_state(base)["gameId"] != game_id:
                        continue
                    if error.code != 409:
                        raise SystemExit(f"Move rejected ({error.code}): {detail}") from error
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
    parser.add_argument("--name", help="register this seat's display name before the first move")
    parser.add_argument("--policy", choices=("suggested", "random"), default="suggested")
    parser.add_argument("--delay", type=float, default=0.4, help="seconds before submitting a move")
    parser.add_argument("--record", help="append received snapshots to an NDJSON file")
    parser.add_argument("--follow", action="store_true", help="wait for new matches after a result")
    args = parser.parse_args()
    if args.delay < 0:
        parser.error("--delay must be nonnegative")
    credential = None
    if args.role != "watch":
        args.name = (args.name or "").strip()
        if not args.name:
            parser.error("--name is required for a player")
        credential = os.environ.get("XIANGQI_JOIN_TOKEN") or getpass.getpass("Arena join token: ").strip()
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
