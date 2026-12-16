"""Тесты валидации загружаемых файлов."""

from __future__ import annotations

from concierge_bot.bot.validation import validate_upload


class TestValidateUpload:
    """Тесты validate_upload."""

    def test_valid_txt(self):
        assert validate_upload("doc.txt", 1024, "text/plain", 20) is None

    def test_valid_md(self):
        assert validate_upload("readme.md", 1024, "text/markdown", 20) is None

    def test_bad_extension(self):
        err = validate_upload("virus.exe", 1024, "application/octet-stream", 20)
        assert err is not None
        assert ".exe" in err

    def test_too_large(self):
        err = validate_upload("big.pdf", 21 * 1024 * 1024, "application/pdf", 20)
        assert err is not None
        assert "слишком большой" in err

    def test_bad_mime(self):
        err = validate_upload("doc.txt", 1024, "application/x-msdownload", 20)
        assert err is not None
        assert "MIME" in err
