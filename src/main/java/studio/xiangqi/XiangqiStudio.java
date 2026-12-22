package studio.xiangqi;

import javax.swing.*;
import javax.swing.border.EmptyBorder;
import java.awt.*;
import java.awt.datatransfer.StringSelection;
import java.awt.event.WindowAdapter;
import java.awt.event.WindowEvent;
import java.awt.geom.RoundRectangle2D;
import java.io.IOException;
import java.net.BindException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static studio.xiangqi.Position.*;
import static studio.xiangqi.MatchState.*;

public final class XiangqiStudio {
    private static final Color BACKGROUND = new Color(244, 244, 246);
    private static final Color INK = BoardView.INK;
    private static final Color MUTED = new Color(93, 97, 101);
    private static final Color BORDER = new Color(226, 227, 231);
    private static final Font UI = new Font("PingFang SC", Font.PLAIN, 13);
    private static final Font NUMBERS = new Font("Menlo", Font.PLAIN, 11);

    private record Played(Position before, Move move) {
        String label() {
            Piece piece = before.at(move.from());
            Piece captured = before.at(move.to());
            return piece.glyph() + "  " + coordinate(move.from()) + " → " + coordinate(move.to())
                    + (captured == null ? "" : "  × " + captured.glyph());
        }
    }

    private final JFrame frame = new JFrame("中国象棋");
    private final BoardView board = new BoardView(this::activate);
    private final JLabel turnLabel = label("", 27, true);
    private final JLabel status = label("", 12, false);
    private final JLabel redName = label("", 13, true);
    private final JLabel blackName = label("", 13, true);
    private final JLabel redResults = label("", 12, false);
    private final JLabel blackResults = label("", 12, false);
    private final JLabel redEstimate = label("", 13, true);
    private final JLabel blackEstimate = label("", 13, true);
    private final TrendView trend = new TrendView();
    private final JPanel spectator = card();
    private final JButton restart = button("新局", true);
    private final JLabel score = label("", 12, false);
    private final JLabel captures = label("", 12, false);
    private final JLabel safeCount = label("", 13, true);
    private final JLabel threatCount = label("", 13, true);
    private final JLabel suggestionLabel = label("", 12, false);
    private final JButton strategy = button("", false);
    private final JButton undo = button("悔棋", false);
    private final JButton hints = button("提示 ✓", false);
    private final JLabel movesCount = label("", 12, false);
    private final DefaultListModel<Played> moves = new DefaultListModel<>();
    private final JList<Played> historyView = new JList<>(moves);
    private final List<Played> history = new ArrayList<>();
    private final Timer computer = new Timer(350, event -> playComputer());
    private final ArenaSeats seats = new ArenaSeats();
    private final PluginFeed feed;
    private final String feedStatus;

    private Position position = Position.initial();
    private Analysis analysis;
    private int selected = -1;
    private Move preview;
    private Mode mode = "plugin".equalsIgnoreCase(System.getProperty("xiangqi.mode"))
            ? Mode.PLUGIN : Mode.COMPUTER;
    private UUID gameId = UUID.randomUUID();
    private MatchState match;
    private final Map<Players, HeadToHead> pairResults = new HashMap<>();
    private final List<Integer> advantageHistory = new ArrayList<>();
    private int redWins;
    private int blackWins;
    private int draws;
    private boolean showHints = true;
    private long revision;

    public static void main(String[] args) {
        System.setProperty("apple.awt.application.name", "中国象棋");
        System.setProperty("apple.laf.useScreenMenuBar", "true");
        int port = Integer.getInteger("xiangqi.port", 18722);
        if (port < 0 || port > 65535) {
            throw new IllegalArgumentException("xiangqi.port 必须在 0–65535 之间");
        }
        SwingUtilities.invokeLater(() -> new XiangqiStudio(port).open());
    }

    private XiangqiStudio(int port) {
        PluginFeed initialized = null;
        String statusMessage = "插件接口未启动";
        try {
            try {
                initialized = new PluginFeed(port, seats, this::applyPluginCommand);
            } catch (BindException inUse) {
                initialized = new PluginFeed(0, seats, this::applyPluginCommand);
            }
            statusMessage = initialized.address();
        } catch (IOException failure) {
            System.err.println("插件接口启动失败: " + failure.getMessage());
        }
        feed = initialized;
        feedStatus = statusMessage;
        computer.setRepeats(false);
    }

