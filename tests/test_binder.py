"""Several PDFs and blank pages assemble into one document."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.binder import (
    A4_SIZE,
    BlankPart,
    assemble_binder,
    blank_size_beside,
    composition_fingerprint,
    file_part_from_index,
    logical_pages,
    page_spans,
    source_pdf_page,
)
from pdfsearchviewer.indexer import file_fingerprint, index_pdf
from pdfsearchviewer.models import CameraSettings, NormalizeOptions, SearchQuery
from pdfsearchviewer.renderer import PdfRenderSession
from pdfsearchviewer.search_engine import search


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _write_pdf(path: Path, text: str, width: float, height: float) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    page.insert_text((40, 60), text, fontsize=12, fontname="helv")
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def two_pdfs(tmp_path: Path):
    alpha = _write_pdf(tmp_path / "alpha.pdf", "ALPHA", 300, 400)
    beta = _write_pdf(tmp_path / "beta.pdf", "BETA", 200, 250)
    index_a = index_pdf(alpha)
    index_b = index_pdf(beta)
    return index_a, index_b


def test_single_file_keeps_its_index_and_fingerprint(two_pdfs):
    index_a, _index_b = two_pdfs
    part = file_part_from_index(index_a)
    assembled = assemble_binder([part], {part.fingerprint: index_a})
    assert assembled is index_a
    assert composition_fingerprint([part]) == index_a.fingerprint
    assert composition_fingerprint([part]) == file_fingerprint(index_a.path)


def test_blank_between_files_shifts_pages_and_blocks_crossing(two_pdfs):
    index_a, index_b = two_pdfs
    first_page = index_a.chars[0].page
    first_index = index_a.chars[0].char_index
    part_a = file_part_from_index(index_a)
    part_b = file_part_from_index(index_b)
    blank = BlankPart(*part_a.last_size)
    indexes = {part_a.fingerprint: index_a, part_b.fingerprint: index_b}
    assembled = assemble_binder([part_a, blank, part_b], indexes)

    assert assembled.page_count == 3
    assert len(assembled.page_sizes) == 3
    assert assembled.page_sizes[1] == pytest.approx(part_a.last_size)
    assert assembled.chars[0].page == 0
    assert assembled.chars[-1].page == 2
    assert "ALPHA" in assembled.raw_text
    assert "BETA" in assembled.raw_text
    assert "\n\n" in assembled.raw_text
    assert len(assembled.stream_map) == len(assembled.raw_text)
    assert all(item < 0 or item < len(assembled.chars) for item in assembled.stream_map)
    assert not any(char.page == 1 for char in assembled.chars)
    # The cached indexes stay in their own page numbers.
    assert index_a.chars[0].page == first_page
    assert index_a.chars[0].char_index == first_index

    alpha_hits = search(
        assembled, SearchQuery(pattern="ALPHA", is_regex=False)
    ).hits
    beta_hits = search(assembled, SearchQuery(pattern="BETA", is_regex=False)).hits
    assert alpha_hits and {hit.page for hit in alpha_hits} == {0}
    assert beta_hits and {hit.page for hit in beta_hits} == {2}
    joined = search(
        assembled,
        SearchQuery(
            pattern="ALPHABETA",
            is_regex=False,
            normalize=NormalizeOptions(ignore_page_breaks=True),
        ),
    ).hits
    blocked = search(
        assembled, SearchQuery(pattern="ALPHABETA", is_regex=False)
    ).hits
    assert joined
    assert blocked == []


def test_order_changes_fingerprint_and_page_map(two_pdfs):
    index_a, index_b = two_pdfs
    part_a = file_part_from_index(index_a)
    part_b = file_part_from_index(index_b)
    indexes = {part_a.fingerprint: index_a, part_b.fingerprint: index_b}
    forward = assemble_binder([part_a, part_b], indexes)
    backward = assemble_binder([part_b, part_a], indexes)
    assert forward.fingerprint != backward.fingerprint
    assert forward.fingerprint == composition_fingerprint([part_a, part_b])
    assert composition_fingerprint([part_a, part_b]) == composition_fingerprint(
        [part_a, part_b]
    )
    assert forward.chars[0].page == 0
    assert backward.chars[0].text != forward.chars[0].text
    assert page_spans([part_a, BlankPart(1, 1), part_b]) == [(1, 1), (2, 2), (3, 3)]
    parts = [part_a, BlankPart(1, 1), part_b]
    assert source_pdf_page(parts, 0) == 1
    assert source_pdf_page(parts, 1) is None
    assert source_pdf_page(parts, 2) == 1
    assert source_pdf_page(parts, 3) is None


def test_blank_size_follows_the_neighbor():
    left = file_part_from_index(_fake_index("a", (300, 400)))
    right = file_part_from_index(_fake_index("b", (200, 250)))
    assert blank_size_beside([left, right], 1) == (300.0, 400.0)
    assert blank_size_beside([left, right], 0) == (300.0, 400.0)
    assert blank_size_beside([left, right], 2) == (200.0, 250.0)
    assert blank_size_beside([], 0) == A4_SIZE


def test_render_session_maps_logical_pages(qapp, two_pdfs):
    del qapp
    index_a, index_b = two_pdfs
    part_a = file_part_from_index(index_a)
    part_b = file_part_from_index(index_b)
    blank = BlankPart(width=300, height=400)
    indexes = {part_a.fingerprint: index_a, part_b.fingerprint: index_b}
    pages = logical_pages([part_a, blank, part_b], indexes)
    session = PdfRenderSession(pages=pages)
    try:
        assert session.page_count == 3
        assert session.page_label(0) == "alpha.pdf · 第 1 页"
        assert session.page_label(1) == "空白页"
        assert session.page_label(2) == "beta.pdf · 第 1 页"
        blank_image = session.render_page(1, 1)
        assert blank_image.width() == 300
        assert blank_image.height() == 400
        hits = search(
            assemble_binder([part_a, blank, part_b], indexes),
            SearchQuery(pattern="BETA", is_regex=False),
        ).hits
        image = session.render(hits[0], CameraSettings())
        assert not image.isNull()
        assert image.width() > 0
    finally:
        session.close()

    single = PdfRenderSession(index_a.path)
    try:
        assert single.page_count == index_a.page_count
        assert single.page_label(0) == ""
        assert single.doc is not None
    finally:
        single.close()


def _fake_index(name: str, size: tuple[float, float]):
    from pdfsearchviewer.models import DocumentIndex

    return DocumentIndex(
        path=name + ".pdf",
        fingerprint=name,
        page_count=1,
        page_sizes=[size],
        chars=[],
        spans=[],
        raw_text="",
        stream_map=[],
    )
