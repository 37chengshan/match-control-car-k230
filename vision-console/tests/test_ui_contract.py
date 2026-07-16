from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
JS = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")


def test_first_screen_is_a_compact_application_bar_with_one_primary_action():
    assert 'class="app-bar"' in HTML
    assert HTML.count('class="button primary"') == 1
    assert "radial-gradient" not in CSS
    appbar_rule = re.search(r"\.app-bar\s*\{([^}]+)\}", CSS, re.DOTALL)
    assert appbar_rule and "position: sticky" in appbar_rule.group(1)


def test_video_cards_are_accessible_and_static_cards_do_not_use_popup_shadows():
    for label in ("暂停显示", "占满整行", "关闭画面"):
        assert f'aria-label="{label}"' in HTML
    card_rule = re.search(r"\.video-card\s*\{([^}]+)\}", CSS, re.DOTALL)
    assert card_rule and "box-shadow" not in card_rule.group(1)
    assert "font-family: var(--font-mono)" in CSS


def test_offline_errors_have_persistent_notice_and_diagnostics_drawer():
    assert 'id="system-notice"' in HTML
    assert 'role="alert"' in HTML
    assert 'id="diagnostics-dialog"' in HTML
    assert "K230_OFFLINE" in JS or "K230_OFFLINE" in HTML


def test_pausing_card_releases_mjpeg_subscription_and_breakpoints_follow_guide():
    assert 'removeAttribute("src")' in JS
    assert "info?.stream_fps ?? state.status?.performance?.preview_fps" in JS
    assert "max-width: 759px" in CSS
    assert "max-width: 759px" in CSS


def test_api_text_is_never_rendered_through_inner_html():
    assert ".innerHTML" not in JS


def test_compact_header_and_narrow_screen_accessibility_rules_are_present():
    header = HTML.split('<header class="app-bar">', 1)[1].split("</header>", 1)[0]
    assert 'id="add-card"' not in header
    assert "@media (forced-colors: active)" in CSS
    assert "overflow-wrap: anywhere" in CSS
    assert "min-width: 44px" in CSS
    assert "min-height: 44px" in CSS


def test_layout_updates_preserve_unchanged_mjpeg_nodes_and_sync_accessible_names():
    assert "grid.replaceChildren" not in JS
    assert "grid.insertBefore" in JS
    assert "恢复双列" in JS
    assert 'setAttribute("title"' in JS
    assert 'new EventSource("/api/v1/events/stream")' in JS
