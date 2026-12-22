package studio.xiangqi;

import javax.swing.JPanel;
import java.awt.*;
import java.awt.event.KeyAdapter;
import java.awt.event.KeyEvent;
import java.awt.event.MouseAdapter;
import java.awt.event.MouseEvent;
import java.awt.geom.Line2D;
import java.awt.geom.RoundRectangle2D;
import java.util.function.IntConsumer;

import static studio.xiangqi.Position.*;

final class BoardView extends JPanel {
    static final Color GREEN = new Color(38, 119, 88);
    static final Color AMBER = new Color(173, 98, 25);
    static final Color RED = new Color(163, 48, 46);
    static final Color INK = new Color(35, 39, 38);
    private static final Color GRID = new Color(175, 156, 126);
    private static final Color BLUE = new Color(55, 106, 170);
    private static final Color BOARD_TOP = new Color(252, 249, 240);
    private static final Color BOARD_BOTTOM = new Color(243, 234, 214);

    private record Layout(double x, double y, double step) {
        double x(int col) { return x + col * step; }
        double y(int row) { return y + row * step; }
    }

    private Position position;
    private Analysis analysis;
    private Move last;
    private Move preview;
    private int selected = -1;
    private int cursor = index(4, 9);
    private boolean keyboard;
    private boolean hints = true;
    private Side perspective = Side.RED;

    BoardView(IntConsumer activate) {
        setOpaque(false);
        setFocusable(true);
        getAccessibleContext().setAccessibleName("中国象棋棋盘，方向键移动光标，回车选子或落子");
        setPreferredSize(new Dimension(650, 630));
        addMouseListener(new MouseAdapter() {
            @Override public void mousePressed(MouseEvent event) {
                if (event.getButton() != MouseEvent.BUTTON1) {
                    return;
                }
                requestFocusInWindow();
                keyboard = false;
                Layout grid = layoutGrid();
                int col = (int) Math.round((event.getX() - grid.x) / grid.step);
                int row = (int) Math.round((event.getY() - grid.y) / grid.step);
                if (col >= 0 && col < FILES && row >= 0 && row < RANKS) {
                    cursor = index(col, row);
                    activate.accept(cursor);
                }
                repaint();
            }
        });
        addKeyListener(new KeyAdapter() {
            @Override public void keyPressed(KeyEvent event) {
                keyboard = true;
                int x = col(cursor);
                int y = row(cursor);
                switch (event.getKeyCode()) {
                    case KeyEvent.VK_UP -> y = Math.max(0, y - 1);
                    case KeyEvent.VK_DOWN -> y = Math.min(9, y + 1);
                    case KeyEvent.VK_LEFT -> x = Math.max(0, x - 1);
                    case KeyEvent.VK_RIGHT -> x = Math.min(8, x + 1);
                    case KeyEvent.VK_ENTER, KeyEvent.VK_SPACE -> activate.accept(cursor);
                    case KeyEvent.VK_ESCAPE -> activate.accept(-1);
                    default -> { return; }
                }
                cursor = index(x, y);
                event.consume();
                repaint();
            }
        });
    }

    void show(Position position, Analysis analysis, Move last, Move preview, int selected,
              boolean hints, Side perspective) {
        this.position = position;
        this.analysis = analysis;
        this.last = last;
        this.preview = preview;
        this.selected = selected;
        this.hints = hints;
        this.perspective = perspective;
        repaint();
    }

    private Layout layoutGrid() {
        double step = Math.max(1, Math.min((getWidth() - 102) / 8.0, (getHeight() - 88) / 9.0));
        return new Layout((getWidth() - step * 8) / 2, (getHeight() - step * 9) / 2, step);
    }

