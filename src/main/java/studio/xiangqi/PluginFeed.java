package studio.xiangqi;

import com.google.gson.*;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import javax.swing.SwingUtilities;
import java.io.IOException;
import java.io.OutputStream;
import java.lang.reflect.InvocationTargetException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.IntStream;

import static studio.xiangqi.Position.*;

final class PluginFeed implements AutoCloseable {
    enum Operation { MOVE, NEW_GAME, SET_NAME, JOIN }

    record Command(Operation operation, long revision, Move move, Side seat, String name,
                   UUID gameId, UUID joinKey, Side caller) {
        Command by(Side side) {
            return new Command(operation, revision, move, seat, name, gameId, joinKey, side);
        }
    }

    @FunctionalInterface
    interface Controller {
        String apply(Command command);
    }

    private record Snapshot(long revision, String json) {}

    private static final int REPLAY_LIMIT = 256;
    private static final int REQUEST_LIMIT = 1024;
    private static final Gson JSON = new GsonBuilder().serializeNulls().setStrictness(Strictness.STRICT).create();

    private final HttpServer server;
    private final ExecutorService executor = Executors.newVirtualThreadPerTaskExecutor();
    private final Semaphore subscribers = new Semaphore(8);
    private final Semaphore commands = new Semaphore(8);
    private final ArrayDeque<Snapshot> snapshots = new ArrayDeque<>();
    private final String joinToken;
    private final ArenaSeats seats;
    private final String organizerToken;
    private final Controller controller;
    private boolean closed;