    private void open() {
        frame.setDefaultCloseOperation(WindowConstants.DISPOSE_ON_CLOSE);
        frame.getRootPane().putClientProperty("apple.awt.fullWindowContent", true);
        frame.getRootPane().putClientProperty("apple.awt.transparentTitleBar", true);
        frame.getRootPane().putClientProperty("apple.awt.windowTitleVisible", false);
        frame.addWindowListener(new WindowAdapter() {
            @Override public void windowClosed(WindowEvent event) {
                computer.stop();
                if (feed != null) {
                    feed.close();
                }
            }
        });

        JPanel root = new JPanel(new BorderLayout(0, 16));
        root.setBackground(BACKGROUND);
        root.setBorder(new EmptyBorder(37, 25, 13, 25));
        root.add(header(), BorderLayout.NORTH);
        JPanel body = new JPanel(new BorderLayout(18, 0));
        body.setOpaque(false);
        body.add(board, BorderLayout.CENTER);
        body.add(sidebar(), BorderLayout.EAST);
        root.add(body, BorderLayout.CENTER);
        root.add(footer(), BorderLayout.SOUTH);
        frame.setContentPane(root);
        refreshPosition(Change.START);
        if (feed != null) {
            feed.start();
        }
        frame.setSize(1040, 810);
        frame.setMinimumSize(new Dimension(850, 720));
        frame.setLocationRelativeTo(null);
        frame.setVisible(true);
        board.requestFocusInWindow();
    }

    private JPanel header() {
        JPanel header = new JPanel(new BorderLayout(16, 0));
        header.setOpaque(false);
        header.add(label("中国象棋", 30, true), BorderLayout.WEST);

        JPanel actions = new JPanel(new FlowLayout(FlowLayout.RIGHT, 8, 3));
        actions.setOpaque(false);
        JComboBox<String> mode = new JComboBox<>(new String[]{"人机对弈", "双人对弈", "插件对弈 · 观战"});
        mode.setSelectedIndex(this.mode.ordinal());
        mode.setFont(UI);
        mode.setPreferredSize(new Dimension(162, 35));
        mode.getAccessibleContext().setAccessibleName("对弈模式");
        mode.addActionListener(event -> {
            Mode next = Mode.values()[mode.getSelectedIndex()];
            if (next == this.mode) {
                return;
            }
            Mode previous = this.mode;
            this.mode = next;
            if (next == Mode.PLUGIN || previous == Mode.PLUGIN) {
                startGame();
            } else {
                refreshPosition(Change.MODE);
            }
        });
        hints.setToolTipText("显示或隐藏绿色吃子提示和橙色失子提示");
        hints.addActionListener(event -> {
            showHints = !showHints;
            hints.setText(showHints ? "提示 ✓" : "提示");
            render();
        });
        undo.addActionListener(event -> undo());
        restart.addActionListener(event -> startGame());
        actions.add(mode);
        actions.add(hints);
        actions.add(undo);
        actions.add(restart);
        header.add(actions, BorderLayout.EAST);
        return header;
    }

    private static final class SidebarContent extends JPanel implements Scrollable {
        SidebarContent() {
            super(new GridBagLayout());
            setOpaque(false);
        }

        @Override public Dimension getPreferredScrollableViewportSize() {
            return new Dimension(272, getPreferredSize().height);
        }

        @Override public int getScrollableUnitIncrement(Rectangle visible, int orientation, int direction) {
            return 20;
        }

        @Override public int getScrollableBlockIncrement(Rectangle visible, int orientation, int direction) {
            return Math.max(20, visible.height - 20);
        }

        @Override public boolean getScrollableTracksViewportWidth() {
            return true;
        }

        @Override public boolean getScrollableTracksViewportHeight() {
            return getParent() instanceof JViewport viewport && viewport.getHeight() >= getMinimumSize().height;
        }
    }

