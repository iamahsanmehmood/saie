"""Texture images on model faces for the offline picture tool (``file_view``).

Where a point of a face falls in its texture follows SketchUp: the face plane's own
axes, turned, moved or distorted by the face's texture position, one tile being the
texture's real size. The picture tool asks for a colour per pixel, not per corner, so
perspective, section cuts and distorted textures need no special treatment.
"""

from __future__ import annotations

import colorsys
import io
import math
from typing import Any

import numpy as np
from openskp import model as openskp_model
from PIL import Image

from su_mcp_bridge.core.file_mode import INCHES_TO_MM

# Images inside a .skp are untrusted: only plain raster formats, and a size limit.
_FORMATS = ("PNG", "JPEG", "BMP", "GIF", "TIFF", "TGA", "WEBP")
_MAX_SOURCE_PIXELS = 64_000_000
_MAX_TEXTURE_DIM = 2048
# Samples along the stretched direction of a face seen at a shallow angle.
_TAPS = 4
PIXELS_PER_BATCH = 400_000
# Below this |Z x n| SketchUp uses the world axes for a face's texture.
_LEVEL_TOLERANCE = 1e-3


def _plane_axes(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The texture axes of a plane with the unit *normal*."""
    flat = math.hypot(normal[0], normal[1])
    if flat < _LEVEL_TOLERANCE:
        return np.array([1.0 if normal[2] >= 0 else -1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    x_axis = np.array([-normal[1] / flat, normal[0] / flat, 0.0])
    return x_axis, np.cross(normal, x_axis)


def uv_map(normal: Any, transform: Any = None, projection: Any = None) -> np.ndarray:
    """3x4 matrix from a point ``(x, y, z, 1)`` in inches to ``(u, v, q)`` in inches."""
    direction = np.asarray(projection if projection is not None else normal, dtype=np.float64)
    length = float(np.linalg.norm(direction))
    if not length > 0.0:
        direction, length = np.array([0.0, 0.0, 1.0]), 1.0
    x_axis, y_axis = _plane_axes(direction / length)
    plane = np.zeros((3, 4), dtype=np.float64)
    plane[0, :3], plane[1, :3], plane[2, 3] = x_axis, y_axis, 1.0
    if transform is None:
        return plane
    position = np.asarray(transform, dtype=np.float64).reshape(3, 3)
    if not np.all(np.isfinite(position)) or abs(np.linalg.det(position)) < 1e-12:
        return plane
    return np.linalg.inv(position).T @ plane


def tint(rgb: np.ndarray, target: tuple[int, int, int], keep_differences: bool) -> np.ndarray:
    """Colour a texture as SketchUp does for a material whose colour was changed.

    *keep_differences* shifts every hue by the same amount ("shift"); otherwise all
    pixels get the hue of *target* ("tint").
    """
    mean = [int(v) / 255.0 for v in rgb.reshape(-1, 3).mean(axis=0)]
    mean_h, mean_l, mean_s = colorsys.rgb_to_hls(*mean)
    to_h, to_l, to_s = colorsys.rgb_to_hls(*(c / 255.0 for c in target))
    add_s = -1.0 if to_s == 0.0 and mean_s > 0.0 else to_s - mean_s

    px = rgb.astype(np.float32) / 255.0
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    high, low = px.max(axis=-1), px.min(axis=-1)
    span, light = high - low, (high + low) / 2.0
    grey = span <= 1e-6
    safe = np.where(grey, 1.0, span)
    base = np.where(light <= 0.5, high + low, 2.0 - high - low)
    sat = np.where(grey, 0.0, span / np.where(grey, 1.0, base))
    if keep_differences:
        hue = np.where(
            r == high,
            (g - b) / safe,
            np.where(g == high, 2.0 + (b - r) / safe, 4.0 + (r - g) / safe),
        )
        hue = np.where(grey, -1.0 / 360.0, (hue / 6.0) % 1.0) + (to_h - mean_h)
    else:
        hue = np.full_like(light, to_h)

    light = np.clip(light + (to_l - mean_l), 0.01, 1.0)
    sat = np.clip(sat + add_s, 0.0, 1.0)
    top = np.where(light <= 0.5, light * (1.0 + sat), light + sat * (1.0 - light))
    bottom = 2.0 * light - top
    out = [
        bottom + (top - bottom) * np.clip(2.0 - np.abs(((hue + turn) % 1.0) * 6.0 - 2.0), 0.0, 1.0)
        for turn in (1.0 / 3.0, 0.0, -1.0 / 3.0)
    ]
    return np.clip(np.stack(out, axis=-1) * 255.0, 0.0, 255.0).astype(np.uint8)


class TextureImage:
    """One texture with its smaller copies, so that far away faces do not flicker."""

    def __init__(self, image: Image.Image, tile_in: tuple[float, float]) -> None:
        self.tile_in = np.array(tile_in, dtype=np.float64)
        alpha = np.asarray(image)[..., 3] if image.mode == "RGBA" else None
        self.has_alpha = bool(alpha is not None and alpha.min() < 250)
        image = image if self.has_alpha else image.convert("RGB")
        texels, widths, heights = [], [], []
        while True:
            level = np.asarray(image, dtype=np.float32)
            if self.has_alpha:  # averaged with their weight: clear pixels have no colour
                level = np.concatenate(
                    [level[..., :3] * (level[..., 3:] / 255.0), level[..., 3:]], 2
                )
            widths.append(image.width)
            heights.append(image.height)
            texels.append(level.reshape(-1, level.shape[2]))
            if image.size == (1, 1):
                break
            image = image.resize(
                (max(1, image.width // 2), max(1, image.height // 2)), Image.Resampling.BOX
            )
        self._texels = np.concatenate(texels, axis=0)
        self._w = np.array(widths, dtype=np.int64)
        self._h = np.array(heights, dtype=np.int64)
        self._start = np.cumsum([0] + [len(t) for t in texels[:-1]]).astype(np.int64)

    def _bilinear(self, uv: np.ndarray, level: np.ndarray) -> np.ndarray:
        w, h, start = self._w[level], self._h[level], self._start[level]
        x = (uv[:, 0] % 1.0) * w - 0.5
        y = (-uv[:, 1] % 1.0) * h - 0.5  # the image's first row is its top, v = 0 its bottom
        x0, y0 = np.floor(x), np.floor(y)
        fx, fy = (x - x0).astype(np.float32)[:, None], (y - y0).astype(np.float32)[:, None]
        xa, ya = x0.astype(np.int64) % w, y0.astype(np.int64) % h
        xb, yb = (xa + 1) % w, (ya + 1) % h
        t = self._texels
        upper = t[start + ya * w + xa] * (1 - fx) + t[start + ya * w + xb] * fx
        lower = t[start + yb * w + xa] * (1 - fx) + t[start + yb * w + xb] * fx
        return upper * (1 - fy) + lower * fy

    def sample(
        self, uv: np.ndarray, right: np.ndarray, down: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray | None]:
        """Colours (0-255) and opacity (0-1) at *uv*, in tiles.

        *right* and *down* are the steps in tiles to the next pixel.
        """
        size = np.array([self._w[0], self._h[0]], dtype=np.float64)
        len_r = np.linalg.norm(right * size, axis=1)
        len_d = np.linalg.norm(down * size, axis=1)
        long, short = np.maximum(len_r, len_d), np.minimum(len_r, len_d)
        step = np.maximum(np.maximum(short, long / _TAPS), 1.0)
        level = np.clip(np.rint(np.log2(step)), 0, len(self._w) - 1).astype(np.int64)
        out = np.empty((len(uv), self._texels.shape[1]), dtype=np.float32)
        slanted = long > 1.5 * step
        plain = ~slanted
        out[plain] = self._bilinear(uv[plain], level[plain])
        if np.any(slanted):
            along = np.where((len_r >= len_d)[:, None], right, down)[slanted]
            total = sum(
                self._bilinear(uv[slanted] + along * ((k + 0.5) / _TAPS - 0.5), level[slanted])
                for k in range(_TAPS)
            )
            out[slanted] = total / _TAPS
        if not self.has_alpha:
            return out, None
        opacity = out[:, 3] / 255.0
        return np.clip(out[:, :3] / np.maximum(opacity, 1e-3)[:, None], 0.0, 255.0), opacity


def _load(mat: openskp_model.Material) -> TextureImage:
    texture = mat.texture
    if texture is None or not texture.data:
        raise ValueError("the file holds no image for it")
    tile = (float(texture.width or 0.0), float(texture.height or 0.0))
    if not all(math.isfinite(t) and t > 0.0 for t in tile):
        raise ValueError("its size is missing")
    with Image.open(io.BytesIO(texture.data), formats=_FORMATS) as source:
        if source.width * source.height > _MAX_SOURCE_PIXELS:
            raise ValueError(f"image of {source.width} x {source.height} pixels is too large")
        see_through = "A" in source.getbands() or "transparency" in source.info
        image = source.convert("RGBA" if see_through else "RGB")
    image.thumbnail((_MAX_TEXTURE_DIM, _MAX_TEXTURE_DIM), Image.Resampling.BOX)
    if getattr(mat, "colorized", False) and mat.color:
        px = np.asarray(image).copy()
        shift = int(getattr(mat, "colorize_type", 0) or 0) == 0
        target = (int(mat.color[0]), int(mat.color[1]), int(mat.color[2]))
        px[..., :3] = tint(px[..., :3], target, shift)
        image = Image.fromarray(px)
    return TextureImage(image, tile)


class ModelTextures:
    """The textures of one model, read when a drawn face first needs them."""

    def __init__(self, model: openskp_model.SkpModel) -> None:
        self._materials = {
            int(mat.id): mat
            for mat in model.materials
            if getattr(mat, "id", None) is not None and getattr(mat, "texture", None) is not None
        }
        self._loaded: dict[int, TextureImage | None] = {}
        self.not_shown: dict[str, str] = {}

    def __contains__(self, material_id: int | None) -> bool:
        return material_id in self._materials

    def get(self, material_id: int) -> TextureImage | None:
        """The texture of a material, or ``None`` if its image cannot be shown."""
        if material_id not in self._loaded:
            image: TextureImage | None = None
            mat = self._materials.get(material_id)
            if mat is not None:
                try:
                    image = _load(mat)
                except Exception as exc:  # any broken image: show the plain colour instead
                    self.not_shown[mat.name] = str(exc) or type(exc).__name__
            self._loaded[material_id] = image
        return self._loaded[material_id]

    def shown(self) -> list[str]:
        """Names of the materials whose texture was read."""
        return sorted(self._materials[i].name for i, image in self._loaded.items() if image)


def world_to_local(matrix: tuple[float, ...]) -> np.ndarray:
    """4x4 matrix from world mm to a component's inches, also of a flattened component."""
    out = np.eye(4)
    out[:3, :3] = np.linalg.pinv(np.asarray(matrix[:9], dtype=np.float64).reshape(3, 3))
    out[:3, 3] = -out[:3, :3] @ np.asarray(matrix[9:12], dtype=np.float64)
    out[:3, :3] /= INCHES_TO_MM
    return out


def texture_colours(
    texture: TextureImage,
    maps: np.ndarray,
    which: np.ndarray,
    points: tuple[np.ndarray, np.ndarray, np.ndarray],
) -> tuple[np.ndarray, np.ndarray | None]:
    """Colours of pixels from the world *points* of the pixel and of its right and lower
    neighbour; ``maps[which]`` are the 3x4 matrices from world mm to ``(u, v, q)``."""
    found = []
    for pts in points:
        m = maps[which]
        uvq = np.einsum("nij,nj->ni", m[:, :, :3], pts) + m[:, :, 3]
        q = np.where(np.abs(uvq[:, 2]) < 1e-12, 1.0, uvq[:, 2])
        found.append(
            np.nan_to_num(uvq[:, :2] / q[:, None] / texture.tile_in, posinf=0.0, neginf=0.0)
        )
    uv, right, down = found
    return texture.sample(uv, right - uv, down - uv)
