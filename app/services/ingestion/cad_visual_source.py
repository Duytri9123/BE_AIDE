"""Render a CAD overview or true zoom using relative source viewports."""
import hashlib
import json
import threading
from pathlib import Path
from app.services.ingestion.cad_source_evidence import cad_evidence

_RENDER_LOCK=threading.RLock()


def render_schematic_source(file_path, region=None):
    import ezdxf
    from ezdxf import bbox, select
    from ezdxf.addons.drawing import RenderContext, Frontend
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.addons.drawing.config import Configuration, ColorPolicy, BackgroundPolicy
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    source=Path(file_path)
    evidence=cad_evidence(source,region)
    bounds=evidence.get('view_bounds')
    if not bounds:return None
    key=hashlib.sha256(json.dumps([region, [round(float(v), 2) for v in bounds]]).encode()).hexdigest()[:12]
    output=source.parent/'.cad-analysis'/(source.stem+'-sld-v8-'+key+'.png')
    if output.is_file() and output.stat().st_mtime_ns>=source.stat().st_mtime_ns:return str(output)
    left,bottom,right,top=bounds
    width=max(right-left,1);height=max(top-bottom,1)
    with _RENDER_LOCK:
        doc=ezdxf.readfile(source)
        fig=Figure(figsize=(20*width/max(width,height),20*height/max(width,height)),dpi=180)
        FigureCanvasAgg(fig);ax=fig.add_axes([0,0,1,1])
        config=Configuration(color_policy=ColorPolicy.BLACK,background_policy=BackgroundPolicy.WHITE,min_lineweight=1.0)
        layout=doc.modelspace()
        from app.services.ingestion.cad_viewports import overlapping_entities
        selected=overlapping_entities(doc,(left,bottom,right,top))
        handles={entity.dxf.handle for entity in selected}
        Frontend(RenderContext(doc),MatplotlibBackend(ax,adjust_figure=False),config=config).draw_layout(
            layout,finalize=True,filter_func=lambda entity: entity.dxf.handle in handles)
        ax.set_xlim(left,right);ax.set_ylim(bottom,top);ax.set_aspect('equal',adjustable='box');ax.axis('off')
        output.parent.mkdir(parents=True,exist_ok=True)
        temp=output.with_name(output.stem+'.tmp.png')
        fig.savefig(temp,dpi=180,facecolor='white');fig.clear();temp.replace(output)
    return str(output)