    private JScrollPane sidebar() {
        JPanel sidebar = new SidebarContent();
        GridBagConstraints c = new GridBagConstraints();
        c.gridx = 0;
        c.weightx = 1;
        c.fill = GridBagConstraints.BOTH;

        JPanel overview = card();
        addRow(overview, turnLabel);
        gap(overview, 6);
        status.setForeground(MUTED);
        addRow(overview, status);
        score.setForeground(MUTED);
        captures.setForeground(MUTED);
        c.gridy = 0;
        c.insets = new Insets(0, 0, 12, 0);
        sidebar.add(overview, c);

        spectator.add(playerRow(redName, redResults, BoardView.RED));
        gap(spectator, 6);
        spectator.add(playerRow(blackName, blackResults, INK));
        gap(spectator, 7);
        addRow(spectator, score);
        gap(spectator, 12);
        addRow(spectator, label("胜势趋势 · 局面估算", 13, true));
        gap(spectator, 7);
        spectator.add(trend);
        gap(spectator, 6);
        spectator.add(playerRow(redEstimate, blackEstimate, BoardView.RED));
        blackEstimate.setForeground(TrendView.BLACK_LINE);
        gap(spectator, 8);
        addRow(spectator, captures);
        c.gridy++;
        sidebar.add(spectator, c);

        JPanel tactics = card();
        addRow(tactics, label("战术提示", 15, true));
        gap(tactics, 12);
        tactics.add(tacticRow("安全吃子", BoardView.GREEN, safeCount));
        gap(tactics, 9);
        tactics.add(tacticRow("己方受威胁", BoardView.AMBER, threatCount));
        gap(tactics, 13);
        tactics.add(new JSeparator());
        gap(tactics, 11);
        suggestionLabel.setForeground(MUTED);
        addRow(tactics, suggestionLabel);
        gap(tactics, 7);
        strategy.setHorizontalAlignment(SwingConstants.LEFT);
        strategy.setMaximumSize(new Dimension(Integer.MAX_VALUE, 36));
        strategy.setAlignmentX(Component.LEFT_ALIGNMENT);
        strategy.addActionListener(event -> {
            Move move = analysis.suggestions().getFirst().move();
            preview = move.equals(preview) ? null : move;
            selected = preview == null ? -1 : preview.from();
            render();
        });
        tactics.add(strategy);
        c.gridy++;
        sidebar.add(tactics, c);

        JPanel record = new JPanel(new BorderLayout(0, 10)) {
            @Override protected void paintComponent(Graphics g) { paintCard(this, g); }
        };
        record.setOpaque(false);
        record.setBorder(new EmptyBorder(15, 17, 13, 17));
        JPanel recordTitle = new JPanel(new BorderLayout());
        recordTitle.setOpaque(false);
        recordTitle.add(label("着法记录", 15, true), BorderLayout.WEST);
        movesCount.setForeground(MUTED);
        recordTitle.add(movesCount, BorderLayout.EAST);
        record.add(recordTitle, BorderLayout.NORTH);
        record.add(historyPane(), BorderLayout.CENTER);
        c.gridy++;
        c.weighty = 1;
        c.insets = new Insets(0, 0, 0, 0);
        sidebar.add(record, c);
        JScrollPane scroll = new JScrollPane(sidebar, ScrollPaneConstants.VERTICAL_SCROLLBAR_AS_NEEDED,
                ScrollPaneConstants.HORIZONTAL_SCROLLBAR_NEVER);
        scroll.setOpaque(false);
        scroll.getViewport().setOpaque(false);
        scroll.setBorder(null);
        return scroll;
    }

    private JScrollPane historyPane() {
        historyView.setFocusable(false);
        historyView.setBackground(Color.WHITE);
        historyView.setFixedCellHeight(27);
        historyView.setCellRenderer((list, played, index, isSelected, cellHasFocus) -> {
            JLabel entry = label(String.format("%02d   %s", index + 1, played.label()), 12, false);
            entry.setOpaque(true);
            entry.setBackground(index % 2 == 0 ? new Color(247, 247, 249) : Color.WHITE);
            entry.setForeground(played.before.turn == Side.RED ? BoardView.RED : INK);
            entry.setBorder(new EmptyBorder(0, 7, 0, 0));
            return entry;
        });
        JScrollPane scroll = new JScrollPane(historyView);
        scroll.setBorder(BorderFactory.createEmptyBorder());
        scroll.getViewport().setBackground(Color.WHITE);
        scroll.setHorizontalScrollBarPolicy(ScrollPaneConstants.HORIZONTAL_SCROLLBAR_NEVER);
        scroll.setMinimumSize(new Dimension(0, 46));
        return scroll;
    }

