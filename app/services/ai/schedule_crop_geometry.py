"""Local geometry for photographed feeder schedules."""
import math

import cv2
import numpy as np
from PIL import Image


def box_points(box):
    top, left, bottom, right = box
    return [[left, top], [right, top], [right, bottom], [left, bottom]]


def enclosing_quad(points, slope, image_size, padding=0):
    """Enclose source points in a parallelogram following the row direction."""
    width, height = image_size
    px = padding * 1000 / width
    py = padding * 1000 / height
    left = max(0, min(x for x, _ in points) - px)
    right = min(1000, max(x for x, _ in points) + px)
    top = min(y - slope*x for x, y in points) - py
    bottom = max(y - slope*x for x, y in points) + py
    return [[round(x, 3), round(max(0, min(1000, y+slope*x)), 3)]
            for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))]


def quad_box(quad):
    return [max(0, math.floor(min(y for _, y in quad))), max(0, math.floor(min(x for x, _ in quad))),
            min(1000, math.ceil(max(y for _, y in quad))), min(1000, math.ceil(max(x for x, _ in quad)))]


def map_source_quad(quad, rectified_size, original_size, inverse):
    """Map a rectified crop back to its slanted location in the original photo."""
    points = np.asarray(quad, dtype=np.float32) * (np.asarray(rectified_size, dtype=np.float32)/1000)
    mapped = cv2.perspectiveTransform(points.reshape(1,4,2), np.asarray(inverse, dtype=np.float64))[0]
    mapped *= 1000 / np.asarray(original_size, dtype=np.float32)
    if not np.isfinite(mapped).all() or not cv2.isContourConvex(mapped):
        return None
    return np.clip(mapped, 0, 1000).round(3).tolist()


def crop_quad(image, quad):
    """Sample the source quadrilateral and straighten it without truncating its corners."""
    try:
        source = np.asarray(quad, dtype=np.float32)
    except (TypeError, ValueError):
        return None
    if source.shape != (4, 2) or not np.isfinite(source).all() or (source < 0).any() or (source > 1000).any():
        return None
    source *= np.array([image.width/1000, image.height/1000], dtype=np.float32)
    if not cv2.isContourConvex(source) or cv2.contourArea(source, oriented=True) <= 0:
        return None
    lengths = np.linalg.norm(source - np.roll(source, -1, axis=0), axis=1)
    width, height = math.ceil(max(lengths[0], lengths[2])), math.ceil(max(lengths[1], lengths[3]))
    if min(width, height) < 2:
        return None
    # PIL QUAD expects upper-left, lower-left, lower-right, upper-right.
    return image.transform((width, height), Image.Transform.QUAD,
                           tuple(float(v) for v in source[[0, 3, 2, 1]].ravel()),
                           resample=Image.Resampling.BICUBIC).convert('RGB')


def local_wire_geometry(image, rating, next_caption, fallback_slope, *, search_above=False):
    """Find the long wire beside the switch, using its real ink rather than tag height."""
    width, height = image.size
    top, left, bottom, right = rating
    label_height = max(8, bottom-top)
    l = max(0, int((left-12)*width/1000))
    r = min(width, int((right+20)*width/1000))
    t = max(0, int((top-label_height*3 if search_above else bottom-label_height*.2)*height/1000))
    b = min(height, int((top if search_above else min(next_caption, bottom+label_height*3))*height/1000))
    if r-l < 30 or b-t < 12:
        return fallback_slope, None
    gray = np.asarray(image.crop((l,t,r,b)).convert('L'))
    edges = cv2.Canny(gray, 35, 105)
    lines = cv2.HoughLinesP(edges, 1, np.pi/1800, max(14, round((r-l)*.12)),
                           minLineLength=max(18, round((r-l)*.20)), maxLineGap=12)
    candidates = []
    anchor = (left+right)*width/2000
    target = (top-label_height*1.35 if search_above else bottom+label_height*.75)*height/1000
    for x1,y1,x2,y2 in lines.reshape(-1,4) if lines is not None else []:
        dx, dy = int(x2-x1), int(y2-y1)
        if abs(dx) < 18 or abs(dy/dx)>.15:
            continue
        y = t+y1+(anchor-l-x1)*dy/dx
        distance = abs(y-target)
        candidates.append((distance-abs(dx)*.07, dy/dx*width/height, y*1000/height))
    if not candidates:
        return fallback_slope, None
    _, slope, wire_y = min(candidates)
    return float(slope), float(wire_y)
