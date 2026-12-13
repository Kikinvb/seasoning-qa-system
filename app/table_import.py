import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Cell:
    text: str
    row: int
    column: int
    row_span: int = 1
    column_span: int = 1


def cell_grid(cells, height, width):
    grid = [[None] * width for _ in range(height)]
    for cell in cells:
        for row in range(cell.row, cell.row + cell.row_span):
            for column in range(cell.column, cell.column + cell.column_span):
                grid[row][column] = cell
    return grid


def table_records(grid, marked_headers=0):
    if not grid:
        return
    headers = max(1, marked_headers)
    while headers < len(grid) - 1:
        row = grid[headers - 1]
        if not any(cell and cell.row == headers - 1 and cell.column_span > 1 for cell in row):
            break
        # A header group spans columns. The next row names its child columns.
        if any(cell and re.search(r"\d[.．]\d|[≥≤]", cell.text) for cell in grid[headers]):
            break
        headers += 1
    width = len(grid[0])
    labels = []
    for column in range(width):
        segments = [" ".join(grid[row][column].text.split()) for row in range(headers) if grid[row][column]]
        labels.append(" / ".join(dict.fromkeys(filter(None, segments))) or f"第 {column + 1} 列")
    for number, row in enumerate(grid[headers:], headers + 1):
        fields = []
        for column, cell in enumerate(row):
            if cell and cell.text.strip() and cell.row >= headers and cell.column == column:
                heading = "、".join(dict.fromkeys(labels[column:column + cell.column_span]))
                fields.append((heading, cell.text.strip()))
        if fields:
            for record in split_subrows(fields):
                yield number, [f"{heading}：{' '.join(value.split())}" for heading, value in record]


NUMBER = re.compile(r"[<>≤≥=]?\s*[+−-]?\d+(?:\.\d+)?")
SUPERSCRIPT = str.maketrans("0123456789+-−", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻")


def split_subrows(fields):
    if len(fields) < 2:
        yield fields
        return
    labels = fields[0][1].splitlines()
    values = fields[1][1].splitlines()
    if (
        len(values) < 2 or len(labels) != len(values) + 1
        or not all(NUMBER.fullmatch(value.strip()) for value in values)
        or not all(re.search(r"[<>≤≥=]\s*$", label) for label in labels[1:])
    ):
        yield fields
        return
    for label, value in zip(labels[1:], values, strict=True):
        yield [(fields[0][0], f"{labels[0]} · {label}"), (fields[1][0], value), *fields[2:]]


def pdf_cell_text(page, bbox):
    import pymupdf

    flags = (pymupdf.TEXTFLAGS_RAWDICT | pymupdf.TEXT_INHIBIT_SPACES) & ~pymupdf.TEXT_PRESERVE_IMAGES
    characters = [(char["origin"], char["c"], span["size"], span["flags"])
                  for block in page.get_text("rawdict", clip=bbox, flags=flags)["blocks"]
                  for line in block.get("lines", [])
                  for span in line["spans"] for char in span["chars"]]
    lines = []
    for (x, y), char, size, flags in sorted(characters, key=lambda item: item[0][1]):
        if not lines or y - lines[-1][0] > size * .55:
            lines.append((y, []))
        lines[-1][1].append((x, y, char, size, flags))
    text_lines = []
    for _, chars in lines:
        main_size = max((size for _, _, char, size, _ in chars if char.strip()), default=0)
        baseline = max(y for _, y, _, size, _ in chars if size >= main_size)
        text = "".join(
            char.translate(SUPERSCRIPT) if flags & 1 or (
                size < main_size * .8 and baseline - y > main_size * .18
            ) else char
            for _, y, char, size, flags in sorted(chars)
        ).strip()
        if text:
            text_lines.append(text)
    return "\n".join(text_lines)


def pdf_table_grid(page, table):
    boxes = set(table.cells)
    if not boxes:
        return []
    ys = {value: index for index, value in enumerate(sorted({box[i] for box in boxes for i in (1, 3)}))}
    xs = {value: index for index, value in enumerate(sorted({box[i] for box in boxes for i in (0, 2)}))}
    cells = [Cell(pdf_cell_text(page, (x0, y0, x1, y1)), ys[y0], xs[x0], ys[y1] - ys[y0], xs[x1] - xs[x0])
             for x0, y0, x1, y1 in boxes]
    return cell_grid(cells, len(ys) - 1, len(xs) - 1)


def docx_table_grid(table):
    cells = []
    marked_headers = 0
    seen = {}
    width = len(table.columns)
    rows = [(row, row.cells) for row in table.rows]
    for number, (row, row_cells) in enumerate(rows):
        if number == marked_headers and row._tr.xpath("./w:trPr/w:tblHeader"):
            marked_headers += 1
        for column, column_cell in enumerate(row_cells, row.grid_cols_before):
            key = column_cell._tc
            if key in seen:
                continue
            seen[key] = (number, column, column_cell)
    for number, column, column_cell in seen.values():
        row_span = 1
        for next_row, next_cells in rows[number + 1:]:
            relative_column = column - next_row.grid_cols_before
            if not 0 <= relative_column < len(next_cells) or next_cells[relative_column]._tc != column_cell._tc:
                break
            row_span += 1
        cells.append(Cell(column_cell.text, number, column, row_span, column_cell.grid_span))
    return cell_grid(cells, len(rows), width), marked_headers
