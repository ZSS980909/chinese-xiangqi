package studio.xiangqi;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

final class Position {
    static final int FILES = 9;
    static final int RANKS = 10;
    static final int SIZE = FILES * RANKS;

    enum Side {
        RED, BLACK;

        Side opposite() {
            return this == RED ? BLACK : RED;
        }

        String label() {
            return this == RED ? "红方" : "黑方";
        }
    }

    enum Kind {
        GENERAL("帥", "將", 0), ADVISOR("仕", "士", 120), ELEPHANT("相", "象", 120),
        HORSE("傌", "馬", 315), ROOK("俥", "車", 580), CANNON("炮", "砲", 335),
        SOLDIER("兵", "卒", 75);

        final String red;
        final String black;
        final int value;

        Kind(String red, String black, int value) {
            this.red = red;
            this.black = black;
            this.value = value;
        }
    }

    record Piece(Side side, Kind kind) {
        String glyph() {
            return side == Side.RED ? kind.red : kind.black;
        }
    }

    record Move(int from, int to) {}
    record Threat(int square, List<Move> captures) {}
    record Tactics(List<Move> safeCaptures, List<Threat> threatened) {}

    private final Piece[] board;
    final Side turn;

    Position(Piece[] board, Side turn) {
        this.board = board.clone();
        this.turn = turn;
    }

    private Position(Position parent, Move move, Side mover) {
        board = parent.board.clone();
        board[move.to] = board[move.from];
        board[move.from] = null;
        turn = mover.opposite();
    }

    static Position initial() {
        Piece[] board = new Piece[SIZE];
        Kind[] backRank = {Kind.ROOK, Kind.HORSE, Kind.ELEPHANT, Kind.ADVISOR,
                Kind.GENERAL, Kind.ADVISOR, Kind.ELEPHANT, Kind.HORSE, Kind.ROOK};
        for (Side side : Side.values()) {
            int home = side == Side.RED ? 9 : 0;
            int forward = side == Side.RED ? -1 : 1;
            for (int col = 0; col < FILES; col++) {
                board[index(col, home)] = new Piece(side, backRank[col]);
            }
            for (int col : new int[]{1, 7}) {
                board[index(col, home + 2 * forward)] = new Piece(side, Kind.CANNON);
            }
            for (int col = 0; col < FILES; col += 2) {
                board[index(col, home + 3 * forward)] = new Piece(side, Kind.SOLDIER);
            }
        }
        return new Position(board, Side.RED);
    }

    static int index(int col, int row) {
        return row * FILES + col;
    }

    static int col(int square) {
        return square % FILES;
    }

    static int row(int square) {
        return square / FILES;
    }

    Piece at(int square) {
        return board[square];
    }

    boolean sameBoardAndTurn(Position other) {
        return turn == other.turn && Arrays.equals(board, other.board);
    }

    Position after(Move move) {
        return new Position(this, move, turn);
    }

    int general(Side side) {
        for (int i = 0; i < SIZE; i++) {
            Piece piece = board[i];
            if (piece != null && piece.side == side && piece.kind == Kind.GENERAL) {
                return i;
            }
        }
        return -1;
    }

    boolean checked(Side side) {
        int general = general(side);
        if (general < 0) {
            return true;
        }
        for (int from = 0; from < SIZE; from++) {
            Piece piece = board[from];
            if (piece == null || piece.side == side) {
                continue;
            }
            if (piece.kind == Kind.GENERAL && col(from) == col(general)
                    && between(from, general) == 0) {
                return true;
            }
            if (canReach(piece, from, general)) {
                return true;
            }
        }
        return false;
    }

    List<Move> legalMoves(Side side) {
        List<Move> moves = new ArrayList<>();
        for (int from = 0; from < SIZE; from++) {
            Piece piece = board[from];
            if (piece != null && piece.side == side) {
                for (int to = 0; to < SIZE; to++) {
                    if (legal(piece, from, to)) {
                        moves.add(new Move(from, to));
                    }
                }
            }
        }
        return moves;
    }

    private List<Move> capturesAt(int target, Side attacker) {
        List<Move> moves = new ArrayList<>();
        for (int from = 0; from < SIZE; from++) {
            Piece piece = board[from];
            if (piece != null && piece.side == attacker && legal(piece, from, target)) {
                moves.add(new Move(from, target));
            }
        }
        return moves;
    }

    Tactics tactics(Side side, List<Move> legalMoves) {
        List<Move> safe = new ArrayList<>();
        for (Move move : legalMoves) {
            if (at(move.to) != null && new Position(this, move, side)
                    .capturesAt(move.to, side.opposite()).isEmpty()) {
                safe.add(move);
            }
        }
        List<Threat> threats = new ArrayList<>();
        for (int target = 0; target < SIZE; target++) {
            Piece piece = board[target];
            if (piece != null && piece.side == side && piece.kind != Kind.GENERAL) {
                List<Move> attackers = capturesAt(target, side.opposite());
                if (!attackers.isEmpty()) {
                    threats.add(new Threat(target, List.copyOf(attackers)));
                }
            }
        }
        return new Tactics(List.copyOf(safe), List.copyOf(threats));
    }

    private boolean legal(Piece piece, int from, int to) {
        Piece target = board[to];
        if (target != null && (target.side == piece.side || target.kind == Kind.GENERAL)) {
            return false;
        }
        if (!canReach(piece, from, to)) {
            return false;
        }
        return !new Position(this, new Move(from, to), piece.side).checked(piece.side);
    }

    private boolean canReach(Piece piece, int from, int to) {
        int dx = col(to) - col(from);
        int dy = row(to) - row(from);
        int x = Math.abs(dx);
        int y = Math.abs(dy);
        boolean straight = (x == 0) != (y == 0);
        return switch (piece.kind) {
            case GENERAL -> x + y == 1 && palace(piece.side, to);
            case ADVISOR -> x == 1 && y == 1 && palace(piece.side, to);
            case ELEPHANT -> x == 2 && y == 2 && !acrossRiver(piece.side, row(to))
                    && board[index(col(from) + dx / 2, row(from) + dy / 2)] == null;
            case HORSE -> x * y == 2
                    && board[index(col(from) + dx / 2, row(from) + dy / 2)] == null;
            case ROOK -> straight && between(from, to) == 0;
            case CANNON -> straight && between(from, to) == (board[to] == null ? 0 : 1);
            case SOLDIER -> (dx == 0 && dy == (piece.side == Side.RED ? -1 : 1))
                    || (dy == 0 && x == 1 && acrossRiver(piece.side, row(from)));
        };
    }

    private int between(int from, int to) {
        int step = Integer.signum(to - from) * (col(from) == col(to) ? FILES : 1);
        int count = 0;
        for (int square = from + step; square != to; square += step) {
            if (board[square] != null) {
                count++;
            }
        }
        return count;
    }

    private static boolean palace(Side side, int square) {
        return col(square) >= 3 && col(square) <= 5
                && (side == Side.RED ? row(square) >= 7 : row(square) <= 2);
    }

    private static boolean acrossRiver(Side side, int row) {
        return side == Side.RED ? row <= 4 : row >= 5;
    }
}
