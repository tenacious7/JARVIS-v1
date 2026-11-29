"""Pure-Python ASCII & Unicode box-drawing diagram engine adapted from Nokse22/ascii-draw.

Adapted from https://github.com/Nokse22/ascii-draw (GPL-3.0-or-later):
- Preserves Nokse22/ascii-draw's box/line character style matrix (light, rounded, heavy, double, ascii, dashed).
- Adapts headless 2D character Canvas, intersection-aware horizontal/vertical lines, Rectangle,
  FilledRectangle, Table, Tree, and Flow/Arrow rendering without GTK dependencies.
"""

from __future__ import annotations

from typing import Any

# Character style matrix adapted directly from Nokse22/ascii-draw (src/window.py):
# [top_h, bottom_h, left_v, right_v, top_left, top_right, bottom_right, bottom_left,
#  crossing, right_intersect, left_intersect, top_intersect, bottom_intersect,
#  up_arrow, down_arrow, right_arrow, left_arrow]
ASCII_DRAW_STYLES: dict[str, list[str]] = {
    "light":   ["─", "─", "│", "│", "┌", "┐", "┘", "└", "┼", "├", "┤", "┴", "┬", "▲", "▼", "▶", "◀"],
    "dashed":  ["╶", "╶", "╎", "╎", "┌", "┐", "┘", "└", "┼", "├", "┤", "┴", "┬", "∧", "∨", ">", "<"],
    "rounded": ["─", "─", "│", "│", "╭", "╮", "╯", "╰", "┼", "├", "┤", "┴", "┬", "▲", "▼", ">", "<"],
    "heavy":   ["━", "━", "┃", "┃", "┏", "┓", "┛", "┗", "╋", "┣", "┫", "┻", "┳", "▲", "▼", "▶", "◀"],
    "double":  ["═", "═", "║", "║", "╔", "╗", "╝", "╚", "╬", "╠", "╣", "╩", "╦", "A", "V", ">", "<"],
    "ascii":   ["-", "-", "|", "|", "+", "+", "+", "+", "+", "+", "+", "+", "+", "^", "v", ">", "<"],
}

# Compact 5-row monospace block glyph font for banner mode (zero external pyfiglet required)
_BLOCK_FONT: dict[str, tuple[str, str, str, str, str]] = {
    "A": (" ███ ", "█   █", "█████", "█   █", "█   █"),
    "B": ("████ ", "█   █", "████ ", "█   █", "████ "),
    "C": (" ████", "█    ", "█    ", "█    ", " ████"),
    "D": ("████ ", "█   █", "█   █", "█   █", "████ "),
    "E": ("█████", "█    ", "████ ", "█    ", "█████"),
    "F": ("█████", "█    ", "████ ", "█    ", "█    "),
    "G": (" ████", "█    ", "█  ██", "█   █", " ████"),
    "H": ("█   █", "█   █", "█████", "█   █", "█   █"),
    "I": ("█████", "  █  ", "  █  ", "  █  ", "█████"),
    "J": ("█████", "    █", "    █", "█   █", " ███ "),
    "K": ("█   █", "█  █ ", "███  ", "█  █ ", "█   █"),
    "L": ("█    ", "█    ", "█    ", "█    ", "█████"),
    "M": ("█   █", "██ ██", "█ █ █", "█   █", "█   █"),
    "N": ("█   █", "██  █", "█ █ █", "█  ██", "█   █"),
    "O": (" ███ ", "█   █", "█   █", "█   █", " ███ "),
    "P": ("████ ", "█   █", "████ ", "█    ", "█    "),
    "Q": (" ███ ", "█   █", "█ █ █", "█  █ ", " ██ █"),
    "R": ("████ ", "█   █", "████ ", "█  █ ", "█   █"),
    "S": (" ████", "█    ", " ███ ", "    █", "████ "),
    "T": ("█████", "  █  ", "  █  ", "  █  ", "  █  "),
    "U": ("█   █", "█   █", "█   █", "█   █", " ███ "),
    "V": ("█   █", "█   █", "█   █", " █ █ ", "  █  "),
    "W": ("█   █", "█   █", "█ █ █", "██ ██", "█   █"),
    "X": ("█   █", " █ █ ", "  █  ", " █ █ ", "█   █"),
    "Y": ("█   █", " █ █ ", "  █  ", "  █  ", "  █  "),
    "Z": ("█████", "   █ ", "  █  ", " █   ", "█████"),
    "0": (" ███ ", "█  ██", "█ █ █", "██  █", " ███ "),
    "1": ("  █  ", " ██  ", "  █  ", "  █  ", "█████"),
    "2": ("████ ", "    █", " ███ ", "█    ", "█████"),
    "3": ("████ ", "    █", " ███ ", "    █", "████ "),
    "4": ("█   █", "█   █", "█████", "    █", "    █"),
    "5": ("█████", "█    ", "████ ", "    █", "████ "),
    "6": (" ████", "█    ", "████ ", "█   █", " ███ "),
    "7": ("█████", "   █ ", "  █  ", " █   ", " █   "),
    "8": (" ███ ", "█   █", " ███ ", "█   █", " ███ "),
    "9": (" ███ ", "█   █", " ████", "    █", "████ "),
    "-": ("     ", "     ", "█████", "     ", "     "),
    "_": ("     ", "     ", "     ", "     ", "█████"),
    "!": ("  █  ", "  █  ", "  █  ", "     ", "  █  "),
    ".": ("     ", "     ", "     ", "     ", "  █  "),
    " ": ("   ", "   ", "   ", "   ", "   "),
}


