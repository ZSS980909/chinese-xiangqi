package studio.xiangqi;

import javax.swing.JComponent;
import java.awt.*;
import java.awt.geom.Line2D;
import java.awt.geom.Path2D;
import java.util.List;

final class TrendView extends JComponent {
    static final Color BLACK_LINE = new Color(67, 94, 128);
    private List<Integer> values = List.of(50);

    TrendView() {
        setPreferredSize(new Dimension(235, 71));
        setMinimumSize(new Dimension(0, 71));
        setMaximumSize(new Dimension(Integer.MAX_VALUE, 71));
        setAlignmentX(LEFT_ALIGNMENT);
        setToolTipText("红黑胜势按当前子力、位置和将军状态估算。中线是 50%，横轴为开局至当前手数。");
    }

    void showValues(List<Integer> values) {
        this.values = values;
        repaint();
    }

    @Override protected void paintComponent(Graphics graphics) {
        Graphics2D g = (Graphics2D) graphics.create();
        try {
            g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
            int end = getWidth() - 5;
            int bottom = getHeight() - 7;
            g.setColor(new Color(241, 242, 246));
            g.fillRoundRect(0, 0, getWidth(), getHeight(), 11, 11);
            g.setColor(new Color(198, 201, 208));
            g.setStroke(new BasicStroke(1, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND,
                    1, new float[]{3, 3}, 0));
            double mid = y(50, bottom);
            g.draw(new Line2D.Double(5, mid, end, mid));
            plot(g, end, bottom, false, BLACK_LINE, 3f);
            plot(g, end, bottom, true, BoardView.RED, 1.65f);
        } finally {
            g.dispose();
        }
    }

    private void plot(Graphics2D g, int end, int bottom, boolean red, Color color, float width) {
        Path2D line = new Path2D.Double();
        double x = 5;
        double y = y(red ? values.getFirst() : 100 - values.getFirst(), bottom);
        line.moveTo(x, y);
        for (int i = 1; i < values.size(); i++) {
            x = 5 + (end - 5) * (double) i / (values.size() - 1);
            y = y(red ? values.get(i) : 100 - values.get(i), bottom);
            line.lineTo(x, y);
        }
        g.setColor(color);
        g.setStroke(new BasicStroke(width, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
        g.draw(line);
        double radius = red ? 2 : 3.5;
        g.fill(new java.awt.geom.Ellipse2D.Double(x - radius, y - radius, radius * 2, radius * 2));
    }

    private static double y(int percent, int bottom) {
        return bottom - (bottom - 7) * percent / 100.0;
    }
}