    @Override protected void paintComponent(Graphics graphics) {
        super.paintComponent(graphics);
        if (position == null) {
            return;
        }
        Graphics2D g = (Graphics2D) graphics.create();
        try {
            g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
            g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON);
            Layout grid = layoutGrid();
            g.setPaint(new GradientPaint(0, 0, BOARD_TOP, 0, getHeight(), BOARD_BOTTOM));
            var surface = new RoundRectangle2D.Double(.5, .5, getWidth() - 1, getHeight() - 1, 28, 28);
            g.fill(surface);
            g.setColor(new Color(222, 211, 190));
            g.draw(surface);
            drawGrid(g, grid);
            drawPieces(g, grid);
            if (preview != null) {
                drawPreview(g, grid);
            }
        } finally {
            g.dispose();
        }
    }

    private void drawGrid(Graphics2D g, Layout grid) {
        g.setColor(GRID);
        g.setStroke(new BasicStroke(1.1f));
        for (int row = 0; row < RANKS; row++) {
            line(g, grid, 0, row, 8, row);
        }
        for (int col = 0; col < FILES; col++) {
            if (col == 0 || col == 8) {
                line(g, grid, col, 0, col, 9);
            } else {
                line(g, grid, col, 0, col, 4);
                line(g, grid, col, 5, col, 9);
            }
        }
        for (int row : new int[]{0, 7}) {
            line(g, grid, 3, row, 5, row + 2);
            line(g, grid, 5, row, 3, row + 2);
        }
        g.setColor(new Color(133, 112, 80));
        g.setFont(new Font("Songti SC", Font.BOLD, Math.max(13, (int) (grid.step * .32))));
        centered(g, "楚  河", grid.x(2), grid.y + 4.5 * grid.step);
        centered(g, "漢  界", grid.x(6), grid.y + 4.5 * grid.step);
        g.setFont(new Font("SansSerif", Font.PLAIN, 11));
        for (int col = 0; col < FILES; col++) {
            centered(g, String.valueOf((char) ('a' + col)), grid.x(col), grid.y(9) + grid.step * .56);
        }
        for (int row = 0; row < RANKS; row++) {
            centered(g, String.valueOf(9 - row), grid.x - grid.step * .61, grid.y(row));
        }
    }

    private void drawPieces(Graphics2D g, Layout grid) {
        Tactics active = analysis.tactics(position.turn);
        Tactics viewed = analysis.tactics(perspective);
        int checked = analysis.check() ? position.general(position.turn) : -1;
        double radius = grid.step * .372;
        for (int square = 0; square < SIZE; square++) {
            int target = square;
            double x = grid.x(col(square));
            double y = grid.y(row(square));
            Piece piece = position.at(square);
            if (last != null && (square == last.from() || square == last.to())) {
                g.setColor(new Color(207, 191, 154, 144));
                oval(g, x, y, radius + 5, true);
            }
            if (piece != null) {
                double disk = radius;
                g.setColor(new Color(71, 53, 32, 36));
                oval(g, x, y + 2.5, disk + .5, true);
                g.setPaint(new GradientPaint(0, (float) (y - disk), new Color(255, 254, 247),
                        0, (float) (y + disk), new Color(241, 226, 195)));
                oval(g, x, y, disk, true);
                g.setColor(new Color(158, 135, 103));
                g.setStroke(new BasicStroke(1f));
                oval(g, x, y, disk, false);
                g.setColor(new Color(171, 145, 111, 145));
                oval(g, x, y, disk - 3.5, false);
                g.setColor(piece.side() == Side.RED ? RED : INK);
                g.setFont(new Font("Songti SC", Font.BOLD, (int) Math.max(11, grid.step * .45)));
                centered(g, piece.glyph(), x, y);
            }
            boolean destination = selected >= 0 && analysis.legal().contains(new Move(selected, square));
            boolean safe = hints && position.turn == perspective
                    && active.safeCaptures().stream().anyMatch(move -> move.to() == target
                    && (selected < 0 || move.from() == selected));
            boolean threatened = hints && viewed.threatened().stream().anyMatch(threat -> threat.square() == target);
            if (square == checked || threatened || safe || square == selected) {
                Color ring = square == checked ? RED : safe ? GREEN : threatened ? AMBER : BLUE;
                g.setColor(ring);
                g.setStroke(new BasicStroke(2.5f));
                oval(g, x, y, radius + 2.7, false);
            }
            if (square == selected && threatened) {
                g.setColor(BLUE);
                g.setStroke(new BasicStroke(1.7f));
                oval(g, x, y, radius + 6, false);
            }
            if (destination && !safe) {
                g.setColor(piece == null ? BLUE : new Color(55, 106, 170, 170));
                g.setStroke(new BasicStroke(2f));
                oval(g, x, y, piece == null ? grid.step * .082 : radius + 2.7, piece == null);
            }
            if (keyboard && hasFocus() && square == cursor) {
                g.setColor(BLUE);
                g.setStroke(new BasicStroke(1.5f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND,
                        1, new float[]{3, 3}, 0));
                oval(g, x, y, radius + 8, false);
            }
        }
    }

    private void drawPreview(Graphics2D g, Layout grid) {
        double x = grid.x(col(preview.to()));
        double y = grid.y(row(preview.to()));
        double fx = grid.x(col(preview.from()));
        double fy = grid.y(row(preview.from()));
        double angle = Math.atan2(y - fy, x - fx);
        double head = grid.step * .23;
        double endX = x - grid.step * .23 * Math.cos(angle);
        double endY = y - grid.step * .23 * Math.sin(angle);
        double startX = fx + grid.step * .30 * Math.cos(angle);
        double startY = fy + grid.step * .30 * Math.sin(angle);
        g.setColor(new Color(48, 105, 174, 222));
        g.setStroke(new BasicStroke(3.5f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
        g.draw(new Line2D.Double(startX, startY, endX, endY));
        for (double delta : new double[]{-.55, .55}) {
            g.draw(new Line2D.Double(endX, endY, endX - head * Math.cos(angle + delta),
                    endY - head * Math.sin(angle + delta)));
        }
    }

    private static void line(Graphics2D g, Layout grid, int col1, int row1, int col2, int row2) {
        g.draw(new Line2D.Double(grid.x(col1), grid.y(row1), grid.x(col2), grid.y(row2)));
    }

    private static void oval(Graphics2D g, double x, double y, double radius, boolean fill) {
        var circle = new java.awt.geom.Ellipse2D.Double(x - radius, y - radius, radius * 2, radius * 2);
        if (fill) {
            g.fill(circle);
        } else {
            g.draw(circle);
        }
    }

    private static void centered(Graphics2D g, String text, double x, double y) {
        FontMetrics metrics = g.getFontMetrics();
        g.drawString(text, (float) (x - metrics.stringWidth(text) / 2.0),
                (float) (y + (metrics.getAscent() - metrics.getDescent()) / 2.0));
    }
}
