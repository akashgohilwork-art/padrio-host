"""
Unit tests for Padrio RPA Scraper and Table Parser
"""

import pytest
from padrio.scraper import PadrioScraper, ClipboardManager, SecurityChallengeEncountered


def test_parse_tabular_tsv():
    tsv_data = "ID\tProduct\tPrice\tQty\n101\tWidget A\t$19.99\t50\n102\tWidget B\t$29.99\t20"
    scraper = PadrioScraper()
    records = scraper.parse_tabular_text(tsv_data)
    assert len(records) == 2
    assert records[0]["ID"] == "101"
    assert records[0]["Product"] == "Widget A"
    assert records[0]["Price"] == "$19.99"
    assert records[0]["Qty"] == "50"
    assert records[1]["ID"] == "102"


def test_parse_tabular_csv():
    csv_data = "First,Last,Role\nAlice,Smith,Engineer\nBob,Jones,Designer"
    scraper = PadrioScraper()
    records = scraper.parse_tabular_text(csv_data)
    assert len(records) == 2
    assert records[0]["First"] == "Alice"
    assert records[0]["Role"] == "Engineer"
    assert records[1]["Last"] == "Jones"


def test_security_challenge_detection():
    scraper = PadrioScraper()
    safe_content = "Normal order confirmation #12345"
    scraper.check_for_security_challenges(safe_content)  # Should not raise

    challenge_content = "Access Denied: Please verify you are human to proceed."
    with pytest.raises(SecurityChallengeEncountered) as excinfo:
        scraper.check_for_security_challenges(challenge_content)
    assert "verify you are human" in str(excinfo.value)


def test_clipboard_set_get():
    test_str = "PADRIO_SCRAPER_UNIT_TEST_123"
    ClipboardManager.set_text(test_str)
    read_str = ClipboardManager.get_text()
    assert read_str == test_str