    private JPanel footer() {
        JPanel footer = new JPanel(new BorderLayout());
        footer.setOpaque(false);
        JLabel guide = label("点击棋子与落点   ·   方向键 + 回车也可走棋", 11, false);
        guide.setForeground(MUTED);
        footer.add(guide, BorderLayout.WEST);
        JButton endpoint = button(feed == null ? feedStatus : "插件接口  ·  " + feedStatus, false);
        endpoint.setFont(NUMBERS);
        endpoint.setEnabled(feed != null);
        endpoint.setToolTipText("复制观战地址或对弈令牌");
        endpoint.addActionListener(event -> {
            JPopupMenu menu = new JPopupMenu();
            addCopy(menu, "复制快照地址", feedStatus + "/api/v1/state");
            addCopy(menu, "复制观战推流地址", feedStatus + "/api/v1/events");
            menu.addSeparator();
            addCopy(menu, "复制插件入座令牌", feed.joinToken());
            addCopy(menu, "复制新局管理令牌", feed.organizerToken());
            menu.show(endpoint, 0, -menu.getPreferredSize().height);
        });
        footer.add(endpoint, BorderLayout.EAST);
        return footer;
    }

    private static void addCopy(JPopupMenu menu, String label, String value) {
        JMenuItem item = new JMenuItem(label);
        item.setFont(UI);
        item.addActionListener(event -> Toolkit.getDefaultToolkit().getSystemClipboard()
                .setContents(new StringSelection(value), null));
        menu.add(item);
    }

    private void activate(int square) {
        if (match.finished() || computerTurn() || mode == Mode.PLUGIN) {
            return;
        }
        preview = null;
        if (square < 0 || square == selected) {
            selected = -1;
        } else {
            Piece piece = position.at(square);
            Move wanted = new Move(selected, square);
            if (piece != null && piece.side() == position.turn) {
                selected = square;
            } else if (analysis.legal().contains(wanted)) {
                play(wanted);
                return;
            } else {
                selected = -1;
            }
        }
        render();
    }

    private void play(Move move) {
        history.add(new Played(position, move));
        position = position.after(move);
        refreshPosition(Change.MOVE);
    }

    private void startGame() {
        seats.clear();
        history.clear();
        position = Position.initial();
        gameId = UUID.randomUUID();
        refreshPosition(Change.NEW_GAME);
    }

    private String applyPluginCommand(PluginFeed.Command command) {
        if (mode != Mode.PLUGIN) {
            return "wrong_mode";
        }
        if (command.operation() == PluginFeed.Operation.JOIN) {
            return registerPlayer(command);
        }
        if (command.revision() != revision) {
            return "stale_revision";
        }
        switch (command.operation()) {
            case NEW_GAME -> startGame();
            case SET_NAME -> {
                if (!history.isEmpty()) {
                    return "players_locked";
                }
                Players previous = seats.players();
                String current = command.seat() == Side.RED ? previous.red() : previous.black();
                if (current == null) {
                    return "seat_empty";
                }
                try {
                    Players updated = previous.with(command.seat(), command.name());
                    if (!previous.equals(updated)) {
                        seats.rename(command.seat(), command.seat() == Side.RED ? updated.red() : updated.black());
                        refreshPosition(Change.PLAYERS);
                    }
                } catch (IllegalArgumentException invalid) {
                    return "invalid_players";
                }
            }
            case MOVE -> {
                if (!match.ready()) {
                    return "waiting_for_players";
                }
                if (match.finished()) {
                    return "game_over";
                }
                if (position.turn != command.caller()) {
                    return "not_your_turn";
                }
                if (!analysis.legal().contains(command.move())) {
                    return "illegal_move";
                }
                play(command.move());
            }
            case JOIN -> throw new IllegalStateException("Join must be checked before the revision");
        }
        return null;
    }

