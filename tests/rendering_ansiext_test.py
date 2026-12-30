import xml.etree.ElementTree as ET

from errbot.rendering.ansiext import ANSI_CHRS, IMTEXT_CHRS, TEXT_CHRS, translate


def test_anchor_without_href():
    el = ET.fromstring('<p><a name="anchor">Anchor</a></p>')
    assert translate(el, TEXT_CHRS) == " Anchor"


def test_anchor_with_empty_href():
    el = ET.fromstring('<p><a href="">Empty</a></p>')
    assert translate(el, TEXT_CHRS) == " Empty"


def test_anchor_with_href():
    el = ET.fromstring('<p><a href="https://example.com">Link</a></p>')
    assert translate(el, TEXT_CHRS) == " Link (https://example.com)"


def test_img_without_src():
    el = ET.fromstring('<p><img alt="logo"/></p>')
    assert translate(el, TEXT_CHRS) == " "


def test_img_with_src():
    el = ET.fromstring('<p><img src="https://example.com/a.png"/></p>')
    assert translate(el, TEXT_CHRS) == " https://example.com/a.png"


def test_missing_attrs_other_tables():
    for table in (ANSI_CHRS, IMTEXT_CHRS):
        assert "Anchor" in translate(ET.fromstring('<p><a name="a">Anchor</a></p>'), table)
        translate(ET.fromstring('<p><img alt="logo"/></p>'), table)
