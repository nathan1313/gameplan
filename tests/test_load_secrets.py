"""Tests for load_secrets.py — specifically the _parse_env_line helper."""

import pytest

from gameplan.load_secrets import (
    _parse_env_line,
    _is_valid_env_var_name,
    _strip_inline_comment,
)


class TestParseEnvLine:
    def test_strips_inline_comments(self):
        """KEY=value # comment should parse as KEY="value"."""
        result = _parse_env_line("KEY=value # comment")
        assert result == ("KEY", "value")

    def test_handles_export_prefix(self):
        """export FOO=bar should parse as FOO="bar", not export FOO."""
        result = _parse_env_line("export FOO=bar")
        assert result == ("FOO", "bar")

    def test_preserves_hash_inside_quotes(self):
        """KEY="value # with hash" should keep the hash inside quotes."""
        result = _parse_env_line('KEY="value # with hash"')
        assert result == ("KEY", "value # with hash")

    def test_preserves_hash_inside_single_quotes(self):
        """KEY='value # with hash' should keep the hash inside quotes."""
        result = _parse_env_line("KEY='value # with hash'")
        assert result == ("KEY", "value # with hash")

    def test_rejects_invalid_env_var_names(self):
        """123FOO=bar should be rejected (can't start with digit)."""
        result = _parse_env_line("123FOO=bar")
        assert result is None

    def test_rejects_empty_key(self):
        """=bar should be rejected."""
        result = _parse_env_line("=bar")
        assert result is None

    def test_rejects_key_with_space(self):
        """FOO BAR=baz should be rejected."""
        result = _parse_env_line("FOO BAR=baz")
        assert result is None

    def test_strips_quotes_double(self):
        """KEY="value" should strip the quotes."""
        result = _parse_env_line('KEY="value"')
        assert result == ("KEY", "value")

    def test_strips_quotes_single(self):
        """KEY='value' should strip the quotes."""
        result = _parse_env_line("KEY='value'")
        assert result == ("KEY", "value")

    def test_skips_comment_lines(self):
        """# comment should be skipped."""
        result = _parse_env_line("# comment")
        assert result is None

    def test_skips_empty_lines(self):
        """Empty lines should be skipped."""
        result = _parse_env_line("")
        assert result is None

    def test_skips_whitespace_only_lines(self):
        """Whitespace-only lines should be skipped."""
        result = _parse_env_line("   \n")
        assert result is None

    def test_skips_lines_without_equals(self):
        """Lines without = should be skipped."""
        result = _parse_env_line("KEYVALUE")
        assert result is None

    def test_export_with_spaces(self):
        """export   FOO=bar should parse as FOO="bar"."""
        result = _parse_env_line("export   FOO=bar")
        assert result == ("FOO", "bar")


class TestIsValidEnvVarName:
    def test_valid_names(self):
        assert _is_valid_env_var_name("FOO") is True
        assert _is_valid_env_var_name("foo") is True
        assert _is_valid_env_var_name("_FOO") is True
        assert _is_valid_env_var_name("FOO_BAR") is True
        assert _is_valid_env_var_name("FOO123") is True
        assert _is_valid_env_var_name("a") is True

    def test_invalid_names(self):
        assert _is_valid_env_var_name("123FOO") is False
        assert _is_valid_env_var_name("FOO-BAR") is False
        assert _is_valid_env_var_name("FOO.BAR") is False
        assert _is_valid_env_var_name("FOO BAR") is False
        assert _is_valid_env_var_name("") is False


class TestStripInlineComment:
    def test_strips_comment(self):
        """value # comment should strip the comment."""
        result = _strip_inline_comment("value # comment")
        assert result == "value"

    def test_preserves_hash_in_double_quotes(self):
        """value "# comment" should preserve the quoted portion."""
        result = _strip_inline_comment('value "# comment"')
        assert result == 'value "# comment"'

    def test_preserves_hash_in_single_quotes(self):
        """value '# comment' should preserve the quoted portion."""
        result = _strip_inline_comment("value '# comment'")
        assert result == "value '# comment'"

    def test_no_comment(self):
        """value with no comment should be unchanged."""
        result = _strip_inline_comment("value")
        assert result == "value"

    def test_hash_at_start(self):
        """# comment at start should be preserved (not a comment marker)."""
        result = _strip_inline_comment("# not a comment")
        assert result == "# not a comment"

    def test_escaped_quote(self):
        """value "#" inside quotes should be preserved."""
        result = _strip_inline_comment('foo "#" bar')
        assert result == 'foo "#" bar'
