"""Stitcher tests on synthetic 'web pages' (random text-like rows, optional sticky header/footer)."""
import numpy as np
import pytest

from pyshot.scrolling import Stitcher


def make_page(height=3000, width=400, seed=0):
    rng = np.random.default_rng(seed)
    page = np.full((height, width, 3), 250, np.uint8)
    y = 10
    while y < height - 20:  # "lines of text": dark blocks of random width
        h = rng.integers(8, 16)
        for _ in range(rng.integers(2, 8)):
            x0 = rng.integers(0, width - 40)
            page[y:y + h, x0:x0 + rng.integers(10, 40)] = rng.integers(0, 120)
        y += h + rng.integers(6, 30)
    return page


def scroll_frames(page, view_h, offsets, header=None, footer=None):
    frames = []
    for off in offsets:
        f = page[off:off + view_h].copy()
        if header is not None:
            f[: header.shape[0]] = header
        if footer is not None:
            f[-footer.shape[0]:] = footer
        frames.append(f)
    return frames


@pytest.mark.parametrize("step", [37, 120, 300])
def test_plain_scroll_reconstructs_page(step):
    page = make_page()
    view_h = 600
    offsets = list(range(0, page.shape[0] - view_h, step)) + [page.shape[0] - view_h]
    st = Stitcher()
    for f in scroll_frames(page, view_h, offsets):
        assert st.add(f) in ("first", "added", "same")
    out = st.result()
    assert out.shape == page.shape
    assert np.array_equal(out, page)


def test_duplicate_frames_are_ignored():
    page = make_page()
    st = Stitcher()
    frames = scroll_frames(page, 500, [0, 0, 100, 100, 200])
    states = [st.add(f) for f in frames]
    assert states == ["first", "same", "added", "same", "added"]
    assert np.array_equal(st.result(), page[:700])


def test_sticky_header_and_footer():
    page = make_page(seed=3)
    view_h = 600
    header = np.full((60, page.shape[1], 3), 30, np.uint8)
    header[20:40, 10:200] = 220
    footer = np.full((40, page.shape[1], 3), 90, np.uint8)
    offsets = list(range(0, 1500, 150))
    st = Stitcher()
    for f in scroll_frames(page, view_h, offsets, header, footer):
        st.add(f)
    out = st.result()
    body_end = offsets[-1] + view_h - 40
    expected = np.vstack([header, page[60:body_end], footer])
    assert out.shape == expected.shape
    assert np.array_equal(out, expected)


def test_jump_without_overlap_is_reported_lost():
    page = make_page()
    st = Stitcher()
    st.add(page[0:500])
    assert st.add(page[1200:1700]) == "lost"
    assert st.result().shape[0] == 500