class AsciiCanvas:
    """Headless 2D character canvas adapted from Nokse22/ascii-draw Canvas."""

    def __init__(self, width: int, height: int, style: str = "light") -> None:
        self.width = max(4, min(160, int(width)))
        self.height = max(3, min(80, int(height)))
        self.style_name = style.lower() if style and style.lower() in ASCII_DRAW_STYLES else "light"
        self.s = ASCII_DRAW_STYLES[self.style_name]
        self.grid: list[list[str]] = [[" " for _ in range(self.width)] for _ in range(self.height)]

    def get_char_at(self, x: int, y: int) -> str:
        if 0 <= x < self.width and 0 <= y < self.height:
            return self.grid[y][x]
        return " "

    def set_char_at(self, x: int, y: int, ch: str) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.grid[y][x] = ch[0] if ch else " "

    def horizontal_line(self, y: int, start_x: int, length: int, ch: str | None = None) -> None:
        glyph = ch or self.s[0]
        if length < 0:
            start_x += length
            length = -length
        for dx in range(length):
            x = start_x + dx
            prev = self.get_char_at(x, y)
            if prev in (self.s[2], self.s[3]) and self.s[8] != " ":
                self.set_char_at(x, y, self.s[8])
            else:
                self.set_char_at(x, y, glyph)

    def vertical_line(self, x: int, start_y: int, length: int, ch: str | None = None) -> None:
        glyph = ch or self.s[2]
        if length < 0:
            start_y += length
            length = -length
        for dy in range(length):
            y = start_y + dy
            prev = self.get_char_at(x, y)
            if prev in (self.s[0], self.s[1]) and self.s[8] != " ":
                self.set_char_at(x, y, self.s[8])
            else:
                self.set_char_at(x, y, glyph)

    def draw_rectangle(self, x: int, y: int, width: int, height: int) -> None:
        if width < 2 or height < 2:
            return
        self.horizontal_line(y, x + 1, width - 2, self.s[0])
        self.horizontal_line(y + height - 1, x + 1, width - 2, self.s[1])
        self.vertical_line(x, y + 1, height - 2, self.s[2])
        self.vertical_line(x + width - 1, y + 1, height - 2, self.s[3])
        self.set_char_at(x, y, self.s[4])
        self.set_char_at(x + width - 1, y, self.s[5])
        self.set_char_at(x + width - 1, y + height - 1, self.s[6])
        self.set_char_at(x, y + height - 1, self.s[7])

    def fill_area(self, x: int, y: int, width: int, height: int, fill_char: str = " ") -> None:
        glyph = fill_char[0] if fill_char else " "
        for yy in range(y, y + height):
            for xx in range(x, x + width):
                self.set_char_at(xx, yy, glyph)

    def draw_text(self, x: int, y: int, text: str, transparent: bool = False) -> None:
        for row_idx, line in enumerate(text.splitlines()):
            for col_idx, ch in enumerate(line):
                if transparent and ch == " ":
                    continue
                self.set_char_at(x + col_idx, y + row_idx, ch)

    def render(self) -> str:
        lines = ["".join(row).rstrip() for row in self.grid]
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)


