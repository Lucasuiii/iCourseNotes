"""Multi-surface theme tokens, accent presets, typography, and Win11 chrome helpers.

Supports three curated surface palettes (clean, paper, sage), light/dark/system
appearance modes, and all six official accent presets from macOS / note.css,
syncing both the Qt shell and the embedded offline reader seamlessly.
"""
from __future__ import annotations

import ctypes
import json
import sys

from PySide6.QtGui import QColor


APPEARANCES: tuple[tuple[str, str], ...] = (
    ('system', '跟随系统'),
    ('light', '浅色'),
    ('dark', '深色'),
)
APPEARANCE_KEYS = tuple(item[0] for item in APPEARANCES)

SURFACES: tuple[tuple[str, str, str, str], ...] = (
    # (key, label, light_preview_hex, dark_preview_hex)
    ('clean', '清朗', '#f4f6f9', '#16181d'),
    ('paper', '暖纸', '#fbf9f4', '#1b1a18'),
    ('sage', '青纸', '#f3f7f4', '#151b18'),
)
SURFACE_KEYS = tuple(item[0] for item in SURFACES)

ACCENTS: tuple[tuple[str, str, str, str], ...] = (
    # (key, label, light_hex, dark_hex)
    ('things', '晴蓝', '#2f6cb0', '#73aae8'),
    ('clay', '赤陶', '#b5532a', '#e8935f'),
    ('perplexity', '青岚', '#1e7a78', '#5ec4c0'),
    ('linear', '极光靛', '#5e6ad2', '#909bf5'),
    ('bear', '绯红', '#b54446', '#e48082'),
    ('graphite', '石墨', '#44413c', '#c8c2b6'),
)
ACCENT_KEYS = tuple(item[0] for item in ACCENTS)
ACCENT_MAP = {key: {'label': label, 'light': light, 'dark': dark}
              for key, label, light, dark in ACCENTS}

