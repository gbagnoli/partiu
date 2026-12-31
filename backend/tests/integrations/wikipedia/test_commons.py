"""Wikimedia Commons search and selection protections."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.integrations.wikipedia import commons


def _page(page_id=7, license_name="CC0", url="https://upload.wikimedia.org/file.jpg"):
    return {
        "ns": 6,
        "pageid": page_id,
        "title": "File:Lisbon waterfront.jpg",
        "imageinfo": [
            {
                "mime": "image/jpeg",
                "url": url,
                "thumburl": url,
                "extmetadata": {"LicenseShortName": {"value": license_name}},
            }
        ],
    }


class TestCommonsSearch:
    def test_compatibility_search_uses_page_one_category_fallback(self):
        api = AsyncMock(
            side_effect=[commons.CommonsError("busy", 502), {"query": {"pages": [_page()]}}]
        )
        with patch("backend.integrations.wikipedia.commons._api", api):
            result = asyncio.run(commons.search_commons("Lisbon"))

        assert result[0]["page_id"] == 7
        assert api.await_count == 2

    def test_page_one_search_error_falls_back_without_category_cursor(self):
        api = AsyncMock(
            side_effect=[commons.CommonsError("busy", 502), {"query": {"pages": [_page()]}, "continue": {"gcmcontinue": "x"}}]
        )
        with patch("backend.integrations.wikipedia.commons._api", api):
            result = asyncio.run(commons.search_page("Lisbon", 1))

        assert result["items"][0]["page_id"] == 7
        assert result["next_page"] is None

    def test_search_page_returns_legacy_items_and_page_cursor(self):
        response = {"query": {"pages": [_page()]}, "continue": {"gsroffset": 30}}
        with patch(
            "backend.integrations.wikipedia.commons._api", new=AsyncMock(return_value=response)
        ) as api:
            result = asyncio.run(commons.search_page("Lisbon", 2))

        assert result["provider"] == "commons"
        assert result["next_page"] == 3
        assert result["items"][0]["page_id"] == 7
        call = api.await_args
        assert call is not None
        assert call.args[0]["gsroffset"] == 30

    def test_uses_category_fallback_when_keyword_search_is_busy(self):
        api = AsyncMock(
            side_effect=[commons.CommonsError("busy", 502), {"query": {"pages": [_page()]}}]
        )
        with patch("backend.integrations.wikipedia.commons._api", api):
            result = asyncio.run(commons.search_commons("Lisbon"))

        assert result == [
            {
                "page_id": 7,
                "title": "File:Lisbon waterfront.jpg",
                "thumbnail_url": "https://upload.wikimedia.org/file.jpg",
                "source_url": "https://commons.wikimedia.org/wiki/File:Lisbon_waterfront.jpg",
                "license": "CC0",
            }
        ]
        assert api.await_count == 2
        assert api.await_args_list[1].args[0]["generator"] == "categorymembers"
        assert api.await_args_list[1].args[0]["gcmtitle"] == "Category:Lisbon"

    def test_search_filters_non_free_license_and_untrusted_thumbnail(self):
        data = {
            "query": {
                "pages": [
                    _page(7, "CC BY-SA 4.0"),
                    _page(8, "Public domain", "https://evil.example/file.jpg"),
                    _page(9, "Public domain", "https://upload.wikimedia.org/file.png"),
                ]
            }
        }
        with patch("backend.integrations.wikipedia.commons._api", new=AsyncMock(return_value=data)):
            result = asyncio.run(commons.search_commons("Lisbon"))

        assert [row["page_id"] for row in result] == [9]
        assert result[0]["license"] == "Public domain"


class TestCommonsSelection:
    def test_selection_rechecks_license_before_fetching(self):
        response = {"query": {"pages": [_page(7, "CC BY-SA 4.0")]}}
        with (
            patch(
                "backend.integrations.wikipedia.commons._api", new=AsyncMock(return_value=response)
            ),
            patch("backend.integrations.wikipedia.commons.httpx.AsyncClient") as client,
            pytest.raises(commons.CommonsError) as error,
        ):
            asyncio.run(commons.select_commons_image(7))

        assert error.value.status_code == 422
        client.assert_not_called()

    def test_selection_rejects_non_upload_hosts_before_fetching(self):
        response = {"query": {"pages": [_page(url="https://evil.example/file.jpg")]}}
        with (
            patch(
                "backend.integrations.wikipedia.commons._api", new=AsyncMock(return_value=response)
            ),
            patch("backend.integrations.wikipedia.commons.httpx.AsyncClient") as client,
            pytest.raises(commons.CommonsError) as error,
        ):
            asyncio.run(commons.select_commons_image(7))

        assert error.value.status_code == 502
        client.assert_not_called()