def draw_box(text: str, style: str = "light", padding_x: int = 2, padding_y: int = 1, fill_char: str = " ") -> str:
    """Draw a bordered ASCII/Unicode box around text lines."""
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()] or ["Empty"]
    inner_w = max(len(ln) for ln in lines)
    pad_x = max(1, min(6, int(padding_x)))
    pad_y = max(0, min(3, int(padding_y)))
    width = inner_w + pad_x * 2 + 2
    height = len(lines) + pad_y * 2 + 2

    canvas = AsciiCanvas(width, height, style=style)
    if fill_char and fill_char != " ":
        canvas.fill_area(1, 1, width - 2, height - 2, fill_char=fill_char)
    canvas.draw_rectangle(0, 0, width, height)
    for idx, ln in enumerate(lines):
        canvas.draw_text(1 + pad_x, 1 + pad_y + idx, ln, transparent=(fill_char not in ("", " ")))
    return canvas.render()


def draw_table(
    rows: list[list[str]],
    style: str = "light",
    divided: str = "header",
) -> str:
    """Render an aligned table adapted from Nokse22/ascii-draw Table.draw_table."""
    clean_rows = [[str(c).strip() for c in r] for r in rows if r]
    if not clean_rows:
        return draw_box("Empty Table", style=style)

    col_count = max(len(r) for r in clean_rows)
    norm_rows = [r + [""] * (col_count - len(r)) for r in clean_rows]
    col_widths = [max(max(len(r[c]) for r in norm_rows), 1) + 2 for c in range(col_count)]

    total_w = 1 + sum(w + 1 for w in col_widths)
    mode = (divided or "header").strip().lower()
    if mode == "all":
        total_h = 1 + len(norm_rows) * 2
    elif mode == "header" and len(norm_rows) > 1:
        total_h = 3 + len(norm_rows)
    else:
        total_h = 2 + len(norm_rows)

    canvas = AsciiCanvas(total_w, total_h, style=style)
    s = canvas.s
    canvas.draw_rectangle(0, 0, total_w, total_h)

    # Vertical column dividers + top/bottom intersections
    x = 0
    for c in range(col_count - 1):
        x += col_widths[c] + 1
        canvas.vertical_line(x, 1, total_h - 2, s[3])
        canvas.set_char_at(x, 0, s[12])
        canvas.set_char_at(x, total_h - 1, s[11])

    # Horizontal dividers & cell text
    y = 1
    for row_idx, row in enumerate(norm_rows):
        x = 1
        for col_idx, cell in enumerate(row):
            canvas.draw_text(x + 1, y, cell)
            x += col_widths[col_idx] + 1
        y += 1

        need_divider = (
            row_idx < len(norm_rows) - 1
            and (mode == "all" or (mode == "header" and row_idx == 0))
        )
        if need_divider:
            canvas.horizontal_line(y, 1, total_w - 2, s[0])
            canvas.set_char_at(0, y, s[9])
            canvas.set_char_at(total_w - 1, y, s[10])
            x_div = 0
            for c in range(col_count - 1):
                x_div += col_widths[c] + 1
                canvas.set_char_at(x_div, y, s[8])
            y += 1

    return canvas.render()