_SURFACE_PALETTES = {
    'clean': {
        'light': {
            'paper': '#f9fafb',
            'toolbar': '#ffffff',
            'sidebar': '#f3f5f8',
            'card': '#ffffff',
            'sub_card': '#f7f8fa',
            'elevated': '#ffffff',
            'segment_rail': '#eceff4',
            'segment_active': '#ffffff',
            'hover': 'rgba(20, 32, 56, 0.052)',
            'border': 'rgba(20, 32, 56, 0.095)',
            'border_strong': 'rgba(20, 32, 56, 0.165)',
            'rule': 'rgba(20, 32, 56, 0.08)',
            'text': '#1f242d',
            'text_strong': '#11141a',
            'muted': '#5c6574',
            'faint': '#8791a1',
            'disabled': '#9ca5b4',
            'track': '#e6eaf0',
            'scroll': 'rgba(70, 82, 102, 0.22)',
            'scroll_hover': 'rgba(70, 82, 102, 0.40)',
            'reader_bg': '#fcfcfd',
            'reader_card': '#f3f5f8',
            'reader_callout': '#f2f7fd',
            'reader_callout_edge': '#3b82c4',
            'reader_pending': '#f3f4f6',
            'reader_pending_edge': '#8c96a8',
        },
        'dark': {
            'paper': '#14161a',
            'toolbar': '#1a1d23',
            'sidebar': '#171a20',
            'card': '#1d2027',
            'sub_card': '#232730',
            'elevated': '#252933',
            'segment_rail': '#222630',
            'segment_active': '#2e3340',
            'hover': 'rgba(226, 234, 248, 0.068)',
            'border': 'rgba(226, 234, 248, 0.095)',
            'border_strong': 'rgba(226, 234, 248, 0.165)',
            'rule': 'rgba(226, 234, 248, 0.085)',
            'text': '#dde3ec',
            'text_strong': '#f2f5fa',
            'muted': '#96a0b0',
            'faint': '#6e7787',
            'disabled': '#5c6473',
            'track': '#2c313d',
            'scroll': 'rgba(195, 206, 224, 0.24)',
            'scroll_hover': 'rgba(195, 206, 224, 0.42)',
            'reader_bg': '#14161a',
            'reader_card': '#1d2027',
            'reader_callout': '#1a2433',
            'reader_callout_edge': '#5a97d6',
            'reader_pending': '#1e222a',
            'reader_pending_edge': '#6e788a',
        },
    },
    'paper': {
        'light': {
            'paper': '#faf8f3',
            'toolbar': '#f5f1e9',
            'sidebar': '#f3efe7',
            'card': '#ffffff',
            'sub_card': '#faf8f3',
            'elevated': '#ffffff',
            'segment_rail': '#eae4d8',
            'segment_active': '#ffffff',
            'hover': 'rgba(60, 50, 30, 0.052)',
            'border': 'rgba(60, 50, 30, 0.105)',
            'border_strong': 'rgba(60, 50, 30, 0.18)',
            'rule': 'rgba(60, 50, 30, 0.085)',
            'text': '#2c2a26',
            'text_strong': '#1d1b18',
            'muted': '#6b655c',
            'faint': '#918a7e',
            'disabled': '#a7a095',
            'track': '#e7e2d7',
            'scroll': 'rgba(100, 90, 74, 0.22)',
            'scroll_hover': 'rgba(100, 90, 74, 0.40)',
            'reader_bg': '#fbf9f4',
            'reader_card': '#f3efe5',
            'reader_callout': '#fdf4e3',
            'reader_callout_edge': '#e0a23b',
            'reader_pending': '#eef1f5',
            'reader_pending_edge': '#8a97ab',
        },
        'dark': {
            'paper': '#1b1a18',
            'toolbar': '#22201c',
            'sidebar': '#201e1a',
            'card': '#25231e',
            'sub_card': '#2a2721',
            'elevated': '#2d2a24',
            'segment_rail': '#2b2823',
            'segment_active': '#37332c',
            'hover': 'rgba(255, 245, 225, 0.065)',
            'border': 'rgba(255, 245, 225, 0.095)',
            'border_strong': 'rgba(255, 245, 225, 0.165)',
            'rule': 'rgba(255, 245, 225, 0.085)',
            'text': '#e6e1d6',
            'text_strong': '#f5f0e5',
            'muted': '#a8a194',
            'faint': '#7d776c',
            'disabled': '#69645b',
            'track': '#37332c',
            'scroll': 'rgba(220, 210, 195, 0.24)',
            'scroll_hover': 'rgba(220, 210, 195, 0.42)',
            'reader_bg': '#1b1a18',
            'reader_card': '#26241f',
            'reader_callout': '#2c2619',
            'reader_callout_edge': '#c98d2e',
            'reader_pending': '#22252a',
            'reader_pending_edge': '#6c7789',
        },
    },
    'sage': {
        'light': {
            'paper': '#f4f7f5',
            'toolbar': '#edf3ef',
            'sidebar': '#eaf1ec',
            'card': '#ffffff',
            'sub_card': '#f5f8f6',
            'elevated': '#ffffff',
            'segment_rail': '#e0eae3',
            'segment_active': '#ffffff',
            'hover': 'rgba(26, 56, 42, 0.052)',
            'border': 'rgba(26, 56, 42, 0.10)',
            'border_strong': 'rgba(26, 56, 42, 0.175)',
            'rule': 'rgba(26, 56, 42, 0.085)',
            'text': '#212d27',
            'text_strong': '#131d18',
            'muted': '#586b61',
            'faint': '#809489',
            'disabled': '#96a89e',
            'track': '#dce6df',
            'scroll': 'rgba(64, 96, 80, 0.22)',
            'scroll_hover': 'rgba(64, 96, 80, 0.40)',
            'reader_bg': '#f6f9f7',
            'reader_card': '#ebf2ed',
            'reader_callout': '#edf7f2',
            'reader_callout_edge': '#2b8a6e',
            'reader_pending': '#edf1f3',
            'reader_pending_edge': '#7f939a',
        },
        'dark': {
            'paper': '#141a17',
            'toolbar': '#19211d',
            'sidebar': '#171e1b',
            'card': '#1d2521',
            'sub_card': '#222c27',
            'elevated': '#25302a',
            'segment_rail': '#212a25',
            'segment_active': '#2d3933',
            'hover': 'rgba(218, 242, 228, 0.065)',
            'border': 'rgba(218, 242, 228, 0.095)',
            'border_strong': 'rgba(218, 242, 228, 0.165)',
            'rule': 'rgba(218, 242, 228, 0.085)',
            'text': '#dce7e1',
            'text_strong': '#f0f7f3',
            'muted': '#95aba0',
            'faint': '#6d8278',
            'disabled': '#5a6e65',
            'track': '#2b3731',
            'scroll': 'rgba(186, 214, 200, 0.24)',
            'scroll_hover': 'rgba(186, 214, 200, 0.42)',
            'reader_bg': '#141a17',
            'reader_card': '#1d2521',
            'reader_callout': '#182b24',
            'reader_callout_edge': '#46a889',
            'reader_pending': '#1e2528',
            'reader_pending_edge': '#697e86',
        },
    },
}


