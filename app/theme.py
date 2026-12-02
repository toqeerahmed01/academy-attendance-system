"""Safe academy theme colors shared by branding controls and page rendering."""

import re


DEFAULT_PRIMARY_COLOR = "#173a63"
DEFAULT_ACCENT_COLOR = "#1d8a78"
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
_DARK_TEXT = "#142033"


def normalize_hex_color(value):
    if not isinstance(value, str) or not _HEX_COLOR.fullmatch(value):
        raise ValueError("Choose a valid six-digit hex color.")
    return value.lower()


def safe_hex_color(value, fallback):
    try:
        return normalize_hex_color(value)
    except ValueError:
        return fallback


def _relative_luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(first, second):
    first_luminance = _relative_luminance(first)
    second_luminance = _relative_luminance(second)
    lighter, darker = max(first_luminance, second_luminance), min(first_luminance, second_luminance)
    return (lighter + 0.05) / (darker + 0.05)


def primary_text_color(background):
    return "#ffffff" if _contrast_ratio(background, "#ffffff") >= _contrast_ratio(background, _DARK_TEXT) else _DARK_TEXT


def accessible_color_ink(color):
    if _contrast_ratio(color, "#ffffff") >= 4.5:
        return color
    channels = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
    for percentage in range(95, 0, -5):
        candidate = "#" + "".join(f"{channel * percentage // 100:02x}" for channel in channels)
        if _contrast_ratio(candidate, "#ffffff") >= 4.5:
            return candidate
    return "#595959"
