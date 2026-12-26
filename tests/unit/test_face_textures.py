"""Textures in ``file_view``: size, direction, position, tint, see-through, unreadable images."""

from __future__ import annotations

import io
import pathlib
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

from su_mcp_bridge.core.face_textures import (
    ModelTextures,
    TextureImage,
    tint,
    uv_map,
    world_to_local,
)
from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.file_view import file_view

RED, GREEN, BLUE, YELLOW = (220, 30, 30), (30, 200, 30), (30, 30, 220), (230, 220, 30)


def _four_colours(path: pathlib.Path, size: int = 64) -> pathlib.Path:
    """An image whose corners differ: red and green on top, blue and yellow below."""
    px = np.zeros((size, size, 3), dtype=np.uint8)
    half = size // 2
    px[:half, :half], px[:half, half:] = RED, GREEN
    px[half:, :half], px[half:, half:] = BLUE, YELLOW
    Image.fromarray(px).save(path)
    return path


def _build(tmp_path: pathlib.Path, face: dict[str, Any], texture: dict[str, Any]) -> pathlib.Path:
    out = tmp_path / "textured.skp"
    plan = {
        "units": "mm",
        "materials": [{"name": "Tiles", "texture": texture}],
        "faces": [{"material": "Tiles", **face}],
    }
    result = file_build(plan=plan, out_path=str(out))
    assert "error" not in result, result
    return out


def _picture(path: pathlib.Path, **kwargs: Any) -> tuple[np.ndarray, dict[str, Any]]:
    result = file_view(
        str(path),
        width=480,
        height=480,
        show_edges=False,
        show_dimensions=False,
        return_bytes=True,
        **kwargs,
    )
    assert "error" not in result, result
    return np.asarray(Image.open(io.BytesIO(result["png_bytes"])).convert("RGB")), result


def _at(picture: np.ndarray, result: dict[str, Any], x: float, z: float) -> str:
    """Which of the four colours a front view shows at a point of the model."""
    cam = result["camera"]
    px = cam["center_px"][0] + (x - cam["center_uv_mm"][0]) * cam["scale_px_per_mm"]
    py = cam["center_px"][1] - (z - cam["center_uv_mm"][1]) * cam["scale_px_per_mm"]
    seen = picture[int(py), int(px)].astype(float)
    seen /= max(seen.max(), 1.0)
    names = {"red": RED, "green": GREEN, "blue": BLUE, "yellow": YELLOW}
    return min(names, key=lambda n: np.abs(seen - np.array(names[n]) / max(names[n])).sum())


WALL = {"points": [[0, 0, 0], [2000, 0, 0], [2000, 0, 2000], [0, 0, 2000]]}


def test_tiles_have_their_real_size_and_stand_upright(tmp_path: pathlib.Path):
    image = _four_colours(tmp_path / "t.png")
    skp = _build(tmp_path, WALL, {"path": str(image), "width_mm": 1000, "height_mm": 1000})
    picture, result = _picture(skp, view="front")
    for tile_x in (0, 1000):
        for tile_z in (0, 1000):
            seen = [
                _at(picture, result, tile_x + x, tile_z + z)
                for x, z in ((250, 750), (750, 750), (250, 250), (750, 250))
            ]
            assert seen == ["red", "green", "blue", "yellow"]
    assert result["textures"] == {"shown": ["Tiles"], "not_shown": {}}


def test_perspective_shows_the_same_tiles(tmp_path: pathlib.Path):
    image = _four_colours(tmp_path / "t.png")
    skp = _build(tmp_path, WALL, {"path": str(image), "width_mm": 1000, "height_mm": 1000})
    eye, target = np.array([-1500.0, -2500.0, 400.0]), np.array([1000.0, 0.0, 1000.0])
    picture, result = _picture(skp, eye_mm=eye.tolist(), target_mm=target.tolist())
    cam = result["camera"]
    right, up, back = (np.array(cam[k]) for k in ("right", "up", "view_dir"))
    names = {"red": RED, "green": GREEN, "blue": BLUE, "yellow": YELLOW}
    for x, z, name in (
        (250, 750, "red"),
        (1750, 1750, "green"),
        (1250, 250, "blue"),
        (750, 1250, "yellow"),
    ):
        ray = np.array([x, 0.0, z]) - eye
        depth = -ray @ back
        px = cam["center_px"][0] + cam["focal_px"] * (ray @ right) / depth
        py = cam["center_px"][1] - cam["focal_px"] * (ray @ up) / depth
        seen = picture[int(py), int(px)].astype(float)
        want = np.array(names[name], dtype=float)
        assert np.abs(seen / seen.max() - want / want.max()).max() < 0.06


def test_a_section_cut_does_not_move_the_tiles(tmp_path: pathlib.Path):
    image = _four_colours(tmp_path / "t.png")
    skp = _build(tmp_path, WALL, {"path": str(image), "width_mm": 1000, "height_mm": 1000})
    picture, result = _picture(skp, view="front", cut_z_mm=1300)
    assert _at(picture, result, 250, 750) == "red"
    assert _at(picture, result, 1750, 1250) == "yellow"


