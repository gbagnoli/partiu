"""HTTP contract for custom and Commons trip banner images."""

from unittest.mock import AsyncMock, patch


def _trip(client):
    response = client.post("/api/trips", json={"name": "Lisbon", "start_date": "2026-06-01"})
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


class TestTripBannerEndpoints:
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

    def test_select_rechecks_requested_page_and_returns_no_content(self, auth_client):
        trip_id = _trip(auth_client)
        with patch(
            "backend.trips.routes.trip_image_service.select_commons_image", new=AsyncMock()
        ) as select:
            response = auth_client.post(f"/api/trips/{trip_id}/image/select", json={"page_id": 441})

        assert response.status_code == 204
        select.assert_awaited_once_with(trip_id, 1, 441)

    def test_image_endpoints_require_sign_in(self, client):
        for method, path, kwargs in (
            ("get", "/api/trips/no-trip/image/search?q=Lisbon", {}),
            ("post", "/api/trips/no-trip/image/select", {"json": {"page_id": 441}}),
            ("post", "/api/trips/no-trip/image", {"files": {"file": ("a.png", b"x", "image/png")}}),
        ):
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401
