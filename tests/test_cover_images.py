"""Card images (2026-12-02): picking a picture from a space's own evidence.

The defences are what these tests hold: no request to a private address, no
publisher bytes served as-is, no site logo offered as an article picture, and
no picture chosen that the space's own sources did not offer.
"""

from __future__ import annotations

import datetime as dt
import io

import pytest

from radar import cover_images
from radar.cover_images import CoverImages, cards, looks_generic, page_image, reencode
from radar.db import Database, js

NOW = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc).isoformat(timespec="seconds")


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "cards.db")
    database.init_schema()
    return database


def make_space(db, topic_id, signals: dict[str, str]):
    with db.cursor() as cur:
        cur.execute(
            """INSERT INTO opportunity_spaces
                 (id, version, vertical, use_case, technology, statement, domains, personas,
                  geographies, state, first_seen, last_refresh, pipeline_version)
               VALUES (?,1,'manufacturing',?,'zero_trust_architecture',?,
                       '[]','[]','[]','active','2026-01-01',?, '0.1.0')""",
            (topic_id, f"use_case_{topic_id}", f"A statement for {topic_id}", NOW),
        )
        for signal_id, url in signals.items():
            cur.execute(
                """INSERT OR IGNORE INTO signals
                     (id, source_id, url, publisher, title, published_at, ingested_at, tier,
                      extract, pipeline_version)
                   VALUES (?, 'src', ?, 'A Publisher', ?, '2026-06-01', ?, 1, 'x', '0.1.0')""",
                (signal_id, url, f"Headline {signal_id}", NOW),
            )
            cur.execute(
                "INSERT INTO opportunity_signals (opportunity_id, signal_id, attached_at, refresh_id) "
                "VALUES (?,?,?, 'REF-1')", (topic_id, signal_id, NOW),
            )


def html_with(image: str) -> bytes:
    return f'<html><head><meta property="og:image" content="{image}"></head><body></body></html>'.encode()


# -- parsing ------------------------------------------------------------------------

def test_page_image_prefers_og_and_resolves_relative_urls():
    html = ('<head><meta name="twitter:image" content="https://cdn.example/tw.jpg">'
            '<meta property="og:image" content="/img/hero.jpg"></head>')
    assert page_image(html, "https://news.example/a/b") == "https://news.example/img/hero.jpg"


def test_page_image_ignores_svg_data_and_body_tags():
    assert page_image('<head><meta property="og:image" content="/logo.svg"></head>', "https://x.example/") is None
    assert page_image('<head><meta property="og:image" content="data:image/png;base64,AA"></head>',
                      "https://x.example/") is None
    # A meta tag in the body is page content, not the page's declared picture.
    assert page_image('<head></head><body><meta property="og:image" content="/a.jpg"></body>',
                      "https://x.example/") is None


@pytest.mark.parametrize("url,generic", [
    ("https://cordis.europa.eu/projects/icons/logo_horizon_big.jpg", True),
    ("https://zunastatic.example/images/global/jobs/fb_share.png", True),
    ("https://eu-images.contentstack.com/v3/assets/blt/M9MAJK.jpg", False),
])
def test_generic_pictures_are_recognised_by_name(url, generic):
    assert looks_generic(url) is generic


# -- outbound safety ----------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "http://127.0.0.1/a.jpg", "http://localhost/a.jpg", "http://169.254.169.254/metadata",
    "http://10.0.0.5/x", "http://[::1]/x", "file:///etc/passwd", "ftp://example.com/a",
    "https://example.com:8443/a.jpg",
])
def test_private_and_odd_urls_are_refused(url):
    assert cover_images._allowed_url(url) is False


# -- re-encoding --------------------------------------------------------------------

def _png(width, height):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGBA", (width, height), (240, 112, 0, 255)).save(out, "PNG")
    return out.getvalue()


def test_reencode_returns_a_fresh_jpeg_at_card_width():
    from PIL import Image
    data = reencode(_png(2000, 1000))
    assert data is not None and data.startswith(b"\xff\xd8\xff")
    with Image.open(io.BytesIO(data)) as image:
        assert image.width == cover_images.OUTPUT_WIDTH