def test_without_textures_the_material_has_one_colour(tmp_path: pathlib.Path):
    image = _four_colours(tmp_path / "t.png")
    skp = _build(tmp_path, WALL, {"path": str(image), "width_mm": 1000, "height_mm": 1000})
    picture, result = _picture(skp, view="front", textures=False)
    assert result["textures"] is None
    assert len(np.unique(picture[200:280, 100:380].reshape(-1, 3), axis=0)) == 1


def test_small_tiles_blend_instead_of_flickering(tmp_path: pathlib.Path):
    image = _four_colours(tmp_path / "t.png")
    skp = _build(tmp_path, WALL, {"path": str(image), "width_mm": 2, "height_mm": 2})
    picture, _ = _picture(skp, view="front")
    assert picture[200:280, 200:280].reshape(-1, 3).std(axis=0).max() < 6


def test_clear_parts_of_an_image_show_what_is_behind(tmp_path: pathlib.Path):
    px = np.zeros((64, 64, 4), dtype=np.uint8)
    px[:, :32] = (200, 40, 40, 255)  # left half solid, right half clear
    Image.fromarray(px).save(tmp_path / "leaf.png")
    out = tmp_path / "leaf.skp"
    behind = [[p[0], 500, p[2]] for p in WALL["points"]]
    plan = {
        "units": "mm",
        "materials": [
            {
                "name": "Leaf",
                "texture": {
                    "path": str(tmp_path / "leaf.png"),
                    "width_mm": 2000,
                    "height_mm": 2000,
                },
            },
            {"name": "Wall", "color": [40, 40, 200]},
        ],
        "faces": [{"material": "Leaf", **WALL}, {"material": "Wall", "points": behind}],
    }
    assert "error" not in file_build(plan=plan, out_path=str(out))
    picture, _ = _picture(out, view="front")
    left, right = picture[240, 120].astype(int), picture[240, 360].astype(int)
    assert left[0] > 3 * left[2] and right[2] > 3 * right[0]


@pytest.mark.parametrize("data", [b"", b"not an image", b"%!PS-Adobe-3.0 EPSF-3.0\n"])
def test_an_unreadable_image_is_named_and_not_shown(data: bytes):
    mat = SimpleNamespace(
        id=1,
        name="Broken",
        color=(1, 2, 3, 255),
        texture=SimpleNamespace(width=1, height=1, data=data),
    )
    textures = ModelTextures(SimpleNamespace(materials=[mat]))  # type: ignore[arg-type]
    assert 1 in textures and textures.get(1) is None
    assert list(textures.not_shown) == ["Broken"] and textures.shown() == []


def test_uv_map_axes_position_and_distortion():
    at = np.array([3.0, 5.0, 7.0, 1.0])
    assert uv_map((0, -1, 0)) @ at == pytest.approx([3, 7, 1])  # a wall seen from the front
    assert uv_map((0, 0, 1)) @ at == pytest.approx([3, 5, 1])
    assert uv_map((0, 0, -1)) @ at == pytest.approx([-3, 5, 1])
    moved = uv_map((0, 0, 1), (1, 0, 0, 0, 1, 0, 2, 1, 1)) @ at
    assert moved == pytest.approx([1, 4, 1])
    u, v, q = uv_map((0, 0, 1), (1, 0, 0.1, 0, 1, 0, 0, 0, 1)) @ at
    assert (u / q, v / q) == pytest.approx((3 / 0.7, 5 / 0.7))
    # projected: the axes of the projection, not of the tilted face
    assert uv_map((0.6, 0, 0.8), None, (0, 0, 2)) @ at == pytest.approx([3, 5, 1])
    # a position that cannot be undone falls back to the face's own axes
    assert uv_map((0, 0, 1), (0,) * 9) @ at == pytest.approx([3, 5, 1])


def test_tint_moves_the_mean_to_the_new_colour():
    grey = np.full((4, 4, 3), 120, dtype=np.uint8)
    out = tint(grey, (200, 60, 60), keep_differences=False)
    assert np.abs(out.astype(int) - (200, 60, 60)).max() <= 1
    two = np.array([[[200, 80, 40], [40, 160, 90]]], dtype=np.uint8)
    assert np.ptp(tint(two, (60, 60, 200), keep_differences=True).astype(int), axis=1).max() > 40


def test_clear_pixels_do_not_darken_the_smaller_copies():
    px = np.zeros((8, 8, 4), dtype=np.uint8)
    px[::2] = (0, 200, 0, 255)
    texture = TextureImage(Image.fromarray(px), (1.0, 1.0))
    one = np.array([[0.5, 0.5]])
    rgb, opacity = texture.sample(one, np.array([[1.0, 0.0]]), np.array([[0.0, 1.0]]))
    assert rgb[0] == pytest.approx([0, 200, 0], abs=2)
    assert opacity is not None and opacity[0] == pytest.approx(0.5, abs=0.02)


@pytest.mark.parametrize("depth", [3.0, 0.0])
def test_world_to_local_also_for_a_flattened_component(depth: float):
    turned = (0.0, -2.0, 0.0, 2.0, 0.0, 0.0, 0.0, 0.0, depth, 10.0, 20.0, 30.0)
    local = np.array([4.0, 5.0, 0.0])
    world = (np.array(turned[:9]).reshape(3, 3) @ local + turned[9:]) * 25.4
    assert (world_to_local(turned) @ [*world, 1.0])[:3] == pytest.approx(local)
