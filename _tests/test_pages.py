"""Page ranges and split plans (pure functions)."""

import pytest

from openmarkup.core.pages import (
    RangeError,
    format_page_ranges,
    parse_page_ranges,
    safe_file_stem,
    split_by_bookmarks,
    split_every,
)
from openmarkup.engine.base import OutlineItem


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1", [0]),
        ("1-3", [0, 1, 2]),
        ("1-3, 5", [0, 1, 2, 4]),
        ("5; 1", [4, 0]),
        ("8-", [7, 8, 9]),
        ("-2", [0, 1]),
        ("3-1", [2, 1, 0]),
        ("1-3, 2-4", [0, 1, 2, 3]),
        (" 2 - 4 ", [1, 2, 3]),
    ],
)
def test_parse_page_ranges(text: str, expected: list[int]) -> None:
    assert parse_page_ranges(text, 10) == expected


@pytest.mark.parametrize("text", ["", " , ", "0", "11", "1-11", "a", "1-2-3", "-", "1.5"])
def test_parse_page_ranges_rejects(text: str) -> None:
    with pytest.raises(RangeError):
        parse_page_ranges(text, 10)


def test_format_page_ranges_round_trips() -> None:
    assert format_page_ranges([0, 1, 2, 4, 6, 7]) == "1-3, 5, 7-8"
    assert format_page_ranges([]) == ""
    assert parse_page_ranges(format_page_ranges([0, 1, 2, 4]), 5) == [0, 1, 2, 4]


def test_split_every() -> None:
    parts = split_every("doc", 7, 3)
    assert [p.pages for p in parts] == [[0, 1, 2], [3, 4, 5], [6]]
    assert [p.name for p in parts] == ["doc_part1.pdf", "doc_part2.pdf", "doc_part3.pdf"]
    singles = split_every("doc", 12, 1)
    assert singles[0].name == "doc_part01.pdf" and len(singles) == 12
    with pytest.raises(RangeError):
        split_every("doc", 5, 0)


def test_split_by_bookmarks() -> None:
    outline = [
        OutlineItem(1, "Intro", 1),
        OutlineItem(2, "Detail", 2),
        OutlineItem(1, "Body: part/2", 3),
        OutlineItem(1, "Nowhere", -1),
        OutlineItem(1, "Same page", 3),
    ]
    parts = split_by_bookmarks("doc", 6, outline)
    assert [p.pages for p in parts] == [[0], [1, 2], [3, 4, 5]]
    assert [p.name for p in parts] == [
        "doc_1 start.pdf",
        "doc_2 Intro.pdf",
        "doc_3 Body part 2.pdf",
    ]
    with pytest.raises(RangeError):
        split_by_bookmarks("doc", 6, [OutlineItem(2, "Deep", 1)])


def test_safe_file_stem() -> None:
    assert safe_file_stem('a<b>c:"d"/e\\f|g?h*') == "a b c d e f g h"
    assert safe_file_stem(" ... ") == "part"
    assert len(safe_file_stem("x" * 300)) == 80
