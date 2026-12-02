"""A tiny PDF writer for tests: text-only pages, or a blank page, with no extra dependency."""

from __future__ import annotations


def make_pdf(lines: list[str] | None = None) -> bytes:
    """Return a one-page PDF holding `lines` as text, or a blank page when `lines` is empty."""
    text_ops = b""
    if lines:
        parts = [b"BT /F1 11 Tf 14 TL 50 740 Td"]
        for line in lines:
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            parts.append(b"(" + safe.encode("latin-1") + b") Tj T*")
        parts.append(b"ET")
        text_ops = b"\n".join(parts)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        b"<< /Length "
        + str(len(text_ops)).encode()
        + b" >>\nstream\n"
        + text_ops
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)


# One word to draw: its text, left edge and distance from the top of the page, in points.
Placed = tuple[str, float, float]
PAGE_HEIGHT = 792.0
FONT_SIZE = 8.0
# Courier is monospaced: every character is 0.6 of the font size wide.
CHAR_WIDTH = 0.6 * FONT_SIZE


def width_of(text: str) -> float:
    """Width in points of `text` in the font the generator draws with."""
    return CHAR_WIDTH * len(text)


def right_aligned(text: str, right_edge: float, top: float) -> Placed:
    """Place `text` so its right edge sits at `right_edge`, as a money column does."""
    return (text, right_edge - width_of(text), top)


def make_positioned_pdf(pages: list[list[Placed]]) -> bytes:
    """A text-only PDF with each word drawn at an exact place, one list per page.

    Deterministic: the same words give the same bytes (no dates or random ids), so a
    fixture can be rebuilt and compared. Courier keeps every word's width known.
    """
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")
    add(b"")  # the page tree, filled in once the page objects are numbered
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    page_ids: list[int] = []
    for words in pages:
        ops = []
        for text, x0, top in words:
            safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            y = PAGE_HEIGHT - top - FONT_SIZE
            ops.append(
                f"BT /F1 {FONT_SIZE} Tf 1 0 0 1 {x0:.2f} {y:.2f} Tm ({safe}) Tj ET"
            )
        stream = "\n".join(ops).encode("latin-1")
        content = add(
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )
        page_ids.append(
            add(
                (
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 {PAGE_HEIGHT:.0f}] "
                    f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {content} 0 R >>"
                ).encode()
            )
        )
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)
