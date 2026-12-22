package studio.xiangqi;

import java.util.List;
import java.util.UUID;

import static studio.xiangqi.Position.*;

record MatchState(long revision, UUID gameId, Mode mode, Position position, Analysis analysis,
                  Move lastMove, int ply, Change change, DrawReason drawReason, Stats stats,
                  Players players, HeadToHead headToHead, Advantage advantage) {
    enum Mode { COMPUTER, LOCAL, PLUGIN }
    enum Change { START, MODE, MOVE, UNDO, NEW_GAME, PLAYERS }
    enum DrawReason { REPETITION, PLY_LIMIT }

    record Stats(int redWins, int blackWins, int draws, int redCaptures, int blackCaptures) {}

    record Players(String red, String black) {
        Players {
            red = red == null ? null : name(red);
            black = black == null ? null : name(black);
            if (red != null && red.equals(black)) {
                throw new IllegalArgumentException("双方名称必须不同");
            }
        }

        Players with(Side side, String name) {
            return side == Side.RED ? new Players(name, black) : new Players(red, name);
        }

        boolean ready() {
            return red != null && black != null;
        }

        static String name(String name) {
            String value = name.strip();
            if (value.isEmpty() || value.codePointCount(0, value.length()) > 24
                    || value.codePoints().anyMatch(cp -> Character.isISOControl(cp)
                    || Character.getType(cp) == Character.FORMAT)) {
                throw new IllegalArgumentException("名称须为 1–24 个字符，不能含控制字符");
            }
            return value;
        }
    }

    record HeadToHead(int redNameWins, int blackNameWins, int draws) {
        static final HeadToHead EMPTY = new HeadToHead(0, 0, 0);

        HeadToHead swap() {
            return new HeadToHead(blackNameWins, redNameWins, draws);
        }

        HeadToHead recordResult(Side winner) {
            return new HeadToHead(redNameWins + (winner == Side.RED ? 1 : 0),
                    blackNameWins + (winner == Side.BLACK ? 1 : 0), draws + (winner == null ? 1 : 0));
        }

        int games() {
            return redNameWins + blackNameWins + draws;
        }
    }

    record Advantage(String method, int redPercent, int blackPercent, List<Integer> redPercentByPly) {
        static int estimate(Position position) {
            double score = Analysis.redAdvantage(position);
            return Math.clamp((int) Math.round(100.0 / (1.0 + Math.exp(-score / 420.0))), 1, 99);
        }
    }

    boolean finished() {
        return analysis.winner() != null || drawReason != null;
    }

    boolean ready() {
        return players != null && players.ready();
    }

    Side movedBy() {
        return change == Change.MOVE ? position.turn.opposite() : null;
    }

    List<Move> legalMoves() {
        return finished() ? List.of() : analysis.legal();
    }

    List<Analysis.Candidate> suggestions() {
        return finished() ? List.of() : analysis.suggestions();
    }
}