    PluginFeed(int port, ArenaSeats seats, Controller controller) throws IOException {
        this.controller = controller;
        this.seats = seats;
        joinToken = configuredToken("XIANGQI_JOIN_TOKEN");
        organizerToken = configuredToken("XIANGQI_ORGANIZER_TOKEN");
        if (joinToken.equals(organizerToken)) {
            throw new IllegalArgumentException("入座令牌和管理令牌必须不同");
        }
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 16);
        server.setExecutor(executor);
        server.createContext("/api/v1/", this::handle);
    }

    private static String configuredToken(String variable) {
        String configured = System.getenv(variable);
        return configured == null || configured.isBlank() ? UUID.randomUUID().toString() : configured.strip();
    }

    void start() {
        server.start();
    }

    String address() {
        return "http://127.0.0.1:" + server.getAddress().getPort();
    }

    String joinToken() {
        return joinToken;
    }

    String organizerToken() {
        return organizerToken;
    }

    synchronized void publish(MatchState state) {
        snapshots.addLast(new Snapshot(state.revision(), encode(state)));
        if (snapshots.size() > REPLAY_LIMIT) {
            snapshots.removeFirst();
        }
        notifyAll();
    }

    private synchronized Snapshot snapshot() {
        return snapshots.getLast();
    }

    private synchronized Snapshot awaitChange(long revision) throws InterruptedException {
        if (!closed && snapshot().revision == revision) {
            wait(10_000);
        }
        if (closed) {
            return null;
        }
        if (revision < snapshots.getFirst().revision - 1 || revision >= snapshot().revision) {
            return snapshot();
        }
        return snapshots.stream().filter(state -> state.revision > revision).findFirst().orElseThrow();
    }

    private void handle(HttpExchange exchange) throws IOException {
        try (exchange) {
            String path = exchange.getRequestURI().getRawPath();
            String method = switch (path) {
                case "/api/v1/state", "/api/v1/events" -> "GET";
                case "/api/v1/moves", "/api/v1/games", "/api/v1/players/join" -> "POST";
                case "/api/v1/players/red", "/api/v1/players/black" -> "PUT";
                default -> null;
            };
            if (method == null) {
                failure(exchange, 404, "not_found");
            } else if (!exchange.getRequestMethod().equals(method)) {
                exchange.getResponseHeaders().set("Allow", method);
                failure(exchange, 405, "method_not_allowed");
            } else if (path.equals("/api/v1/state")) {
                reply(exchange, 200, snapshot().json);
            } else if (path.equals("/api/v1/events")) {
                subscribe(exchange);
            } else {
                switch (path) {
                    case "/api/v1/moves" -> submit(exchange, Operation.MOVE, null);
                    case "/api/v1/games" -> submit(exchange, Operation.NEW_GAME, null);
                    case "/api/v1/players/join" -> submit(exchange, Operation.JOIN, null);
                    case "/api/v1/players/red" -> submit(exchange, Operation.SET_NAME, Side.RED);
                    case "/api/v1/players/black" -> submit(exchange, Operation.SET_NAME, Side.BLACK);
                    default -> throw new IllegalStateException("Unknown operation: " + path);
                }
            }
        }
    }

    private void submit(HttpExchange exchange, Operation operation, Side seat) throws IOException {
        String auth = exchange.getRequestHeaders().getFirst("Authorization");
        if (auth == null || !auth.startsWith("Bearer ") || auth.length() == 7) {
            unauthorized(exchange);
            return;
        }
        String credential = auth.substring(7);
        String type = exchange.getRequestHeaders().getFirst("Content-Type");
        if (type == null || !type.split(";", 2)[0].strip().equalsIgnoreCase("application/json")) {
            failure(exchange, 415, "expected_json");
            return;
        }
        if (!commands.tryAcquire()) {
            failure(exchange, 503, "command_limit");
            return;
        }
        try {
            byte[] body = exchange.getRequestBody().readNBytes(REQUEST_LIMIT + 1);
            if (body.length > REQUEST_LIMIT) {
                failure(exchange, 413, "body_too_large");
                return;
            }
            Command command;
            try {
                JsonObject request = JSON.fromJson(new String(body, StandardCharsets.UTF_8), JsonObject.class);
                if (request == null) {
                    throw new IllegalArgumentException();
                }
                if (operation == Operation.JOIN) {
                    Side preferred = switch (string(request.get("side"))) {
                        case "red" -> Side.RED;
                        case "black" -> Side.BLACK;
                        default -> throw new IllegalArgumentException();
                    };
                    command = new Command(operation, 0, null, preferred,
                            string(request.get("name")), uuid(request.get("gameId")), uuid(request.get("joinKey")),
                            null);
                } else {
                    if (operation == Operation.NEW_GAME && request.has("players")) {
                        throw new IllegalArgumentException("Players join from their own clients");
                    }
                    long revision = integer(request.get("revision"), 1, Long.MAX_VALUE);
                    Move move = operation == Operation.MOVE
                            ? new Move(parseSquare(request.get("from")), parseSquare(request.get("to"))) : null;
                    String name = operation == Operation.SET_NAME ? string(request.get("name")) : null;
                    command = new Command(operation, revision, move, seat, name, null, null, null);
                }
            } catch (JsonParseException | IllegalArgumentException | IllegalStateException | ClassCastException invalid) {
                failure(exchange, 400, "invalid_request");
                return;
            }
            AtomicReference<String> error = new AtomicReference<>();
            AtomicReference<String> applied = new AtomicReference<>();
            try {
                SwingUtilities.invokeAndWait(() -> {
                    synchronized (this) {
                        if (closed) {
                            error.set("closed");
                            return;
                        }
                    }
                    Side caller = seats.sideForToken(credential);
                    boolean organizer = organizerToken.equals(credential);
                    boolean canJoin = joinToken.equals(credential);
                    boolean authorized = switch (operation) {
                        case MOVE -> caller != null;
                        case NEW_GAME -> organizer;
                        case SET_NAME -> organizer || caller != null && caller == seat;
                        case JOIN -> canJoin;
                    };
                    if (!authorized) {
                        error.set(caller != null || organizer || canJoin ? "wrong_role" : "invalid_token");
                        return;
                    }
                    error.set(controller.apply(command.by(caller)));
                    if (error.get() == null) {
                        String state = snapshot().json;
                        applied.set(operation == Operation.JOIN
                                ? joinResponse(command.seat(), state) : state);
                    }
                });
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return;
            } catch (InvocationTargetException unexpected) {
                System.err.println("插件操作失败: " + unexpected.getCause());
                failure(exchange, 500, "internal_error");
                return;
            }
            if (error.get() == null) {
                reply(exchange, operation == Operation.NEW_GAME ? 201 : 200, applied.get());
            } else if (error.get().equals("invalid_token")) {
                unauthorized(exchange);
            } else {
                int status = switch (error.get()) {
                    case "illegal_move", "invalid_players" -> 422;
                    case "wrong_role" -> 403;
                    case "closed" -> 503;
                    default -> 409;
                };
                failure(exchange, status, error.get());
            }
        } finally {
            commands.release();
        }
    }

    private String joinResponse(Side side, String state) {
        JsonObject response = new JsonObject();
        response.addProperty("side", code(side));
        response.addProperty("moveToken", seats.token(side));
        response.add("state", JsonParser.parseString(state));
        return JSON.toJson(response);
    }

    private static void unauthorized(HttpExchange exchange) throws IOException {
        exchange.getResponseHeaders().set("WWW-Authenticate", "Bearer");
        failure(exchange, 401, "invalid_token");
    }

    private static UUID uuid(JsonElement element) {
        String text = string(element);
        UUID value = UUID.fromString(text);
        if (!value.toString().equalsIgnoreCase(text)) {
            throw new IllegalArgumentException();
        }
        return value;
    }

    private static String string(JsonElement element) {
        if (element == null || !element.isJsonPrimitive() || !element.getAsJsonPrimitive().isString()) {
            throw new IllegalArgumentException();
        }
        return element.getAsString();
    }

    private static int parseSquare(JsonElement element) {
        if (element == null || !element.isJsonArray() || element.getAsJsonArray().size() != 2) {
            throw new IllegalArgumentException();
        }
        JsonArray coords = element.getAsJsonArray();
        return index((int) integer(coords.get(0), 0, FILES - 1), (int) integer(coords.get(1), 0, RANKS - 1));
    }

    private static long integer(JsonElement element, long min, long max) {
        if (element == null || !element.isJsonPrimitive() || !element.getAsJsonPrimitive().isNumber()) {
            throw new IllegalArgumentException();
        }
        long value = Long.parseLong(element.getAsString());
        if (value < min || value > max) {
            throw new IllegalArgumentException();
        }
        return value;
    }

    private void subscribe(HttpExchange exchange) throws IOException {
        if (!subscribers.tryAcquire()) {
            failure(exchange, 503, "subscriber_limit");
            return;
        }
        try {
            String cursor = exchange.getRequestHeaders().getFirst("Last-Event-ID");
            long revision = -1;
            if (cursor != null) {
                try {
                    revision = Long.parseLong(cursor);
                } catch (NumberFormatException invalid) {
                    failure(exchange, 400, "invalid_event_id");
                    return;
                }
            }
            stream(exchange, revision);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (IOException disconnected) {
            // Closing an EventSource is a normal client disconnect.
        } finally {
            subscribers.release();
        }
    }

    private void stream(HttpExchange exchange, long revision) throws IOException, InterruptedException {
        exchange.getResponseHeaders().set("Content-Type", "text/event-stream; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        exchange.sendResponseHeaders(200, 0);
        try (OutputStream output = exchange.getResponseBody()) {
            while (true) {
                Snapshot state = awaitChange(revision);
                if (state == null) {
                    return;
                }
                String message = ": heartbeat\n\n";
                if (state.revision != revision) {
                    revision = state.revision;
                    message = "id: " + revision + "\nevent: state\ndata: " + state.json + "\n\n";
                }
                output.write(message.getBytes(StandardCharsets.UTF_8));
                output.flush();
            }
        }
    }

    private static void failure(HttpExchange exchange, int status, String error) throws IOException {
        reply(exchange, status, "{\"error\":" + JSON.toJson(error) + "}");
    }

    private static void reply(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream output = exchange.getResponseBody()) {
            output.write(bytes);
        }
    }

    @Override
    public void close() {
        synchronized (this) {
            closed = true;
            notifyAll();
        }
        server.stop(0);
        executor.shutdownNow();
    }

    private record Event(String type, String side) {}
    private record Coordinates(List<Integer> from, List<Integer> to) {}
    private record PieceView(String side, String kind) {}
    private record Suggestion(Coordinates move, int score) {}
    private record ThreatView(List<Integer> square, List<Coordinates> captures) {}
    private record TacticsView(List<Coordinates> safeCaptures, List<ThreatView> threatened) {}
    private record Strategy(int depthPlies, List<Suggestion> suggestions, TacticsView red, TacticsView black) {}
    private record StateView(int version, long revision, String gameId, int ply, String mode, String turn,
                             String status, String winner, String drawReason, Coordinates lastMove,
                             List<List<PieceView>> board, List<Coordinates> legalMoves, Strategy strategy,
                             Event event, MatchState.Stats stats, MatchState.Players players,
                             MatchState.HeadToHead headToHead, MatchState.Advantage advantage, boolean ready) {}

    private static String encode(MatchState state) {
        Position position = state.position();
        Analysis analysis = state.analysis();
        List<List<PieceView>> board = IntStream.range(0, RANKS).mapToObj(row ->
                IntStream.range(0, FILES).mapToObj(col -> {
                    Piece piece = position.at(index(col, row));
                    return piece == null ? null : new PieceView(code(piece.side()), code(piece.kind()));
                }).toList()).toList();
        String status = state.drawReason() != null ? "draw" : analysis.winner() == null
                ? (analysis.check() ? "check" : "playing") : (analysis.check() ? "checkmate" : "stalemate");
        TacticsView empty = new TacticsView(List.of(), List.of());
        Strategy strategy = new Strategy(2,
                state.suggestions().stream().map(item -> new Suggestion(move(item.move()), item.score())).toList(),
                state.finished() ? empty : tactics(analysis.red()),
                state.finished() ? empty : tactics(analysis.black()));
        return JSON.toJson(new StateView(1, state.revision(), state.gameId().toString(), state.ply(),
                code(state.mode()), code(position.turn), status, code(analysis.winner()), code(state.drawReason()),
                move(state.lastMove()), board, state.legalMoves().stream().map(PluginFeed::move).toList(), strategy,
                new Event(code(state.change()), code(state.movedBy())), state.stats(), state.players(),
                state.headToHead(), state.advantage(), state.ready()));
    }

    private static TacticsView tactics(Tactics tactics) {
        return new TacticsView(tactics.safeCaptures().stream().map(PluginFeed::move).toList(),
                tactics.threatened().stream().map(threat -> new ThreatView(square(threat.square()),
                        threat.captures().stream().map(PluginFeed::move).toList())).toList());
    }

    private static Coordinates move(Move move) {
        return move == null ? null : new Coordinates(square(move.from()), square(move.to()));
    }

    private static List<Integer> square(int point) {
        return List.of(col(point), row(point));
    }

    private static String code(Enum<?> value) {
        return value == null ? null : value.name().toLowerCase(Locale.ROOT);
    }
}
