import pytest
from conftest import GOOD_LISTING

from seller_assistant.validate import ListingInvalid, clean_listing, remove_passage, sanitize_html

IDS = ["a" * 24]


def data(**over):
    return {**GOOD_LISTING, "categoryId": IDS[0], **over}


def test_good_listing_passes_unchanged():
    out = clean_listing(data(), category_ids=IDS, seller_text="mug set")
    assert out.title == GOOD_LISTING["title"] and not out.fixes and not out.content_warnings


def test_extra_fields_and_wrong_types_rejected():
    with pytest.raises(ListingInvalid):
        clean_listing({**data(), "suggestedPrice": 499}, category_ids=IDS, seller_text="")
    with pytest.raises(ListingInvalid):
        clean_listing(data(keywords="mug"), category_ids=IDS, seller_text="")


def test_unknown_category_and_short_text_rejected():
    with pytest.raises(ListingInvalid) as e:
        clean_listing(data(categoryId="b" * 24, title="Mug", description="<p>Short</p>"),
                      category_ids=IDS, seller_text="")
    assert len(e.value.errors) == 3


def test_title_fixes():
    out = clean_listing(data(title="AMAZING Ceramic Mug Set only ₹499 ☕ for COFFEE lovers"),
                        category_ids=IDS, seller_text="")
    assert "₹" not in out.title and "☕" not in out.title and "AMAZING" not in out.title
    assert len(out.fixes) == 3


def test_seller_capitals_kept():
    out = clean_listing(data(title="PHILIPS Ceramic Mug Set for Morning Coffee"), category_ids=IDS,
                        seller_text="PHILIPS mug")
    assert out.title.startswith("PHILIPS")


def test_html_sanitized():
    raw = "<p onclick='x'>Nice <a href='http://evil'>mug</a></p><script>alert(1)</script><p></p>"
    assert sanitize_html(raw) == "<p>Nice mug</p>"


def test_keywords_cleaned():
    out = clean_listing(data(keywords=["Mug", "mug", "#coffee", "x", "tea cup", "cups", "gift", "a" * 60]),
                        category_ids=IDS, seller_text="")
    assert out.keywords == ["mug", "coffee", "tea cup", "cups", "gift"]


def test_banned_phrases_removed_unless_seller_said_it():
    desc = GOOD_LISTING["description"].replace("</p>", " It is the best in India.</p>")
    out = clean_listing(data(description=desc), category_ids=IDS, seller_text="")
    assert "best in India" not in out.description and len(out.content_warnings) >= 1
    kept = clean_listing(data(description=desc), category_ids=IDS, seller_text="best in india")
    assert "best in India" in kept.description


def test_remove_passage_list_item_and_sentence():
    d = "<p>Great mug. It is FDA approved. Holds 350 ml.</p><ul><li>Safe</li><li>ISI certified</li></ul>"
    assert remove_passage(d, "FDA approved")[0] == "<p>Great mug. Holds 350 ml.</p><ul><li>Safe</li><li>ISI certified</li></ul>"
    assert "ISI" not in remove_passage(d, "ISI certified")[0]
    assert remove_passage(d, "not there") == (d, False)
