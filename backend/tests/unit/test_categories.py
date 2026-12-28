"""Built-in merchant keyword rules."""

from __future__ import annotations


def test_keywords_match_words_not_pieces_of_words() -> None:
    from munshi.ledger import categories as cat

    # Names that only contain a keyword inside another word are not that category.
    for name in ("Digital Wellness Clinic", "Metropolitan Traders", "Tollywood Studio",
                 "Microscope Supplies", "Dispatch Services"):  # fmt: skip
        assert cat.keyword_category(name) not in {
            "Insurance",
            "Travel & transport",
            "Personal care",
        }
    assert cat.keyword_category("Microscope Supplies") != "Subscriptions & software"
    # ...while the real ones, including how card alerts cut them short, still match.
    assert cat.keyword_category("DIGIT GENERAL INSURANCE") == "Insurance"
    assert cat.keyword_category("Digit") == "Insurance"
    assert cat.keyword_category("Delhi Metro Recharge") == "Mobile & internet"  # recharge first
    assert cat.keyword_category("Delhi Metro") == "Travel & transport"
    assert cat.keyword_category("NH Toll Plaza") == "Travel & transport"
    assert cat.keyword_category("MICROSBUS") == "Subscriptions & software"
    assert cat.keyword_category("Microsoft") == "Subscriptions & software"
    assert cat.keyword_category("Glow Spa") == "Personal care"
