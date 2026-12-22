package studio.xiangqi;

import java.util.EnumMap;
import java.util.UUID;

import static studio.xiangqi.MatchState.Players;
import static studio.xiangqi.Position.Side;

final class ArenaSeats {
    private record Claim(UUID joinKey, String token, String name) {}

    private final EnumMap<Side, Claim> seats = new EnumMap<>(Side.class);

    void clear() {
        seats.clear();
    }

    Side sideForToken(String token) {
        for (var entry : seats.entrySet()) {
            if (entry.getValue().token().equals(token)) {
                return entry.getKey();
            }
        }
        return null;
    }

    String token(Side seat) {
        return seats.get(seat).token();
    }

    Players players() {
        Claim red = seats.get(Side.RED);
        Claim black = seats.get(Side.BLACK);
        return new Players(red == null ? null : red.name(), black == null ? null : black.name());
    }

    String join(Side seat, UUID joinKey, String name) {
        Claim current = seats.get(seat);
        if (current != null) {
            return current.joinKey().equals(joinKey) ? null : "seat_taken";
        }
        Claim other = seats.get(seat.opposite());
        if (other != null && other.joinKey().equals(joinKey)) {
            return "already_joined";
        }
        Players updated = players().with(seat, name);
        seats.put(seat, new Claim(joinKey, UUID.randomUUID().toString(),
                seat == Side.RED ? updated.red() : updated.black()));
        return null;
    }

    void rename(Side side, String name) {
        Claim current = seats.get(side);
        seats.put(side, new Claim(current.joinKey(), current.token(), name));
    }
}
