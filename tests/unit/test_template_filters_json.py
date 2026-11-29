"""``ha_display`` shows dict and list values as JSON, never as a Python repr (st-mysql-02)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from jinja2 import Environment

from hyperadmin.views.template_filters import register_template_filters


def _render(value: Any) -> str:
    env = Environment(autoescape=True)
    register_template_filters(env)
    request = SimpleNamespace(state=SimpleNamespace(hyperadmin_timezone=None))
    return env.from_string("{{ value|ha_display }}").render(request=request, value=value)


def test_dict_is_shown_as_indented_json() -> None:
    """
    Scenario: the detail page shows JSON
      Given a JSON column holding {"a": [1, null, true]}
      When  ha_display renders it
      Then  the output is a <pre> with double quotes, null and true
    """
    out = _render({"a": [1, None, True]})
    assert out.startswith('<pre class="ha-json">')
    assert "&#34;a&#34;" in out
    assert "null" in out
    assert "true" in out
    assert "None" not in out


def test_json_text_is_escaped_and_keeps_unicode() -> None:
    """
    Scenario: JSON text is HTML-escaped and not \\u-escaped
      Given a value with markup and a snowman
      When  ha_display renders it
      Then  the markup is escaped and the snowman is shown as is
    """
    out = _render(["<b>", "☃"])
    assert "<b>" not in out
    assert "&lt;b&gt;" in out
    assert "☃" in out


def test_non_serialisable_values_fall_back_to_str() -> None:
    """
    Scenario: a value JSON cannot encode does not raise
      Given a list holding an object that is not JSON-serialisable
      When  ha_display renders it
      Then  the object is shown through str()
    """
    out = _render([object])
    assert "class" in out


def test_empty_list_is_shown_as_json() -> None:
    """
    Scenario: an empty list is [] and not blank
      Given an empty list
      When  ha_display renders it
      Then  the output holds []
    """
    assert "[]" in _render([])