def render_discovery_schematic(file_path, region=None, long_side=2400, max_shapes=50000):
    """Fast CAD->SVG->PyMuPDF PNG render for panel region discovery with exact view_bounds mapping."""
    import html
    import math
    import ezdxf
    import pymupdf
    from app.services.ingestion.cad_viewports import overlapping_entities

    source = Path(file_path)
    evidence = cad_evidence(source, region)
    bounds = evidence.get('view_bounds')
    if not bounds:
        return None
    key = hashlib.sha256(json.dumps([region, [round(float(v), 2) for v in bounds]]).encode()).hexdigest()[:12]
    cache_dir = source.parent if source.parent.name == '.cad-analysis' else source.parent / '.cad-analysis'
    output = cache_dir / f'{source.stem}-discovery-v1-{key}.png'
    if output.is_file() and output.stat().st_mtime_ns >= source.stat().st_mtime_ns:
        return str(output)

    left, bottom, right, top = bounds
    span_x = max(right - left, 1.0)
    span_y = max(top - bottom, 1.0)
    svg_w = long_side * span_x / max(span_x, span_y)
    svg_h = long_side * span_y / max(span_x, span_y)
    scale_x = svg_w / span_x
    scale_y = svg_h / span_y
    scale = min(scale_x, scale_y)
    stroke_w = max(0.9, min(svg_w, svg_h) * 0.0011)

    def sx(x):
        return (x - left) * scale_x

    def sy(y):
        return (top - y) * scale_y

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.2f} {svg_h:.2f}" '
        f'width="{svg_w:.0f}" height="{svg_h:.0f}">',
        f'<rect width="{svg_w:.2f}" height="{svg_h:.2f}" fill="#ffffff"/>',
    ]
    shape_count = 0

    def collect(entities, depth=0):
        nonlocal shape_count
        for ent in entities:
            if shape_count >= max_shapes:
                return
            kind = ent.dxftype()
            try:
                if kind == 'LINE':
                    s, e = ent.dxf.start, ent.dxf.end
                    if math.isfinite(s.x) and math.isfinite(s.y) and math.isfinite(e.x) and math.isfinite(e.y):
                        parts.append(
                            f'<line x1="{sx(s.x):.1f}" y1="{sy(s.y):.1f}" '
                            f'x2="{sx(e.x):.1f}" y2="{sy(e.y):.1f}" '
                            f'stroke="#0f172a" stroke-width="{stroke_w:.2f}" stroke-linecap="round"/>'
                        )
                        shape_count += 1
                elif kind == 'LWPOLYLINE':
                    pts = [(float(p[0]), float(p[1])) for p in ent.get_points('xy')]
                    if getattr(ent, 'closed', False) and len(pts) > 1:
                        pts.append(pts[0])
                    if len(pts) >= 2:
                        pts_str = ' '.join(f'{sx(px):.1f},{sy(py):.1f}' for px, py in pts if math.isfinite(px) and math.isfinite(py))
                        if pts_str:
                            parts.append(
                                f'<polyline points="{pts_str}" fill="none" stroke="#0f172a" '
                                f'stroke-width="{stroke_w:.2f}" stroke-linecap="round" stroke-linejoin="round"/>'
                            )
                            shape_count += 1
                elif kind == 'POLYLINE':
                    pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in ent.vertices]
                    if getattr(ent, 'is_closed', False) and len(pts) > 1:
                        pts.append(pts[0])
                    if len(pts) >= 2:
                        pts_str = ' '.join(f'{sx(px):.1f},{sy(py):.1f}' for px, py in pts if math.isfinite(px) and math.isfinite(py))
                        if pts_str:
                            parts.append(
                                f'<polyline points="{pts_str}" fill="none" stroke="#0f172a" '
                                f'stroke-width="{stroke_w:.2f}" stroke-linecap="round" stroke-linejoin="round"/>'
                            )
                            shape_count += 1
                elif kind == 'CIRCLE':
                    c = ent.dxf.center
                    r = abs(float(ent.dxf.radius))
                    if math.isfinite(c.x) and math.isfinite(c.y) and math.isfinite(r):
                        parts.append(
                            f'<circle cx="{sx(c.x):.1f}" cy="{sy(c.y):.1f}" '
                            f'r="{max(0.8, r * scale):.1f}" fill="none" stroke="#0f172a" stroke-width="{stroke_w:.2f}"/>'
                        )
                        shape_count += 1
                elif kind == 'ARC':
                    c = ent.dxf.center
                    r = abs(float(ent.dxf.radius))
                    a0 = math.radians(float(ent.dxf.start_angle))
                    a1 = math.radians(float(ent.dxf.end_angle))
                    if a1 < a0:
                        a1 += 2 * math.pi
                    steps = max(6, min(20, int((a1 - a0) / (math.pi / 10))))
                    pts = [
                        (c.x + r * math.cos(a0 + (a1 - a0) * i / steps), c.y + r * math.sin(a0 + (a1 - a0) * i / steps))
                        for i in range(steps + 1)
                    ]
                    pts_str = ' '.join(f'{sx(px):.1f},{sy(py):.1f}' for px, py in pts if math.isfinite(px) and math.isfinite(py))
                    if pts_str:
                        parts.append(f'<polyline points="{pts_str}" fill="none" stroke="#0f172a" stroke-width="{stroke_w:.2f}"/>')
                        shape_count += 1
                elif kind == 'ELLIPSE':
                    c = ent.dxf.center
                    major = ent.dxf.major_axis
                    ratio = float(getattr(ent.dxf, 'ratio', 1.0) or 1.0)
                    rx = math.hypot(major.x, major.y)
                    ry = rx * abs(ratio)
                    if math.isfinite(c.x) and math.isfinite(c.y) and rx > 0 and ry > 0:
                        ang = math.degrees(math.atan2(major.y, major.x))
                        cx, cy = sx(c.x), sy(c.y)
                        rot_attr = f' transform="rotate({-ang:.1f} {cx:.1f} {cy:.1f})"' if abs(ang) > 0.5 else ''
                        parts.append(
                            f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx * scale_x:.1f}" ry="{ry * scale_y:.1f}"'
                            f'{rot_attr} fill="none" stroke="#0f172a" stroke-width="{stroke_w:.2f}"/>'
                        )
                        shape_count += 1
                elif kind in {'TEXT', 'MTEXT', 'ATTRIB'}:
                    ins = ent.dxf.insert
                    raw_txt = ent.plain_text() if kind == 'MTEXT' else getattr(ent.dxf, 'text', '')
                    txt = ' '.join((raw_txt or '').strip().splitlines())[:80]
                    if txt and math.isfinite(ins.x) and math.isfinite(ins.y):
                        raw_h = float(getattr(ent.dxf, 'height', 0) or getattr(ent.dxf, 'char_height', 0) or 0) * scale
                        font_px = max(7.0, min(26.0, raw_h if raw_h > 0 else 10.0))
                        px, py = sx(ins.x), sy(ins.y)
                        rot = float(getattr(ent.dxf, 'rotation', 0) or 0)
                        rot_attr = f' transform="rotate({-rot:.1f} {px:.1f} {py:.1f})"' if abs(rot) > 1.0 else ''
                        parts.append(
                            f'<text x="{px:.1f}" y="{py:.1f}" fill="#000000" font-size="{font_px:.1f}" '
                            f'font-family="sans-serif"{rot_attr}>{html.escape(txt)}</text>'
                        )
                        shape_count += 1
                elif kind == 'INSERT' and depth < 4:
                    collect(ent.virtual_entities(), depth + 1)
            except Exception:
                continue

    with _RENDER_LOCK:
        doc = ezdxf.readfile(source)
        selected = overlapping_entities(doc, (left, bottom, right, top))
        collect(selected)
        if shape_count == 0:
            return render_schematic_source(file_path, region)
        parts.append('</svg>')
        svg_bytes = ''.join(parts).encode('utf-8')
        output.parent.mkdir(parents=True, exist_ok=True)
        temp = output.with_name(output.stem + '.tmp.png')
        with pymupdf.open(stream=svg_bytes, filetype='svg') as svg_doc:
            pix = svg_doc[0].get_pixmap(alpha=False)
            pix.save(str(temp))
        temp.replace(output)
    return str(output)