def normalize_accent(name: str | None) -> str:
    key = (name or '').strip().lower()
    return key if key in ACCENT_MAP else 'things'


def normalize_surface(name: str | None) -> str:
    key = (name or '').strip().lower()
    return key if key in _SURFACE_PALETTES else 'clean'


def normalize_appearance(name: str | None) -> str:
    key = (name or '').strip().lower()
    return key if key in APPEARANCE_KEYS else 'system'


def _rgba(hex_color: str, alpha: float) -> str:
    color = QColor(hex_color)
    return f'rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.3f})'


def _mix(hex_a: str, hex_b: str, weight_b: float) -> str:
    a, b = QColor(hex_a), QColor(hex_b)
    w = max(0.0, min(1.0, weight_b))
    r = round(a.red() * (1 - w) + b.red() * w)
    g = round(a.green() * (1 - w) + b.green() * w)
    bl = round(a.blue() * (1 - w) + b.blue() * w)
    return f'#{r:02x}{g:02x}{bl:02x}'


def palette_tokens(*, dark: bool = False, accent: str = 'things', surface: str = 'clean') -> dict[str, str]:
    acc_key = normalize_accent(accent)
    surf_key = normalize_surface(surface)
    spec = ACCENT_MAP[acc_key]
    acc = spec['dark'] if dark else spec['light']
    base = dict(_SURFACE_PALETTES[surf_key]['dark' if dark else 'light'])

    if dark:
        base.update({
            'accent': acc,
            'accent_hover': _mix(acc, '#ffffff', 0.14),
            'accent_pressed': _mix(acc, '#000000', 0.14),
            'accent_disabled': _rgba(acc, 0.36),
            'accent_text': '#14161a',
            'accent_soft': _rgba(acc, 0.17 if acc_key != 'graphite' else 0.14),
            'accent_border': _rgba(acc, 0.36 if acc_key != 'graphite' else 0.28),
            'selected': _rgba(acc, 0.20),
            'warning': '#e3a84f',
            'warning_soft': 'rgba(227, 168, 79, 0.16)',
            'danger': '#e57b74',
            'danger_soft': 'rgba(229, 123, 116, 0.16)',
            'success': '#5cb88a',
            'success_soft': 'rgba(92, 184, 138, 0.16)',
        })
    else:
        base.update({
            'accent': acc,
            'accent_hover': _mix(acc, '#000000', 0.10),
            'accent_pressed': _mix(acc, '#000000', 0.19),
            'accent_disabled': _rgba(acc, 0.38),
            'accent_text': '#ffffff',
            'accent_soft': _rgba(acc, 0.105 if acc_key != 'graphite' else 0.095),
            'accent_border': _rgba(acc, 0.28 if acc_key != 'graphite' else 0.24),
            'selected': _rgba(acc, 0.125),
            'warning': '#b36b18',
            'warning_soft': 'rgba(217, 138, 38, 0.13)',
            'danger': '#be4842',
            'danger_soft': 'rgba(194, 76, 69, 0.12)',
            'success': '#257952',
            'success_soft': 'rgba(37, 121, 82, 0.12)',
        })
    return base


