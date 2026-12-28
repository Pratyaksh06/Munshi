import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from munshi.platform.config import Settings
from munshi.platform.logging_setup import RedactingFilter, redact


class TestLoopbackOnly:
    @pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.2"])
    def test_loopback_allowed(self, host: str, tmp_path: Path) -> None:
        Settings(data_dir=tmp_path, host=host)

    @pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "myhost"])  # noqa: S104
    def test_non_loopback_refused(self, host: str, tmp_path: Path) -> None:
        with pytest.raises(ValidationError, match="non-loopback"):
            Settings(data_dir=tmp_path, host=host)

    def test_explicit_override(self, tmp_path: Path) -> None:
        Settings(data_dir=tmp_path, host="192.168.1.10", allow_non_loopback=True)


class TestRedaction:
    @pytest.mark.parametrize(
        ("message", "leaked"),
        [
            ("Sent Rs.1,250.00 from a/c XXXX1234", "1,250"),
            ("Sent Rs.1,250.00 from a/c XXXX1234", "1234"),
            ("UPI to someone@okexample ok", "someone@okexample"),
            ("INR 500 credited", "500"),
            ("₹75,000 salary", "75,000"),
            ("UPI Ref 412345678901", "412345678901"),
            ("card ****5678 used", "5678"),
            ("mail me at a.b@example.com", "a.b@example.com"),
        ],
    )
    def test_sensitive_values_masked(self, message: str, leaked: str) -> None:
        assert leaked not in redact(message)

    def test_ordinary_text_kept(self) -> None:
        assert redact("gmail sync finished: 12 new artifacts") == (
            "gmail sync finished: 12 new artifacts"
        )

    def test_filter_applies_to_format_args(self) -> None:
        record = logging.LogRecord(
            "x", logging.INFO, __file__, 1, "debit %s on %s", ("Rs. 999", "XXXX4321"), None
        )
        RedactingFilter().filter(record)
        assert "999" not in record.getMessage()
        assert "4321" not in record.getMessage()
