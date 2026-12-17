"""Formatação de valores aninhados em metadados (sem dump de dict Python)."""

from core.metadata.value_format import format_metadata_value
from core.metadata.extractor import _tag_entry
from core.metadata.audio_extractor import _safe_str as audio_safe_str


def test_dict_is_pretty_json_sorted_not_python_repr():
    text = format_metadata_value({"z": 1, "a": {"c": 3, "b": 2}})
    assert "{'a'" not in text
    assert '"a"' in text
    assert '"b"' in text
    # chaves de primeiro nível em ordem: a antes de z
    assert text.index('"a"') < text.index('"z"')
    assert "\n" in text  # indentado


def test_list_is_pretty_json():
    text = format_metadata_value([{"n": 2}, {"n": 1}])
    assert "[\n" in text or text.startswith("[")
    assert "{'n'" not in text


def test_image_tag_entry_uses_formatter():
    entry = _tag_entry("XMP:Foo", {"Author": "A", "Title": "T"}, "exiftool")
    assert entry["value"].startswith("{")
    assert "'Author'" not in entry["value"]
    assert '"Author"' in entry["value"]


def test_audio_safe_str_dict():
    text = audio_safe_str({"BitRate": 128, "Channels": 2})
    assert "'BitRate'" not in text
    assert '"BitRate"' in text
