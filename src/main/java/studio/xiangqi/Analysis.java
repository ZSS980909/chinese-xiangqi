package studio.xiangqi;

import java.util.Comparator;
import java.util.List;

import static studio.xiangqi.Position.*;

record Analysis(List<Move> legal, boolean check, Side winner, Tactics red, Tactics black,
                List<Candidate> suggestions) {
    record Candidate(Move move, int score) {}

    static Analysis analyze(Position position) {
        Side side = position.turn;
        List<Move> moves = List.copyOf(position.legalMoves(side));
        boolean check = position.checked(side);
        if (moves.isEmpty()) {
            Tactics empty = new Tactics(List.of(), List.of());
            return new Analysis(moves, check, side.opposite(), empty, empty, List.of());
        }
        Tactics active = position.tactics(side, moves);
        Tactics waiting = position.tactics(side.opposite(), position.legalMoves(side.opposite()));
        List<Candidate> suggestions = moves.stream()
                .map(move -> new Candidate(move, score(position.after(move), side)))
                .sorted(Comparator.comparingInt(Candidate::score).reversed())
                .limit(3)
                .toList();
        return new Analysis(moves, check, null, side == Side.RED ? active : waiting,
                side == Side.BLACK ? active : waiting, suggestions);
    }

    Tactics tactics(Side side) {
        return side == Side.RED ? red : black;
    }

    private static int score(Position after, Side mover) {
        List<Move> replies = after.legalMoves(after.turn);
        if (replies.isEmpty()) {
            return 100_000;
        }
        int worst = Integer.MAX_VALUE;
        for (Move reply : replies) {
            worst = Math.min(worst, evaluate(after.after(reply), mover));
        }
        return worst;
    }

    static int redAdvantage(Position position) {
        int value = placementScore(position, Side.RED);
        if (position.checked(Side.RED)) {
            value -= 28;
        }
        if (position.checked(Side.BLACK)) {
            value += 28;
        }
        return value;
    }

    private static int evaluate(Position position, Side mover) {
        return placementScore(position, mover) - (position.checked(mover) ? 28 : 0);
    }

    private static int placementScore(Position position, Side mover) {
        int score = 0;
        for (int i = 0; i < SIZE; i++) {
            Piece piece = position.at(i);
            if (piece == null) {
                continue;
            }
            int center = 4 - Math.abs(col(i) - 4);
            int progress = piece.side() == Side.RED ? 9 - row(i) : row(i);
            int placement = switch (piece.kind()) {
                case SOLDIER -> 4 * progress + (progress >= 5 ? 5 * center + 18 : 0);
                case HORSE -> 5 * center + 4 * Math.min(progress, 5);
                case ROOK, CANNON -> 3 * center + 2 * Math.min(progress, 6);
                default -> 0;
            };
            int value = piece.kind().value + placement;
            score += piece.side() == mover ? value : -value;
        }
        return score;
    }
}
