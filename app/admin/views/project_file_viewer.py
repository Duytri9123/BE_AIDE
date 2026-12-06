from __future__ import annotations

import csv
import hashlib
import html
import math
import os
from pathlib import Path
from typing import Any

import ezdxf

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}
CAD_EXTS = {".dxf", ".dwg"}
SHEET_EXTS = {".xlsx", ".xlsm", ".csv"}
TEXT_EXTS = {".txt", ".md", ".json", ".log", ".yaml", ".yml"}

_ACI_COLORS = {
    1: "#f87171",
    2: "#facc15",
    3: "#4ade80",
    4: "#22d3ee",
    5: "#60a5fa",
    6: "#e879f9",
    7: "#e2e8f0",
    8: "#94a3b8",
    9: "#cbd5e1",
}


def resolve_project_file_path(project_file: Any) -> Path | None:
    """Resolve stored ProjectFile.file_path to an existing file on disk."""
    raw_path = getattr(project_file, "file_path", "") or ""
    if not raw_path:
        return None
    clean_path = raw_path.replace("\\", "/")
    if clean_path.startswith("BE_AIDE/"):
        clean_path = clean_path[8:]

    app_dir = Path(__file__).resolve().parents[2]
    be_dir = app_dir.parent
    repo_dir = be_dir.parent
    pid = str(getattr(project_file, "project_id", "") or "")

    candidates = [
        Path(raw_path),
        Path(clean_path),
        be_dir / clean_path,
        be_dir / raw_path,
        repo_dir / raw_path,
        repo_dir / "BE_AIDE" / clean_path,
        Path("BE_AIDE") / raw_path,
        Path("BE_AIDE") / clean_path,
    ]
    if pid:
        base = os.path.basename(raw_path)
        candidates.extend([
            be_dir / "storage" / "projects" / pid / base,
            repo_dir / "BE_AIDE" / "storage" / "projects" / pid / base,
        ])

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def classify_file_kind(filename: str, file_type: str = "") -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in IMAGE_EXTS or (file_type or "").startswith("image/"):
        return "image"
    if ext == ".pdf" or file_type == "application/pdf":
        return "pdf"
    if ext in CAD_EXTS:
        return "cad"
    if ext in SHEET_EXTS:
        return "spreadsheet"
    if ext in TEXT_EXTS or (file_type or "").startswith("text/"):
        return "text"
    return "other"


def media_type_for_file(filename: str, stored_type: str = "") -> str:
    ext = Path(filename or "").suffix.lower()
    mapping = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".svg": "image/svg+xml",
        ".txt": "text/plain; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".csv": "text/csv; charset=utf-8",
    }
    return mapping.get(ext) or stored_type or "application/octet-stream"


def find_cached_dxf_for_dwg(source: Path) -> Path | None:
    if source.suffix.lower() != ".dwg" or not source.is_file():
        return None
    folder = source.parent / ".cad-analysis"
    if not folder.is_dir():
        return None
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    matches = sorted(folder.glob(f"*__converted_{digest}.dxf"))
    return matches[0] if matches and matches[0].is_file() else None


def _entity_color(entity: Any) -> str:
    try:
        aci = int(getattr(entity.dxf, "color", 7) or 7)
    except (TypeError, ValueError):
        aci = 7
    if aci in _ACI_COLORS:
        return _ACI_COLORS[aci]
    return "#cbd5e1"