def draw_tree(tree_text: str, style: str = "light") -> str:
    """Render an indented hierarchy into a box-drawn tree adapted from Nokse22/ascii-draw Tree."""
    raw_lines = [ln.rstrip() for ln in (tree_text or "").splitlines() if ln.strip()]
    if not raw_lines:
        return draw_box("Empty Tree", style=style)

    # Parse indentation into normalized levels
    indent_stack: list[int] = []
    nodes: list[tuple[int, str]] = []
    for ln in raw_lines:
        stripped = ln.lstrip(" \t")
        spaces = len(ln) - len(stripped)
        if not indent_stack:
            indent_stack.append(spaces)
            level = 0
        elif spaces > indent_stack[-1]:
            indent_stack.append(spaces)
            level = len(indent_stack) - 1
        else:
            while len(indent_stack) > 1 and spaces < indent_stack[-1]:
                indent_stack.pop()
            level = len(indent_stack) - 1
        nodes.append((level, stripped))

    s = ASCII_DRAW_STYLES[style.lower() if style and style.lower() in ASCII_DRAW_STYLES else "light"]
    vert = s[2]
    branch = f"{s[9]}{s[0]}{s[0]} "
    last_branch = f"{s[7]}{s[0]}{s[0]} "

    out_lines: list[str] = []
    for idx, (lvl, label) in enumerate(nodes):
        if lvl == 0:
            out_lines.append(label)
            continue
        # Determine whether any subsequent node at same level precedes an ancestor level < lvl
        has_next_sibling = False
        for nxt_lvl, _ in nodes[idx + 1 :]:
            if nxt_lvl < lvl:
                break
            if nxt_lvl == lvl:
                has_next_sibling = True
                break

        prefix_parts: list[str] = []
        for anc_lvl in range(1, lvl):
            anc_has_sibling = False
            for nxt_lvl, _ in nodes[idx + 1 :]:
                if nxt_lvl < anc_lvl:
                    break
                if nxt_lvl == anc_lvl:
                    anc_has_sibling = True
                    break
            prefix_parts.append(f"{vert}   " if anc_has_sibling else "    ")
        connector = branch if has_next_sibling else last_branch
        out_lines.append("".join(prefix_parts) + connector + label)

    return "\n".join(out_lines)


def draw_flow(nodes: list[str], style: str = "rounded", direction: str = "horizontal") -> str:
    """Render connected flowchart boxes with Nokse22/ascii-draw arrows."""
    labels = [str(n).strip() for n in nodes if str(n).strip()]
    if not labels:
        return draw_box("Flow", style=style)
    if len(labels) == 1:
        return draw_box(labels[0], style=style, padding_y=0)

    s_name = style.lower() if style and style.lower() in ASCII_DRAW_STYLES else "rounded"
    s = ASCII_DRAW_STYLES[s_name]
    horiz_dir = (direction or "horizontal").strip().lower() != "vertical"

    if horiz_dir:
        box_w = [len(lbl) + 4 for lbl in labels]
        conn_w = 4
        total_w = sum(box_w) + conn_w * (len(labels) - 1)
        canvas = AsciiCanvas(total_w, 3, style=s_name)
        x = 0
        for idx, lbl in enumerate(labels):
            w = box_w[idx]
            canvas.draw_rectangle(x, 0, w, 3)
            canvas.draw_text(x + 2, 1, lbl)
            if idx < len(labels) - 1:
                cx = x + w
                canvas.horizontal_line(1, cx, conn_w - 1, s[0])
                canvas.set_char_at(cx + conn_w - 1, 1, s[15])
            x += w + conn_w
        return canvas.render()

    # Vertical top-to-bottom flow
    max_w = max(len(lbl) + 4 for lbl in labels)
    total_h = len(labels) * 3 + (len(labels) - 1) * 2
    canvas = AsciiCanvas(max_w, total_h, style=s_name)
    mid_x = max_w // 2
    y = 0
    for idx, lbl in enumerate(labels):
        w = len(lbl) + 4
        bx = (max_w - w) // 2
        canvas.draw_rectangle(bx, y, w, 3)
        canvas.draw_text(bx + 2, y + 1, lbl)
        if idx < len(labels) - 1:
            canvas.set_char_at(mid_x, y + 3, s[2])
            canvas.set_char_at(mid_x, y + 4, s[14])
        y += 5
    return canvas.render()


