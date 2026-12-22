"""Rebuild visual lines from word boxes so table rows stay on one line.
Columns are separated by two spaces, which the extractors rely on."""
from statistics import median


def words_to_lines(words):
    """words: iterable of (x0, y0, x1, y1, text)."""
    ws = [w for w in words if str(w[4]).strip()]
    if not ws:
        return ""
    ws.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines, cur, cur_cy = [], [ws[0]], (ws[0][1] + ws[0][3]) / 2
    for w in ws[1:]:
        cy = (w[1] + w[3]) / 2
        h = median(x[3] - x[1] for x in cur) or 1
        if abs(cy - cur_cy) <= h * 0.6:
            cur.append(w)
            cur_cy = sum((x[1] + x[3]) / 2 for x in cur) / len(cur)
        else:
            lines.append(cur)
            cur, cur_cy = [w], cy
    lines.append(cur)
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w[0])
        h = median(x[3] - x[1] for x in ln) or 1
        s = str(ln[0][4])
        for a, b in zip(ln, ln[1:]):
            s += ("  " if b[0] - a[2] > h * 1.0 else " ") + str(b[4])
        out.append(s)
    return "\n".join(out)