def test_reencode_refuses_icons_and_non_images():
    assert reencode(_png(32, 32)) is None
    assert reencode(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>') is None


# -- scanning and choosing ------------------------------------------------------------

def test_candidates_scan_once_skip_dead_hosts_and_drop_shared_pictures(db, tmp_path, monkeypatch):
    make_space(db, "OS001", {
        "SIG-a": "https://news.example/a",
        "SIG-b": "https://jobs.example/1",
        "SIG-c": "https://jobs.example/2",
        "SIG-d": "https://news.google.com/rss/articles/xyz",
    })
    pages = {
        "https://news.example/a": html_with("https://cdn.example/hero.jpg"),
        # Two different pages, one picture: the site's, not the article's.
        "https://jobs.example/1": html_with("https://cdn.example/brand.jpg"),
        "https://jobs.example/2": html_with("https://cdn.example/brand.jpg"),
    }
    calls: list[str] = []

    def fake_fetch(session, url, **kwargs):
        calls.append(url)
        return url, pages[url], "text/html; charset=utf-8"

    monkeypatch.setattr(cover_images, "_fetch", fake_fetch)
    service = CoverImages(db, tmp_path / "img", "test-agent")
    result = service.candidates("OS001")

    assert [c["signal_id"] for c in result["candidates"]] == ["SIG-a"]
    assert result["candidates"][0]["src"] == "/api/signal-images/SIG-a"
    assert result["skipped"] == 1
    assert "https://news.google.com/rss/articles/xyz" not in calls

    calls.clear()
    service.candidates("OS001")
    assert calls == [], "a page is asked once; the answer is kept"


def test_choose_only_accepts_a_picture_the_space_offers(db, tmp_path, monkeypatch):
    make_space(db, "OS001", {"SIG-a": "https://news.example/a"})
    make_space(db, "OS002", {"SIG-z": "https://other.example/z"})
    monkeypatch.setattr(cover_images, "_fetch",
                        lambda s, url, **k: (url, html_with(f"{url}/pic.jpg"), "text/html"))
    service = CoverImages(db, tmp_path / "img", "test-agent")
    service.candidates("OS001")
    service.candidates("OS002")
    monkeypatch.setattr(service, "image_file", lambda url: tmp_path / "x.jpg")

    with pytest.raises(LookupError):
        service.choose("OS001", "SIG-z", "alice")   # another space's source

    chosen = service.choose("OS001", "SIG-a", "alice")
    assert chosen["signal_id"] == "SIG-a" and chosen["chosen_by"] == "alice"
    assert cards(db)["OS001"]["image"]["src"] == "/api/signal-images/SIG-a"

    service.clear("OS001")
    assert service.chosen("OS001") is None


def test_choose_fails_when_the_picture_cannot_be_downloaded(db, tmp_path, monkeypatch):
    make_space(db, "OS001", {"SIG-a": "https://news.example/a"})
    monkeypatch.setattr(cover_images, "_fetch",
                        lambda s, url, **k: (url, html_with("https://cdn.example/p.jpg"), "text/html"))
    service = CoverImages(db, tmp_path / "img", "test-agent")
    service.candidates("OS001")
    monkeypatch.setattr(service, "image_file", lambda url: None)
    with pytest.raises(ValueError):
        service.choose("OS001", "SIG-a", "alice")
    assert service.chosen("OS001") is None


# -- card text ----------------------------------------------------------------------

def test_cards_strip_the_story_label_and_estimate_reading_time(db):
    make_space(db, "OS001", {})
    sections = {
        "summary": {"text": "Plants lose output to unplanned stops.", "signals": []},
        "who_buys_and_why": {"text": "Fictional example: Acme Steel runs 40 plants. " + "word " * 400,
                             "signals": []},
    }
    with db.cursor() as cur:
        cur.execute(
            """INSERT INTO topic_descriptions (opportunity_id, generated_at, topic_version, sections,
                   stripped, prompt_version, model_version, pipeline_version)
               VALUES ('OS001', ?, 1, ?, '[]', 'p', 'm', '0.1.0')""", (NOW, js(sections)))
    card = cards(db)["OS001"]
    assert card["summary"] == "Plants lose output to unplanned stops."
    assert card["story"].startswith("Acme Steel runs 40 plants.")
    assert card["reading_minutes"] == 2
    assert card["image"] is None


# -- the automatic choice ---------------------------------------------------------------

class ScriptedJudge:
    """Stands in for the vision model: returns a fixed verdict, records what it saw."""

    def __init__(self, verdict):
        self.verdict = verdict
        self.seen_images = None

    def complete(self, system, user, **kwargs):
        from radar.llm import LLMResponse
        self.seen_images = kwargs.get("images")
        self.user = user
        return LLMResponse(text=__import__("json").dumps(self.verdict), model="scripted")


def _space_with_two_pictures(db, tmp_path, monkeypatch):
    make_space(db, "OS001", {"SIG-a": "https://news.example/a", "SIG-b": "https://news.example/b"})
    monkeypatch.setattr(cover_images, "_fetch",
                        lambda s, url, **k: (url, html_with(f"{url}/pic.jpg"), "text/html"))
    service = CoverImages(db, tmp_path / "img", "test-agent")
    picture = tmp_path / "p.jpg"
    from PIL import Image
    Image.new("RGB", (800, 600), (10, 120, 200)).save(picture, "JPEG")
    monkeypatch.setattr(service, "image_file", lambda url: picture)
    return service


def test_auto_picks_only_a_picture_the_judge_rated_good(db, tmp_path, monkeypatch):
    service = _space_with_two_pictures(db, tmp_path, monkeypatch)
    llm = ScriptedJudge({"ratings": [{"index": 1, "fit": "poor", "kind": "chart"},
                                     {"index": 2, "fit": "good", "kind": "photo"}],
                         "best": 2, "reason": "A photo of a factory floor."})
    result = cover_images.auto_choose(service, llm, "OS001", apply=True)
    assert result["outcome"] == "chosen" and result["signal_id"] == "SIG-b"
    assert len(llm.seen_images) == 2 and "Opportunity: A statement for OS001" in llm.user
    chosen = service.chosen("OS001")
    assert chosen["chosen_by"] == "auto" and chosen["reason"] == "A photo of a factory floor."


@pytest.mark.parametrize("verdict", [
    {"ratings": [{"index": 1, "fit": "acceptable"}], "best": 1, "reason": "loosely related"},
    {"ratings": [{"index": 1, "fit": "good"}], "best": 7, "reason": "out of range"},
    {"ratings": [], "best": None, "reason": "nothing fits"},
    {"nonsense": True},
])
def test_auto_keeps_the_cover_unless_the_verdict_is_a_clean_good(db, tmp_path, monkeypatch, verdict):
    service = _space_with_two_pictures(db, tmp_path, monkeypatch)
    result = cover_images.auto_choose(service, ScriptedJudge(verdict), "OS001", apply=True)
    assert result["outcome"] == "cover"
    assert service.chosen("OS001") is None


def test_auto_never_replaces_a_persons_choice(db, tmp_path, monkeypatch):
    service = _space_with_two_pictures(db, tmp_path, monkeypatch)
    service.candidates("OS001")
    service.choose("OS001", "SIG-a", "alice")
    llm = ScriptedJudge({"ratings": [{"index": 1, "fit": "good"}], "best": 1, "reason": "x"})
    result = cover_images.auto_choose(service, llm, "OS001", apply=True, force=True)
    assert result["outcome"] == "kept" and llm.seen_images is None
    assert service.chosen("OS001")["chosen_by"] == "alice"


def test_dry_run_stores_nothing(db, tmp_path, monkeypatch):
    service = _space_with_two_pictures(db, tmp_path, monkeypatch)
    llm = ScriptedJudge({"ratings": [{"index": 1, "fit": "good"}], "best": 1, "reason": "x"})
    assert cover_images.auto_choose(service, llm, "OS001", apply=False)["outcome"] == "chosen"
    assert service.chosen("OS001") is None


def test_acceptable_mode_takes_an_acceptable_picture_but_never_a_poor_one(db, tmp_path, monkeypatch):
    service = _space_with_two_pictures(db, tmp_path, monkeypatch)
    verdict = {"ratings": [{"index": 1, "fit": "poor"}, {"index": 2, "fit": "acceptable", "why": "a server room"}],
               "best": None, "reason": "none is good"}
    strict = cover_images.auto_choose(service, ScriptedJudge(verdict), "OS001", apply=False)
    assert strict["outcome"] == "cover"
    loose = cover_images.auto_choose(service, ScriptedJudge(verdict), "OS001", apply=True, min_fit="acceptable")
    assert loose["signal_id"] == "SIG-b" and loose["fit"] == "acceptable"
    assert service.chosen("OS001")["reason"] == "Acceptable fit: a server room"
    poor_only = {"ratings": [{"index": 1, "fit": "poor"}, {"index": 2, "fit": "poor"}], "best": None}
    service.clear("OS001")
    assert cover_images.auto_choose(service, ScriptedJudge(poor_only), "OS001", apply=True,
                                    min_fit="acceptable")["outcome"] == "cover"
