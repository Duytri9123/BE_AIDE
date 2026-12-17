"""Conservative CAD block bounds and source sheet windows; never infer devices."""
import re
from ezdxf import bbox
from ezdxf.math import BoundingBox

def overlapping_entities(doc, window):
    """Cache block-local bounds before transforming instances instead of exploding each copy."""
    blocks={};active=set();cache=bbox.Cache()
    def bounds(entity):
        if entity.dxftype()!='INSERT':
            return bbox.extents([entity],fast=True,cache=cache)
        if entity.mcount > 1:
            combined=BoundingBox()
            for instance in entity.multi_insert():
                part=bounds(instance)
                if part is None:return None
                if part.has_data:combined.extend((part.extmin,part.extmax))
            return combined
        name=entity.dxf.name
        if name not in blocks:
            if name in active:return None
            active.add(name)
            block=doc.blocks.get(name)
            box=BoundingBox()
            if block:
                for child in block:
                    part=bounds(child)
                    if part is None:active.remove(name);return None
                    if part.has_data:box.extend((part.extmin,part.extmax))
            blocks[name]=box;active.remove(name)
        box=blocks[name]
        transformed=BoundingBox(entity.matrix44().transform_vertices(box.cube_vertices())) if box.has_data else BoundingBox()
        for attribute in entity.attribs:
            part=bbox.extents([attribute],fast=True,cache=cache)
            if part.has_data:transformed.extend((part.extmin,part.extmax))
        return transformed
    left,bottom,right,top=window
    result=[]
    for entity in doc.modelspace():
        try:box=bounds(entity)
        except (ValueError,TypeError,KeyError,RecursionError):box=None
        # Unknown geometry is retained rather than silently discarded.
        if box is None or (box.has_data and box.extmin.x<=right and box.extmax.x>=left and box.extmin.y<=top and box.extmax.y>=bottom):
            result.append(entity)
    return result

def schematic_sheet_windows(doc, labels, world_bounds):
    from app.services.ingestion.cad_source_evidence import plain,region_normalized
    titles=[r for r in labels if 'SO DO NGUYEN LY' in plain(r['text']) or 'SINGLE LINE' in plain(r['text'])]
    electrical=[r for r in labels if re.match(r'^(?:MCCB|MCB|RCBO|RCCB|ACB)(?:\b|[-])',plain(r['text']).strip())]
    if not electrical:return []
    rectangles={};candidates=[]
    if titles:
        for insert in doc.modelspace().query('INSERT'):
            name=insert.dxf.name
            if name not in rectangles:
                rectangles[name]=[]
                block=doc.blocks.get(name)
                if block:
                    for poly in block.query('LWPOLYLINE'):
                        if not poly.closed or len(poly) not in (4,5) or any(p[0] for p in poly.get_points('b')):continue
                        points=list(poly.get_points('xy'))
                        xs=sorted({round(p[0],6) for p in points});ys=sorted({round(p[1],6) for p in points})
                        if len(xs)==2 and len(ys)==2 and xs[1]>xs[0] and ys[1]>ys[0]:
                            rectangles[name].append([(x,y,0) for x,y in points])
            for rectangle in rectangles[name]:
                box=BoundingBox(insert.matrix44().transform_vertices(rectangle))
                window=[box.extmin.x,box.extmin.y,box.extmax.x,box.extmax.y]
                inside=lambda r:window[0]<=r['x']<=window[2] and window[1]<=r['y']<=window[3]
                if any(inside(t) for t in titles) and any(inside(r) for r in electrical):candidates.append(window)
        chosen=[]
        for title in titles:
            containing=[w for w in candidates if w[0]<=title['x']<=w[2] and w[1]<=title['y']<=w[3]]
            if containing:
                window=min(containing,key=lambda w:(w[2]-w[0])*(w[3]-w[1]))
                if window not in chosen:chosen.append(window)
            else:
                chosen=[]
                break
        if chosen:
            return [region_normalized(world_bounds,w) for w in chosen]
    # Fallback: large closed modelspace rectangular zone frames enclosing electrical labels.
    span_area = max((world_bounds[2]-world_bounds[0])*(world_bounds[3]-world_bounds[1]), 1.0)
    ms_windows=[]
    for poly in doc.modelspace().query('LWPOLYLINE'):
        if not poly.closed or len(poly) not in (4,5) or any(p[0] for p in poly.get_points('b')):
            continue
        points=list(poly.get_points('xy'))
        xs=sorted({round(p[0],3) for p in points});ys=sorted({round(p[1],3) for p in points})
        if len(xs)!=2 or len(ys)!=2 or xs[1]<=xs[0] or ys[1]<=ys[0]:
            continue
        area=(xs[1]-xs[0])*(ys[1]-ys[0])
        if area < span_area*0.04 or area > span_area*0.92:
            continue
        window=[float(xs[0]),float(ys[0]),float(xs[1]),float(ys[1])]
        elec_count=sum(1 for r in electrical if window[0]<=r['x']<=window[2] and window[1]<=r['y']<=window[3])
        if elec_count >= 3 and window not in ms_windows:
            ms_windows.append(window)
    # Keep outermost zone frames when multiple nested rectangles exist (up to 6 viewports).
    if len(ms_windows) >= 2:
        outer=[]
        for w in ms_windows:
            if not any(o is not w and o[0]<=w[0] and o[1]<=w[1] and o[2]>=w[2] and o[3]>=w[3] for o in ms_windows):
                outer.append(w)
        outer.sort(key=lambda w:(-w[3],w[0]))
        if 2 <= len(outer) <= 6:
            tightened = []
            for w in outer:
                # Trim oversized empty sky/bottom strips inside a zone frame so
                # multi-cabinet sheets render clearly instead of shrinking to the bottom.
                zone_h = max(w[3] - w[1], 1.0)
                in_w = [r for r in labels if w[0] <= r['x'] <= w[2] and w[1] <= r['y'] <= w[3]]
                elec_w = [r for r in electrical if w[0] <= r['x'] <= w[2] and w[1] <= r['y'] <= w[3]]
                if in_w and elec_w:
                    median_h = sorted(r.get('height') or 0 for r in in_w)[len(in_w) // 2] or 1.0
                    core = [r for r in in_w if (r.get('height') or 0) <= median_h * 4.5] or elec_w
                    cy_min = min((r.get('bounds') or [r['x'], r['y'], r['x'], r['y']])[1] for r in core)
                    cy_max = max((r.get('bounds') or [r['x'], r['y'], r['x'], r['y']])[3] for r in core)
                    core_span = max(cy_max - cy_min, median_h * 10)
                    wy1, wy2 = w[1], w[3]
                    if (w[3] - cy_max) > zone_h * 0.30:
                        wy2 = min(w[3], cy_max + core_span * 0.18)
                    if (cy_min - w[1]) > zone_h * 0.30:
                        wy1 = max(w[1], cy_min - core_span * 0.14)
                    if wy2 > wy1:
                        w = [w[0], wy1, w[2], wy2]
                tightened.append(region_normalized(world_bounds, w))
            return tightened
    return []