def draw_banner(text: str) -> str:
    """Render compact 5-row uppercase block banner text."""
    clean = (text or "JARVIS").strip().upper()[:24]
    rows = ["", "", "", "", ""]
    for idx, ch in enumerate(clean):
        glyph = _BLOCK_FONT.get(ch, _BLOCK_FONT[" "])
        sep = " " if idx > 0 else ""
        for r in range(5):
            rows[r] += sep + glyph[r]
    return "\n".join(line.rstrip() for line in rows)


def run_ascii_draw(args: dict[str, Any]) -> dict[str, Any]:
    """Unified entry point for the `ascii_draw` MCP tool."""
    mode = str(args.get("mode") or "box").strip().lower()
    style = str(args.get("style") or "rounded").strip().lower()
    if style not in ASCII_DRAW_STYLES:
        style = "rounded"

    content = str(args.get("text") or args.get("content") or "").strip()

    if mode in ("box", "rectangle"):
        art = draw_box(content or "Box", style=style)
    elif mode in ("filled_box", "filled_rectangle", "filled"):
        fill_char = str(args.get("fill_char") or "░")[:1]
        art = draw_box(content or "Filled", style=style, fill_char=fill_char)
    elif mode == "table":
        raw_rows = args.get("rows")
        parsed_rows: list[list[str]] = []
        if isinstance(raw_rows, list):
            for r in raw_rows:
                if isinstance(r, list):
                    parsed_rows.append([str(c) for c in r])
                elif isinstance(r, str):
                    parsed_rows.append([c.strip() for c in r.split("|")])
        elif content:
            for ln in content.splitlines():
                sep = "|" if "|" in ln else ","
                parsed_rows.append([c.strip() for c in ln.split(sep)])
        divided = str(args.get("divided") or "header").strip().lower()
        art = draw_table(parsed_rows, style=style, divided=divided)
    elif mode == "tree":
        if not content and isinstance(args.get("items"), list):
            content = "\n".join(str(x) for x in args["items"])
        art = draw_tree(content or "root\n  child_a\n  child_b", style=style)
    elif mode in ("flow", "flowchart", "diagram"):
        raw_nodes = args.get("nodes")
        if isinstance(raw_nodes, list):
            node_list = [str(n).strip() for n in raw_nodes if str(n).strip()]
        else:
            sep = "->" if "->" in content else ("," if "," in content else "\n")
            node_list = [part.strip() for part in content.split(sep) if part.strip()]
        direction = str(args.get("direction") or "horizontal").strip().lower()
        art = draw_flow(node_list, style=style, direction=direction)
    elif mode in ("banner", "figlet", "text"):
        art = draw_banner(content or "JARVIS")
    else:
        raise ValueError(
            f"Unsupported ascii_draw mode '{mode}'. Use 'box', 'filled_box', 'table', 'tree', 'flow', or 'banner'."
        )

    return {
        "source_type": "ascii_draw",
        "mode": mode,
        "style": style,
        "ascii_art": art,
        "lines": len(art.splitlines()),
        "detail": f"Rendered {mode} ASCII diagram ({style} style).",
    }