def build_stylesheet(*, dark: bool = False, accent: str = 'things', surface: str = 'clean') -> str:
    t = palette_tokens(dark=dark, accent=accent, surface=surface)
    ui_sans = "'Segoe UI Variable Text', 'Segoe UI', 'Microsoft YaHei UI', sans-serif"
    ui_display = "'Segoe UI Variable Display', 'Segoe UI', 'Microsoft YaHei UI', sans-serif"
    ui_mono = "'Cascadia Code', 'Cascadia Mono', 'Consolas', 'Microsoft YaHei UI', monospace"
    return f"""
QWidget {{
    font-family: {ui_sans};
    font-size: 13.5px;
    color: {t['text']};
}}
QMainWindow, QDialog, QWidget#body, QDialog#setup {{
    background: {t['paper']};
}}
QScrollArea {{
    background: transparent;
    border: 0;
}}
QWidget#toolbar {{
    background: {t['toolbar']};
    border-bottom: 1px solid {t['border']};
}}
QWidget#readerBar {{
    background: {t['paper']};
    border-bottom: 1px solid {t['rule']};
}}
QWidget#sidebar {{
    background: {t['sidebar']};
    border-right: 1px solid {t['border']};
}}
QWidget#footerPanel {{
    background: {t['toolbar']};
    border-top: 1px solid {t['border']};
}}
QSplitter::handle {{
    background: {t['border']};
    width: 1px;
}}
QSplitter::handle:hover {{
    background: {t['accent_border']};
}}
QStatusBar {{
    background: {t['toolbar']};
    color: {t['muted']};
    border-top: 1px solid {t['border']};
    font-size: 12px;
    padding: 0 10px;
}}
QStatusBar::item {{
    border: 0;
}}

/* Navigation segmented controls */
QFrame#mainSegments {{
    background: {t['segment_rail']};
    border: 1px solid {t['border']};
    border-radius: 10px;
}}
QPushButton#mainSegment {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 20px;
    color: {t['muted']};
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#mainSegment:hover {{
    color: {t['text']};
    background: {t['hover']};
}}
QPushButton#mainSegment:checked {{
    background: {t['segment_active']};
    border-color: {t['border']};
    color: {t['text_strong']};
    font-weight: 600;
}}

/* Cards & surfaces */
QFrame#card, QFrame#recognitionCard {{
    background: {t['card']};
    border: 1px solid {t['border']};
    border-radius: 14px;
}}
QFrame#subCard {{
    background: {t['sub_card']};
    border: 1px solid {t['border']};
    border-radius: 10px;
}}
QFrame#metricTile {{
    background: {t['card']};
    border: 1px solid {t['border']};
    border-radius: 12px;
}}
QFrame#setupRule, QFrame#rule {{
    background: {t['rule']};
    border: 0;
    max-height: 1px;
}}

/* Typography — Win11 Variable Display + YaHei clean sans */
QLabel#pageTitle {{
    font-family: {ui_display};
    font-size: 21px;
    font-weight: 600;
    color: {t['text_strong']};
}}
QDialog#setup QLabel#heading {{
    font-family: {ui_display};
    font-size: 22px;
    font-weight: 600;
    color: {t['text_strong']};
}}
QLabel#heading {{
    font-family: {ui_display};
    font-size: 19px;
    font-weight: 600;
    color: {t['text_strong']};
}}
QLabel#section {{
    font-family: {ui_display};
    font-size: 16px;
    font-weight: 600;
    color: {t['text_strong']};
}}
QLabel#cardTitle {{
    font-family: {ui_display};
    font-size: 14px;
    font-weight: 600;
    color: {t['text_strong']};
}}
QFrame#promptBanner {{
    background: {t['accent_soft']};
    border: 1px solid {t['accent_border']};
    border-radius: 12px;
}}
QLabel#promptBannerTitle {{
    font-family: {ui_display};
    font-size: 13.5px;
    font-weight: 600;
    color: {t['accent']};
}}
QPushButton#presetButton:checked {{
    background: {t['accent_soft']};
    border: 1.5px solid {t['accent']};
    color: {t['accent']};
    font-weight: 600;
}}
QLabel#muted {{
    color: {t['muted']};
    font-size: 12.5px;
}}
QLabel#faint {{
    color: {t['faint']};
    font-size: 12px;
}}
QLabel#metricValue {{
    font-family: {ui_display};
    font-size: 20px;
    font-weight: 600;
    color: {t['text_strong']};
}}

/* Status pills */
QLabel#statusPill {{
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
    background: {t['hover']};
    color: {t['muted']};
}}
QLabel#statusPill[tone="accent"] {{
    background: {t['accent_soft']};
    color: {t['accent']};
}}
QLabel#statusPill[tone="warning"] {{
    background: {t['warning_soft']};
    color: {t['warning']};
}}
QLabel#statusPill[tone="danger"] {{
    background: {t['danger_soft']};
    color: {t['danger']};
}}
QLabel#statusPill[tone="success"] {{
    background: {t['success_soft']};
    color: {t['success']};
}}

/* Buttons */
QPushButton {{
    background: {t['elevated']};
    border: 1px solid {t['border_strong']};
    border-radius: 8px;
    padding: 6px 13px;
    color: {t['text']};
    font-size: 13px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: {t['hover']};
    border-color: {t['border_strong']};
}}
QPushButton:pressed {{
    background: {t['selected']};
}}
QPushButton:disabled {{
    color: {t['disabled']};
    background: transparent;
    border-color: {t['border']};
}}
QPushButton#primary {{
    background: {t['accent']};
    color: {t['accent_text']};
    border: 1px solid {t['accent']};
    font-weight: 600;
}}
QPushButton#primary:hover {{
    background: {t['accent_hover']};
    border-color: {t['accent_hover']};
}}
QPushButton#primary:pressed {{
    background: {t['accent_pressed']};
    border-color: {t['accent_pressed']};
}}
QPushButton#primary:disabled {{
    background: {t['accent_disabled']};
    border-color: transparent;
    color: {t['accent_text']};
}}
QPushButton#ghostButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 10px;
    color: {t['muted']};
    font-size: 13px;
}}
QPushButton#ghostButton:hover {{
    background: {t['hover']};
    color: {t['text_strong']};
}}
QPushButton#ghostButton:checked {{
    background: {t['accent_soft']};
    border-color: {t['accent_border']};
    color: {t['accent']};
}}
QPushButton#ghostButton:disabled {{
    color: {t['disabled']};
}}
QPushButton#attentionButton {{
    background: {t['elevated']};
    border: 1px solid {t['border_strong']};
    border-radius: 8px;
    padding: 5px 12px;
    color: {t['text']};
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#attentionButton[hasItems="true"] {{
    background: {t['warning_soft']};
    border-color: {t['warning']};
    color: {t['warning']};
    font-weight: 600;
}}
QPushButton#segment {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 4px 12px;
    color: {t['muted']};
    font-size: 12.5px;
}}
QPushButton#segment:hover {{
    background: {t['hover']};
    color: {t['text']};
}}
QPushButton#segment:checked {{
    background: {t['accent_soft']};
    border-color: {t['accent_border']};
    color: {t['accent']};
    font-weight: 600;
}}
QPushButton#setupNav {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    text-align: left;
    padding: 9px 13px;
    color: {t['muted']};
    font-size: 13.5px;
    font-weight: 500;
}}
QPushButton#setupNav:hover {{
    background: {t['hover']};
    color: {t['text']};
}}
QPushButton#setupNav:checked {{
    background: {t['accent_soft']};
    border-color: {t['accent_border']};
    color: {t['accent']};
    font-weight: 600;
}}

/* Menus */
QMenu {{
    background: {t['elevated']};
    border: 1px solid {t['border_strong']};
    border-radius: 10px;
    padding: 6px;
    color: {t['text']};
}}
QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 6px;
    font-size: 13px;
}}
QMenu::item:selected {{
    background: {t['selected']};
    color: {t['text_strong']};
}}
QMenu::separator {{
    height: 1px;
    background: {t['rule']};
    margin: 5px 8px;
}}

/* Inputs & selects */
QLineEdit, QComboBox, QPlainTextEdit {{
    background: {t['elevated']};
    border: 1px solid {t['border_strong']};
    border-radius: 8px;
    padding: 6px 10px;
    color: {t['text']};
    font-size: 13px;
    selection-background-color: {t['selected']};
    selection-color: {t['text_strong']};
}}
QLineEdit#monoField {{
    font-family: {ui_mono};
    font-size: 12.5px;
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {t['accent']};
}}
QLineEdit:read-only {{
    color: {t['muted']};
    background: {t['sub_card']};
}}
QComboBox {{
    padding-right: 24px;
}}
QComboBox::drop-down {{
    border: 0;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background: {t['elevated']};
    border: 1px solid {t['border_strong']};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {t['selected']};
    selection-color: {t['text_strong']};
    outline: 0;
}}
QCheckBox {{
    spacing: 8px;
    color: {t['text']};
}}
QCheckBox::indicator, QListWidget::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {t['border_strong']};
    background: {t['elevated']};
}}
QCheckBox::indicator:hover, QListWidget::indicator:hover {{
    border-color: {t['accent']};
}}
QCheckBox::indicator:checked, QListWidget::indicator:checked {{
    background: {t['accent']};
    border-color: {t['accent']};
}}

/* Trees & lists */
QTreeWidget, QListWidget {{
    border: 0;
    background: transparent;
    outline: 0;
    show-decoration-selected: 0;
}}
QTreeWidget::branch {{
    background: transparent;
}}
QTreeWidget::branch:selected, QTreeWidget::branch:hover {{
    background: transparent;
}}
QTreeWidget::item, QListWidget::item {{
    padding: 7px 8px;
    margin: 1px 0;
    border-radius: 7px;
    color: {t['text']};
    font-size: 13px;
}}
QTreeWidget::item:hover, QListWidget::item:hover {{
    background: {t['hover']};
}}
QTreeWidget::item:selected, QListWidget::item:selected {{
    background: {t['selected']};
    color: {t['text_strong']};
    font-weight: 600;
}}
QListWidget#cardList {{
    background: transparent;
}}
QListWidget#cardList::item {{
    padding: 9px 10px;
    border-radius: 8px;
}}

/* Tabs inside dialogs */
QTabWidget::pane {{
    border: 1px solid {t['border']};
    border-radius: 10px;
    background: {t['elevated']};
    padding: 6px;
}}
QTabBar::tab {{
    background: transparent;
    color: {t['muted']};
    padding: 7px 16px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 500;
}}
QTabBar::tab:selected {{
    background: {t['accent_soft']};
    color: {t['accent']};
    font-weight: 600;
}}

/* Progress bars */
QProgressBar {{
    border: 0;
    border-radius: 4px;
    background: {t['track']};
    height: 7px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: {t['accent']};
    border-radius: 4px;
}}

/* Subtle scrollbars */
QScrollBar:vertical {{
    width: 9px;
    margin: 4px 2px;
    border: 0;
    background: transparent;
}}
QScrollBar::handle:vertical {{
    background: {t['scroll']};
    min-height: 32px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t['scroll_hover']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
    border: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    height: 9px;
    margin: 2px 4px;
    border: 0;
    background: transparent;
}}
QScrollBar::handle:horizontal {{
    background: {t['scroll']};
    min-width: 32px;
    border-radius: 3px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {t['scroll_hover']};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
    border: 0;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}
"""


