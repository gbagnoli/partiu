"""HTTP contract for custom and Commons trip banner images."""

import io
from unittest.mock import AsyncMock, patch

from PIL import Image


def _trip(client):
    response = client.post("/api/trips", json={"name": "Lisbon", "start_date": "2026-06-01"})
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


class TestTripBannerEndpoints:
    def test_selected_unsplash_credit_flows_through_trip_reads_and_clears_on_upload(
        self, auth_client, tmp_path
    ):
        trip_id = _trip(auth_client)
        image_buffer = io.BytesIO()
        Image.new("RGB", (12, 8), (20, 90, 130)).save(image_buffer, "PNG")
        credit = {
            "photographer": "A Photographer",
            "photographer_url": "https://unsplash.com/@artist",
            "source_url": "https://unsplash.com/photos/photo-id",
        }
        destination = tmp_path / "cover.webp"
        with (
            patch("backend.trips.image_service.trip_image_path", return_value=destination),
            patch(
                "backend.trips.image_service.unsplash.select",
                new=AsyncMock(return_value=(image_buffer.getvalue(), credit)),
            ),
        ):
            selected = auth_client.post(
                f"/api/trips/{trip_id}/image/select", json={"photo_id": "photo-id"}
            )
            detail = auth_client.get(f"/api/trips/{trip_id}").json()
            listed = auth_client.get("/api/trips").json()["trips"]
            upload = auth_client.post(
                f"/api/trips/{trip_id}/image",
                files={"file": ("replacement.png", image_buffer.getvalue(), "image/png")},
            )
            detail_after_upload = auth_client.get(f"/api/trips/{trip_id}").json()
            listed_after_upload = auth_client.get("/api/trips").json()["trips"]

        assert selected.status_code == 200
        assert detail["image_credit"] == credit
        assert next(row for row in listed if row["id"] == trip_id)["image_credit"] == credit
        assert upload.status_code == 204
        assert detail_after_upload["image_credit"] is None
        assert next(row for row in listed_after_upload if row["id"] == trip_id)["image_credit"] is None

    def test_upload_accepts_supported_image_and_returns_no_content(self, auth_client):
        trip_id = _trip(auth_client)
        with patch("backend.trips.routes.trip_image_service.upload_image") as upload:
            response = auth_client.post(
                f"/api/trips/{trip_id}/image",
                files={"file": ("banner.png", b"png bytes", "image/png")},
            )

        assert response.status_code == 204
        upload.assert_called_once_with(trip_id, 1, b"png bytes")

    def test_upload_rejects_non_image_mime_before_service(self, auth_client):
        trip_id = _trip(auth_client)
        with patch("backend.trips.routes.trip_image_service.upload_image") as upload:
            response = auth_client.post(
                f"/api/trips/{trip_id}/image",
                files={"file": ("banner.svg", b"<svg/>", "image/svg+xml")},
            )

        assert response.status_code == 415
        upload.assert_not_called()

    def test_upload_rejects_payload_over_ten_mib(self, auth_client):
        trip_id = _trip(auth_client)
        with patch("backend.trips.routes.trip_image_service.upload_image") as upload:
            response = auth_client.post(
                f"/api/trips/{trip_id}/image",
                files={"file": ("banner.webp", b"x" * (10 * 1024 * 1024 + 1), "image/webp")},
            )

        assert response.status_code == 413
        upload.assert_not_called()

    def test_search_returns_commons_contract_and_private_cache(self, auth_client):
        trip_id = _trip(auth_client)
        result = [
            {
                "page_id": 441,
                "title": "File:Lisbon waterfront.jpg",
                "thumbnail_url": "https://upload.wikimedia.org/thumb.jpg",
                "source_url": "https://commons.wikimedia.org/wiki/File:Lisbon_waterfront.jpg",
                "license": "CC0",
            }
        ]
        with patch(
            "backend.trips.routes.trip_image_service.search_commons",
            new=AsyncMock(return_value=result),
        ) as search:
            response = auth_client.get(
                f"/api/trips/{trip_id}/image/search", params={"q": " Lisbon "}
            )

        assert response.status_code == 200
        assert response.json() == result
        search.assert_awaited_once_with(trip_id, 1, " Lisbon ")

    def test_paginated_search_uses_default_provider_contract(self, auth_client):
        trip_id = _trip(auth_client)
        result = {"items": [], "next_page": 3, "provider": "unsplash"}
        with patch(
            "backend.trips.routes.trip_image_service.search_images",
            new=AsyncMock(return_value=result),
        ) as search:
            response = auth_client.get(
                f"/api/trips/{trip_id}/image/search", params={"q": "Lisbon", "page": 2}
            )

        assert response.status_code == 200
        assert response.json() == result
        search.assert_awaited_once_with(trip_id, 1, "Lisbon", 2)

    def test_select_rechecks_requested_page_and_returns_no_content(self, auth_client):
        trip_id = _trip(auth_client)
        with patch(
            "backend.trips.routes.trip_image_service.select_commons_image", new=AsyncMock()
        ) as select:
            response = auth_client.post(f"/api/trips/{trip_id}/image/select", json={"page_id": 441})

        assert response.status_code == 204
        select.assert_awaited_once_with(trip_id, 1, 441)

    def test_unsplash_selection_returns_persistent_credit(self, auth_client):
        trip_id = _trip(auth_client)
        credit = {"photographer": "A Photographer", "photographer_url": "https://unsplash.com/@artist", "source_url": "https://unsplash.com/photos/id"}
        with patch(
            "backend.trips.routes.trip_image_service.select_unsplash_image",
            new=AsyncMock(return_value=credit),
        ) as select:
            response = auth_client.post(
                f"/api/trips/{trip_id}/image/select", json={"photo_id": "photo-id"}
            )

        assert response.status_code == 200
        assert response.json() == credit
        select.assert_awaited_once_with(trip_id, 1, "photo-id")

    def test_image_endpoints_require_sign_in(self, client):
        for method, path, kwargs in (
            ("get", "/api/trips/no-trip/image/search?q=Lisbon", {}),
            ("post", "/api/trips/no-trip/image/select", {"json": {"page_id": 441}}),
            ("post", "/api/trips/no-trip/image", {"files": {"file": ("a.png", b"x", "image/png")}}),
        ):
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401