def render_dxf_fast_svg(dxf_path: Path, max_shapes: int = 16000) -> str:
    """Fast wireframe SVG preview for DXF files with disk cache."""
    digest = hashlib.sha256(dxf_path.read_bytes()).hexdigest()[:12]
    cache_dir = dxf_path.parent / ".cad-analysis" if dxf_path.parent.name != ".cad-analysis" else dxf_path.parent
    cache_svg = cache_dir / f"{dxf_path.stem}__preview_{digest}.svg"
    if cache_svg.is_file():
        return cache_svg.read_text(encoding="utf-8")

    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()
    shapes: list[tuple[str, str, list[tuple[float, float]] | tuple[float, float, float] | tuple[float, float, str]]] = []
    xs: list[float] = []
    ys: list[float] = []

    def add_pt(x: float, y: float) -> None:
        if math.isfinite(x) and math.isfinite(y):
            xs.append(x)
            ys.append(y)

    def collect(entities: Any, depth: int = 0) -> None:
        for ent in entities:
            if len(shapes) >= max_shapes:
                return
            kind = ent.dxftype()
            color = _entity_color(ent)
            try:
                if kind == "LINE":
                    s, e = ent.dxf.start, ent.dxf.end
                    add_pt(s.x, s.y)
                    add_pt(e.x, e.y)
                    shapes.append(("poly", color, [(s.x, s.y), (e.x, e.y)]))
                elif kind == "LWPOLYLINE":
                    pts = [(float(p[0]), float(p[1])) for p in ent.get_points("xy")]
                    if getattr(ent, "closed", False) and len(pts) > 1:
                        pts.append(pts[0])
                    if len(pts) >= 2:
                        for x, y in pts:
                            add_pt(x, y)
                        shapes.append(("poly", color, pts))
                elif kind == "POLYLINE":
                    pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in ent.vertices]
                    if getattr(ent, "is_closed", False) and len(pts) > 1:
                        pts.append(pts[0])
                    if len(pts) >= 2:
                        for x, y in pts:
                            add_pt(x, y)
                        shapes.append(("poly", color, pts))
                elif kind == "CIRCLE":
                    c = ent.dxf.center
                    r = abs(float(ent.dxf.radius))
                    add_pt(c.x - r, c.y - r)
                    add_pt(c.x + r, c.y + r)
                    shapes.append(("circle", color, (c.x, c.y, r)))
                elif kind == "ARC":
                    c = ent.dxf.center
                    r = abs(float(ent.dxf.radius))
                    a0 = math.radians(float(ent.dxf.start_angle))
                    a1 = math.radians(float(ent.dxf.end_angle))
                    if a1 < a0:
                        a1 += 2 * math.pi
                    steps = max(8, min(24, int((a1 - a0) / (math.pi / 12))))
                    pts = [(c.x + r * math.cos(a0 + (a1 - a0) * i / steps), c.y + r * math.sin(a0 + (a1 - a0) * i / steps)) for i in range(steps + 1)]
                    for x, y in pts:
                        add_pt(x, y)
                    shapes.append(("poly", color, pts))
                elif kind in {"TEXT", "MTEXT"}:
                    ins = ent.dxf.insert
                    raw_txt = ent.dxf.text if kind == "TEXT" else ent.plain_text()
                    txt = (raw_txt or "").strip().splitlines()[0][:60] if raw_txt else ""
                    if txt:
                        add_pt(ins.x, ins.y)
                        shapes.append(("text", color, (ins.x, ins.y, txt)))
                elif kind == "INSERT" and depth < 3:
                    collect(ent.virtual_entities(), depth + 1)
            except Exception:
                continue

    collect(msp)

    if not xs or not ys:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 320">'
            '<rect width="800" height="320" fill="#0f172a"/>'
            '<text x="400" y="160" text-anchor="middle" fill="#94a3b8" font-size="14" font-family="sans-serif">'
            'Bản vẽ không có đối tượng hình học trong Model Space.</text></svg>'
        )

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 1.0)
    span_y = max(max_y - min_y, 1.0)

    target_w = 1200.0
    target_h = max(420.0, min(900.0, target_w * (span_y / span_x)))
    pad = 28.0
    scale = min((target_w - 2 * pad) / span_x, (target_h - 2 * pad) / span_y)
    off_x = (target_w - span_x * scale) / 2.0
    off_y = (target_h - span_y * scale) / 2.0

    def tx(x: float) -> float:
        return off_x + (x - min_x) * scale

    def ty(y: float) -> float:
        return target_h - off_y - (y - min_y) * scale

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {target_w:.0f} {target_h:.0f}">',
        f'<rect width="{target_w:.0f}" height="{target_h:.0f}" fill="#0f172a"/>',
    ]
    for kind, color, data in shapes:
        if kind == "poly":
            pts_str = " ".join(f"{tx(px):.1f},{ty(py):.1f}" for px, py in data)  # type: ignore[arg-type]
            parts.append(f'<polyline points="{pts_str}" fill="none" stroke="{color}" stroke-width="0.9" stroke-linecap="round" stroke-linejoin="round"/>')
        elif kind == "circle":
            cx, cy, r = data  # type: ignore[misc]
            parts.append(f'<circle cx="{tx(cx):.1f}" cy="{ty(cy):.1f}" r="{max(0.8, r * scale):.1f}" fill="none" stroke="{color}" stroke-width="0.9"/>')
        elif kind == "text":
            px, py, txt = data  # type: ignore[misc]
            parts.append(f'<text x="{tx(px):.1f}" y="{ty(py):.1f}" fill="#cbd5e1" font-size="9" font-family="monospace">{html.escape(str(txt))}</text>')
    parts.append("</svg>")
    svg_text = "".join(parts)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_svg.write_text(svg_text, encoding="utf-8")
    except OSError:
        pass
    return svg_text


def build_spreadsheet_preview(path: Path) -> dict[str, Any]:
    ext = path.suffix.lower()
    if ext == ".csv":
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            rows = [row[:20] for _, row in zip(range(40), csv.reader(handle))]
        return {"sheets": [{"name": path.name, "rows": rows}]}

    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheets = []
        for title in wb.sheetnames[:3]:
            ws = wb[title]
            rows = []
            for idx, row in enumerate(ws.iter_rows(max_row=40, max_col=20, values_only=True)):
                if idx >= 40:
                    break
                rows.append(["" if v is None else str(v) for v in row])
            sheets.append({"name": title, "rows": rows})
        return {"sheets": sheets}
    finally:
        wb.close()


def build_text_preview(path: Path) -> str:
    raw = path.read_bytes()[:32768]
    return raw.decode("utf-8-sig", errors="replace")