    private String registerPlayer(PluginFeed.Command command) {
        if (!gameId.equals(command.gameId())) {
            return "stale_game";
        }
        Players previous = seats.players();
        try {
            String error = seats.join(command.seat(), command.joinKey(), command.name());
            if (error == null && !previous.equals(seats.players())) {
                refreshPosition(Change.PLAYERS);
            }
            return error;
        } catch (IllegalArgumentException invalid) {
            return "invalid_players";
        }
    }

    private void undo() {
        if (mode == Mode.PLUGIN || history.isEmpty()) {
            return;
        }
        position = history.removeLast().before;
        if (computerTurn() && !history.isEmpty()) {
            position = history.removeLast().before;
        }
        refreshPosition(Change.UNDO);
    }

    private boolean computerTurn() {
        return mode == Mode.COMPUTER && position.turn == Side.BLACK;
    }

    private void playComputer() {
        if (computerTurn() && analysis.winner() == null) {
            play(analysis.suggestions().getFirst().move());
        }
    }

    private void refreshPosition(Change change) {
        computer.stop();
        selected = -1;
        preview = null;
        analysis = Analysis.analyze(position);
        DrawReason drawReason = drawReason();
        Players players = mode == Mode.PLUGIN ? seats.players() : null;
        if (mode == Mode.PLUGIN && change == Change.MOVE) {
            if (analysis.winner() != null || drawReason != null) {
                recordResult(players, analysis.winner());
            }
            if (analysis.winner() == Side.RED) {
                redWins++;
            } else if (analysis.winner() == Side.BLACK) {
                blackWins++;
            } else if (drawReason != null) {
                draws++;
            }
        }
        int redCaptures = 0;
        int blackCaptures = 0;
        for (Played played : history) {
            if (played.before.at(played.move.to()) != null) {
                if (played.before.turn == Side.RED) {
                    redCaptures++;
                } else {
                    blackCaptures++;
                }
            }
        }
        Advantage advantage = null;
        HeadToHead headToHead = null;
        if (mode == Mode.PLUGIN) {
            int estimate = drawReason != null ? 50 : analysis.winner() == null ? Advantage.estimate(position)
                    : analysis.winner() == Side.RED ? 100 : 0;
            if (history.isEmpty()) {
                advantageHistory.clear();
                advantageHistory.add(estimate);
            } else if (change == Change.MOVE) {
                advantageHistory.add(estimate);
            }
            advantage = new Advantage("material_position", estimate, 100 - estimate, List.copyOf(advantageHistory));
            headToHead = players.ready() ? pairRecord(players) : HeadToHead.EMPTY;
        }
        match = new MatchState(++revision, gameId, mode, position, analysis, lastMove(), history.size(),
                change, drawReason, new Stats(redWins, blackWins, draws, redCaptures, blackCaptures),
                players, headToHead, advantage);
        if (feed != null) {
            feed.publish(match);
        }
        moves.clear();
        moves.addAll(history);
        if (!moves.isEmpty()) {
            historyView.ensureIndexIsVisible(moves.size() - 1);
        }
        movesCount.setText(history.size() + " 手");
        undo.setEnabled(mode != Mode.PLUGIN && !history.isEmpty());
        render();
        if (computerTurn() && !match.finished()) {
            computer.start();
        }
    }

    private void recordResult(Players players, Side winner) {
        Players swapped = new Players(players.black(), players.red());
        if (pairResults.containsKey(swapped)) {
            Side swappedWinner = winner == null ? null : winner.opposite();
            pairResults.compute(swapped, (key, result) -> result.recordResult(swappedWinner));
        } else {
            pairResults.put(players, pairResults.getOrDefault(players, HeadToHead.EMPTY).recordResult(winner));
        }
    }

    private HeadToHead pairRecord(Players players) {
        HeadToHead direct = pairResults.get(players);
        if (direct != null) {
            return direct;
        }
        Players swapped = new Players(players.black(), players.red());
        return pairResults.getOrDefault(swapped, HeadToHead.EMPTY).swap();
    }