def reader_theme_script(*, dark: bool = False, accent: str = 'things', surface: str = 'clean', scale: float = 1.0) -> str:
    """Sync the embedded offline reader's accent, surface colors, and font family."""
    t = palette_tokens(dark=dark, accent=accent, surface=surface)
    acc_key = normalize_accent(accent)
    vars_map = {
        '--bg': t['reader_bg'],
        '--text': t['text'],
        '--muted': t['muted'],
        '--faint': t['faint'],
        '--rule': t['rule'],
        '--card': t['reader_card'],
        '--callout': t['reader_callout'],
        '--callout-edge': t['reader_callout_edge'],
        '--pending': t['reader_pending'],
        '--pending-edge': t['reader_pending_edge'],
        '--accent': t['accent'],
        '--accent-soft': t['accent_soft'],
        '--select': t['selected'],
        '--sans': "'Segoe UI Variable Text', 'Segoe UI', 'Microsoft YaHei UI', sans-serif",
        '--serif': "'Segoe UI Variable Display', 'Segoe UI', 'Microsoft YaHei UI', sans-serif",
    }
    scheme = 'dark' if dark else 'light'
    return (
        f'(function(){{'
        f'if(window.ICSApp){{ICSApp.setAccent({json.dumps(acc_key)});ICSApp.setScale({scale:.2f});}}'
        f'var r=document.documentElement;r.style.colorScheme={json.dumps(scheme)};'
        f'var v={json.dumps(vars_map)};'
        f'for(var k in v){{r.style.setProperty(k,v[k]);}}'
        f'}})();'
    )


