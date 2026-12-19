"""Detect and straighten a photographed drawing frame without reading text."""
import math

import cv2
import numpy as np
from PIL import Image


def quad_points(value):
    """Return a convex [TL, TR, BR, BL] quadrilateral in normalized crop coordinates."""
    try:
        points = np.asarray(value, dtype=np.float32)
    except (TypeError, ValueError):
        return None
    if points.shape != (4, 2) or not np.isfinite(points).all() or ((points < 0) | (points > 1)).any():
        return None
    if not cv2.isContourConvex(points) or cv2.contourArea(points, oriented=True) < .25:
        return None
    if not (points[0, 0] < points[1, 0] and points[3, 0] < points[2, 0]
            and points[0, 1] < points[3, 1] and points[1, 1] < points[2, 1]):
        return None
    return points


def find_drawing_quad(image):
    """Fit the dominant connected frame. Weak or ambiguous borders stay rectangular."""
    preview = image.copy()
    preview.thumbnail((1400, 1400))
    gray = cv2.cvtColor(np.asarray(preview.convert('RGB')), cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 24, 72)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:4]:
        if cv2.contourArea(contour) < gray.size * .33:
            break
        hull = cv2.convexHull(contour)
        frame = cv2.approxPolyDP(hull, .02 * cv2.arcLength(hull, True), True)
        if len(frame) != 4:
            continue
        points = frame.reshape(4, 2).astype(np.float32) / [max(1, gray.shape[1] - 1), max(1, gray.shape[0] - 1)]
        if cv2.contourArea(points.astype(np.float32), oriented=True) < 0:
            points = points[::-1]
        points = np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)
        if quad_points(points) is not None:
            return points.round(5).tolist()
    return None


def rectify_drawing_crop(image, quad, *, transform_out=None):
    """Align the frame while retaining the entire confirmed crop, including titles."""
    points = quad_points(quad)
    if points is None:
        return image
    width, height = image.size
    source = points * np.array([width - 1, height - 1], dtype=np.float32)
    top, right, bottom, left = np.linalg.norm(source - np.roll(source, -1, axis=0), axis=1)
    w, h = max(top, bottom), max(left, right)
    if min(top, bottom) < w * .55 or min(left, right) < h * .55 or min(w, h) < 12:
        return image
    target = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    transform = cv2.getPerspectiveTransform(source, target)
    corners = np.array([[[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]]], dtype=np.float32)
    homogeneous = np.column_stack((corners[0], np.ones(4))) @ transform.T
    if np.min(homogeneous[:, 2]) <= 0:
        return image
    projected = cv2.perspectiveTransform(corners, transform)[0]
    x0, y0 = np.floor(projected.min(axis=0))
    x1, y1 = np.ceil(projected.max(axis=0))
    if not np.isfinite(projected).all() or x1 - x0 > width * 1.65 or y1 - y0 > height * 1.65:
        return image
    shifted = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]]) @ transform
    output = cv2.warpPerspective(np.asarray(image.convert('RGB')), shifted,
                                 (math.ceil(x1 - x0) + 1, math.ceil(y1 - y0) + 1),
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    if transform_out is not None:
        transform_out['inverse'] = np.linalg.inv(shifted)
    return Image.fromarray(output)