    private DrawReason drawReason() {
        if (mode != Mode.PLUGIN || analysis.winner() != null) {
            return null;
        }
        long priorOccurrences = history.stream().filter(played -> position.sameBoardAndTurn(played.before)).count();
        if (priorOccurrences >= 2) {
            return DrawReason.REPETITION;
        }
        return history.size() >= 200 ? DrawReason.PLY_LIMIT : null;
    }

    private Move lastMove() {
        return history.isEmpty() ? null : history.getLast().move;
    }

    private void render() {
        Side perspective = mode == Mode.COMPUTER ? Side.RED : position.turn;
        Side shown = analysis.winner() == null ? position.turn : analysis.winner();
        turnLabel.setText(shown.label() + (analysis.winner() == null ? "行棋" : "获胜"));
        turnLabel.setForeground(shown == Side.RED ? BoardView.RED : INK);
        spectator.setVisible(mode == Mode.PLUGIN);
        restart.setVisible(mode != Mode.PLUGIN);
        if (mode == Mode.PLUGIN) {
            renderSpectator();
        }
        if (match.drawReason() != null) {
            turnLabel.setText("和棋");
            turnLabel.setForeground(INK);
            status.setText(match.drawReason() == DrawReason.REPETITION ? "同一局面第三次出现" : "走满 200 手");
        } else if (analysis.winner() != null) {
            status.setText(position.turn.label() + (analysis.check() ? "被将死" : "无棋可走，困毙"));
        } else if (analysis.check()) {
            status.setText(computerTurn() ? "黑方被将军 · 电脑应将中" : "将军 · " + shown.label() + "须解将");
        } else if (mode == Mode.PLUGIN) {
            status.setText(match.ready() ? "观战中 · 等待" + shown.label() + "插件落子" : "等待棋手通过接口入座");
        } else {
            status.setText(computerTurn() ? "电脑正在走棋…" : "请选择一枚棋子");
        }
        Tactics tactics = analysis.tactics(perspective);
        safeCount.setText(showHints && !match.finished() && !computerTurn() ? tactics.safeCaptures().size() + " 步" : "—");
        threatCount.setText(showHints && !match.finished() ? tactics.threatened().size() + " 枚" : "—");
        boolean suggest = showHints && !computerTurn() && !match.suggestions().isEmpty();
        suggestionLabel.setText(preview == null ? "建议走法" : "蓝色箭头显示建议落点");
        strategy.setEnabled(suggest);
        if (suggest) {
            Move move = analysis.suggestions().getFirst().move();
            strategy.setText(new Played(position, move).label());
        } else {
            strategy.setText("—");
        }
        board.show(position, analysis, lastMove(), preview, selected, showHints && !match.finished(), perspective);
    }

    private void renderSpectator() {
        HeadToHead record = match.headToHead();
        Players players = match.players();
        setPlayerText(redName, "红  " + (players.red() == null ? "待入座" : players.red()));
        setPlayerText(blackName, "黑  " + (players.black() == null ? "待入座" : players.black()));
        redResults.setText(resultLabel(record.redNameWins(), record.games()));
        blackResults.setText(resultLabel(record.blackNameWins(), record.games()));
        score.setText("交手 " + record.games() + " 局  ·  和 " + record.draws() + " 局");
        score.setToolTipText("按双方名称统计本次运行的已结束对局，交换执色后继续累计。");
        Stats stats = match.stats();
        captures.setText("本局吃子  红 " + stats.redCaptures() + "  黑 " + stats.blackCaptures());
        Advantage advantage = match.advantage();
        redEstimate.setText("红 " + advantage.redPercent() + "%");
        blackEstimate.setText("黑 " + advantage.blackPercent() + "%");
        trend.showValues(advantage.redPercentByPly());
    }

    private static String resultLabel(int wins, int games) {
        return games == 0 ? "暂无战绩" : wins + " 胜 · " + Math.round(wins * 100.0 / games) + "%";
    }