def _colorref(hex_color: str) -> int:
    color = QColor(hex_color)
    return color.red() | (color.green() << 8) | (color.blue() << 16)


def apply_window_chrome(widget, *, dark: bool = False, accent: str = 'things', surface: str = 'clean') -> None:
    """Blend the Windows 11 native title bar with the active toolbar surface."""
    if sys.platform != 'win32':
        return
    try:
        from PySide6.QtCore import QEvent, QObject, Qt

        widget._chrome_spec = (bool(dark), str(accent), str(surface))
        if not hasattr(widget, '_chrome_filter'):
            class _ChromeFilter(QObject):
                def eventFilter(self, obj, event):
                    if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange):
                        spec = getattr(obj, '_chrome_spec', None)
                        if spec:
                            apply_window_chrome(obj, dark=spec[0], accent=spec[1], surface=spec[2])
                    return False

            filt = _ChromeFilter(widget)
            widget.installEventFilter(filt)
            widget._chrome_filter = filt
        if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            return
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        t = palette_tokens(dark=dark, accent=accent, surface=surface)
        dark_value = ctypes.c_int(1 if dark else 0)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_value), ctypes.sizeof(dark_value))
        caption = ctypes.c_int(_colorref(t['toolbar']))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
        text = ctypes.c_int(_colorref(t['text_strong']))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), ctypes.sizeof(text))
    except Exception:
        pass
