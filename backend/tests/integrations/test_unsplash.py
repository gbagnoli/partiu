"""Unsplash API validation and attribution behavior."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.integrations import unsplash


def _photo(photo_id="abc-123"):
    return {
        "id": photo_id,
        "alt_description": "Lisbon roofs",
        "urls": {
            "small": "https://images.unsplash.com/photo-small",
            "regular": "https://images.unsplash.com/photo-regular?ixid=abc&w=1080&q=80",
        },
        "links": {
            "html": "https://unsplash.com/photos/abc-123",
            "download_location": "https://api.unsplash.com/photos/abc-123/download",
        },
        "user": {"name": "A Photographer", "links": {"html": "https://unsplash.com/@photo"}},
    }


class TestUnsplashSearch:
    def test_enabled_requires_key_and_unsplash_provider(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        monkeypatch.delenv("IMAGE_SEARCH_PROVIDER", raising=False)
        assert unsplash.enabled()
        monkeypatch.setenv("IMAGE_SEARCH_PROVIDER", "commons")
        assert not unsplash.enabled()

    def test_search_formats_items_and_adds_attribution_parameters(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        with patch(
            "backend.integrations.unsplash._json_get",
            new=AsyncMock(return_value={"results": [_photo()], "total_pages": 4}),
        ) as api:
            result = asyncio.run(unsplash.search("Lisbon", 2))

        assert result["next_page"] == 3
        assert result["provider"] == "unsplash"
        assert result["items"][0]["photographer"] == "A Photographer"
        assert "utm_source=partiu" in result["items"][0]["source_url"]
        call = api.await_args
        assert call is not None
        assert call.kwargs["params"]["content_filter"] == "high"
        assert call.kwargs["params"]["orientation"] == "landscape"

    def test_search_discards_untrusted_photo_links(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        photo = _photo()
        photo["urls"]["small"] = "https://evil.example/photo"
        with patch(
            "backend.integrations.unsplash._json_get",
            new=AsyncMock(return_value={"results": [photo], "total_pages": 1}),
        ):
            result = asyncio.run(unsplash.search("Lisbon"))
        assert result["items"] == []

    def test_search_skips_malformed_items(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        malformed = _photo()
        malformed["urls"] = None
        with patch(
            "backend.integrations.unsplash._json_get",
            new=AsyncMock(return_value={"results": [None, "bad", malformed], "total_pages": 1}),
        ):
            result = asyncio.run(unsplash.search("Lisbon"))
        assert result["items"] == []


class TestUnsplashSelection:
    def test_selection_rejects_explicit_commons_provider(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        monkeypatch.setenv("IMAGE_SEARCH_PROVIDER", "commons")
        with (
            patch("backend.integrations.unsplash._json_get", new=AsyncMock()) as api,
            pytest.raises(unsplash.UnsplashError) as error,
        ):
            asyncio.run(unsplash.select("abc-123"))
        assert error.value.status_code == 503
        api.assert_not_awaited()

    def test_selection_calls_download_event_and_uses_resized_image(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        api = AsyncMock(side_effect=[_photo(), {"url": "https://images.unsplash.com/download"}])
        with (
            patch("backend.integrations.unsplash._json_get", api),
            patch("backend.integrations.unsplash._download", new=AsyncMock(return_value=b"image")) as download,
        ):
            data, credit = asyncio.run(unsplash.select("abc-123"))

        assert data == b"image"
        assert api.await_count == 2
        second_call = api.await_args_list[1]
        assert second_call is not None
        assert second_call.args[0] == _photo()["links"]["download_location"]
        download_call = download.await_args
        assert download_call is not None
        assert "w=1920" in download_call.args[0]
        assert credit["photographer"] == "A Photographer"

    def test_selection_rejects_mismatched_metadata_before_download(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        with (
            patch("backend.integrations.unsplash._json_get", new=AsyncMock(return_value=_photo("other"))),
            patch("backend.integrations.unsplash._download", new=AsyncMock()) as download,
            pytest.raises(unsplash.UnsplashError) as error,
        ):
            asyncio.run(unsplash.select("abc-123"))
        assert error.value.status_code == 502
        download.assert_not_awaited()

    def test_selection_rejects_bad_id_before_request(self, monkeypatch):
        monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "secret")
        with (
            patch("backend.integrations.unsplash._json_get", new=AsyncMock()) as api,
            pytest.raises(unsplash.UnsplashError) as error,
        ):
            asyncio.run(unsplash.select("../secret"))
        assert error.value.status_code == 422
        api.assert_not_awaited()