    private static void setPlayerText(JLabel label, String text) {
        FontMetrics metrics = label.getFontMetrics(label.getFont());
        String visible = text;
        if (metrics.stringWidth(visible) > 150) {
            do {
                visible = visible.substring(0, visible.offsetByCodePoints(visible.length(), -1));
            } while (metrics.stringWidth(visible + "…") > 150);
            visible += "…";
        }
        label.setText(visible);
        label.setToolTipText(text);
    }

    private static JPanel playerRow(JLabel name, JLabel value, Color color) {
        JPanel row = new JPanel(new BorderLayout(8, 0));
        row.setOpaque(false);
        row.setAlignmentX(Component.LEFT_ALIGNMENT);
        row.setMaximumSize(new Dimension(Integer.MAX_VALUE, 20));
        name.setForeground(color);
        row.add(name, BorderLayout.WEST);
        row.add(value, BorderLayout.EAST);
        return row;
    }

    private static String coordinate(int square) {
        return "" + (char) ('a' + col(square)) + (9 - row(square));
    }

    private static JLabel label(String text, int size, boolean bold) {
        JLabel label = new JLabel(text);
        label.setForeground(INK);
        label.setFont(UI.deriveFont(bold ? Font.BOLD : Font.PLAIN, (float) size));
        return label;
    }

    private static JButton button(String text, boolean primary) {
        JButton button = new JButton(text) {
            @Override protected void paintComponent(Graphics graphics) {
                Graphics2D g = (Graphics2D) graphics.create();
                g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
                ButtonModel model = getModel();
                RoundRectangle2D surface = new RoundRectangle2D.Double(
                        .5, .5, getWidth() - 1, getHeight() - 1, 13, 13);
                Color fill = primary ? new Color(37, 43, 42) : Color.WHITE;
                if (model.isPressed() || model.isRollover()) {
                    fill = primary ? new Color(60, 69, 66) : new Color(237, 239, 242);
                }
                g.setColor(fill);
                g.fill(surface);
                g.setColor(hasFocus() ? new Color(62, 114, 180) : BORDER);
                g.draw(surface);
                g.dispose();
                super.paintComponent(graphics);
            }
        };
        button.setFont(UI);
        button.setForeground(primary ? Color.WHITE : INK);
        button.setContentAreaFilled(false);
        button.setFocusPainted(false);
        button.setRolloverEnabled(true);
        button.setBorder(new EmptyBorder(7, 14, 7, 14));
        button.setCursor(Cursor.getPredefinedCursor(Cursor.HAND_CURSOR));
        return button;
    }

    private static JPanel card() {
        JPanel panel = new JPanel() {
            @Override protected void paintComponent(Graphics g) { paintCard(this, g); }
        };
        panel.setOpaque(false);
        panel.setLayout(new BoxLayout(panel, BoxLayout.Y_AXIS));
        panel.setBorder(new EmptyBorder(16, 17, 16, 17));
        return panel;
    }

    private static void paintCard(JPanel panel, Graphics graphics) {
        Graphics2D g = (Graphics2D) graphics.create();
        g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
        var surface = new RoundRectangle2D.Double(.5, .5, panel.getWidth() - 1, panel.getHeight() - 1, 22, 22);
        g.setColor(Color.WHITE);
        g.fill(surface);
        g.setColor(BORDER);
        g.draw(surface);
        g.dispose();
    }

    private static void addRow(JPanel panel, JComponent child) {
        child.setAlignmentX(Component.LEFT_ALIGNMENT);
        panel.add(child);
    }

    private static void gap(JPanel panel, int height) {
        panel.add(Box.createVerticalStrut(height));
    }

    private static JPanel tacticRow(String name, Color color, JLabel count) {
        JPanel row = new JPanel(new BorderLayout(8, 0));
        row.setOpaque(false);
        row.setAlignmentX(Component.LEFT_ALIGNMENT);
        row.setMaximumSize(new Dimension(Integer.MAX_VALUE, 21));
        JLabel marker = label("●", 10, true);
        marker.setForeground(color);
        row.add(marker, BorderLayout.WEST);
        row.add(label(name, 13, false), BorderLayout.CENTER);
        count.setForeground(color);
        row.add(count, BorderLayout.EAST);
        return row;
    }
}
