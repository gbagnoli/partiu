"""Upload and Commons selection safety for trip banner images."""

import asyncio
import io
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from backend.integrations.unsplash import UnsplashError
from backend.trips.errors import TripError
from backend.trips.image_service import TripImageService
from backend.trips.repository import TripRepository


def _image_bytes(fmt: str = "JPEG", size: tuple[int, int] = (12, 8)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (30, 80, 120)).save(output, format=fmt)
    return output.getvalue()


def _oriented_jpeg_bytes() -> bytes:
    output = io.BytesIO()
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90° clockwise when displayed.
    exif[270] = "private image description"
    Image.new("RGB", (12, 8), (30, 80, 120)).save(output, format="JPEG", exif=exif)
    return output.getvalue()


class _Repository:
    def __init__(self):
        self.fetched_at = None
        self.credit = None

    def set_image_fetched_at(self, trip_id, value):
        self.fetched_at = value
        self.credit = None

    def set_image_credit(self, trip_id, value, credit):
        self.fetched_at = value
        self.credit = credit


class TestTripImageProcessing:
    def test_upload_reencodes_jpeg_as_webp_and_replaces_atomically(self, tmp_path, monkeypatch):
        destination = tmp_path / "banner.webp"
        destination.write_bytes(b"old banner")
        repository = _Repository()
        service = TripImageService(cast(TripRepository, repository))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)

        service.upload_image("trip-1", 1, _image_bytes())

        with Image.open(destination) as result:
            assert result.format == "WEBP"
            assert result.size == (12, 8)
        assert repository.fetched_at

    def test_upload_applies_exif_orientation_and_removes_metadata(self, tmp_path, monkeypatch):
        destination = tmp_path / "banner.webp"
        service = TripImageService(cast(TripRepository, _Repository()))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)

        service.upload_image("trip-1", 1, _oriented_jpeg_bytes())

        with Image.open(destination) as result:
            assert result.format == "WEBP"
            assert result.size == (8, 12)
            assert not result.getexif()
            assert "exif" not in result.info

    @pytest.mark.parametrize("data", [b"not an image", _image_bytes("BMP")])
    def test_upload_rejects_unsupported_or_invalid_data_without_replacing_current(
        self, tmp_path, monkeypatch, data
    ):
        destination = tmp_path / "banner.webp"
        destination.write_bytes(b"previous")
        service = TripImageService(cast(TripRepository, _Repository()))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)

        with pytest.raises(TripError):
            service.upload_image("trip-1", 1, data)

        assert destination.read_bytes() == b"previous"

    def test_upload_enforces_encoded_input_limit(self):
        with pytest.raises(TripError) as error:
            from backend.trips.image_service import _webp_image

            _webp_image(b"x" * (10 * 1024 * 1024 + 1))
        assert error.value.status_code == 413

    def test_upload_requires_trip_access(self, monkeypatch):
        service = TripImageService(cast(TripRepository, _Repository()))
        monkeypatch.setattr(service, "_can_access", lambda *_: False)
        with pytest.raises(TripError) as error:
            service.upload_image("trip-1", 7, _image_bytes())
        assert error.value.status_code == 404


class TestCommonsTripImageSelection:
    def test_selection_rechecks_page_and_writes_processed_image(self, tmp_path, monkeypatch):
        destination = tmp_path / "banner.webp"
        repository = _Repository()
        service = TripImageService(cast(TripRepository, repository))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)

        with patch(
            "backend.trips.image_service.commons.select_commons_image",
            new=AsyncMock(return_value=_image_bytes("PNG")),
        ) as select:
            asyncio.run(service.select_commons_image("trip-1", 1, 123))

        select.assert_awaited_once_with(123)
        with Image.open(destination) as result:
            assert result.format == "WEBP"
        assert repository.fetched_at

    def test_failed_commons_download_preserves_existing_banner(self, tmp_path, monkeypatch):
        destination = tmp_path / "banner.webp"
        destination.write_bytes(b"previous")
        service = TripImageService(cast(TripRepository, _Repository()))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)

        with (
            patch(
                "backend.trips.image_service.commons.select_commons_image",
                new=AsyncMock(side_effect=TripError("unavailable", 502)),
            ),
            pytest.raises(TripError),
        ):
            asyncio.run(service.select_commons_image("trip-1", 1, 123))

        assert destination.read_bytes() == b"previous"


class TestUnsplashTripImageSelection:
    def test_selection_persists_credit_and_processed_image(self, tmp_path, monkeypatch):
        destination = tmp_path / "banner.webp"
        repository = _Repository()
        service = TripImageService(cast(TripRepository, repository))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)
        credit = {
            "photographer": "A Photographer",
            "photographer_url": "https://unsplash.com/@artist",
            "source_url": "https://unsplash.com/photos/example",
        }

        with patch(
            "backend.trips.image_service.unsplash.select",
            new=AsyncMock(return_value=(_image_bytes("PNG"), credit)),
        ) as select:
            result = asyncio.run(service.select_unsplash_image("trip-1", 1, "photo-id"))

        select.assert_awaited_once_with("photo-id")
        assert result == credit
        assert repository.credit == credit
        with Image.open(destination) as image:
            assert image.format == "WEBP"

    def test_failed_unsplash_replacement_preserves_image_and_credit(self, tmp_path, monkeypatch):
        destination = tmp_path / "banner.webp"
        destination.write_bytes(b"old image")
        repository = _Repository()
        repository.credit = {"photographer": "Existing"}
        service = TripImageService(cast(TripRepository, repository))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr("backend.trips.image_service.trip_image_path", lambda _: destination)

        with (
            patch(
                "backend.trips.image_service.unsplash.select",
                new=AsyncMock(side_effect=UnsplashError("unavailable", 502)),
            ),
            pytest.raises(TripError),
        ):
            asyncio.run(service.select_unsplash_image("trip-1", 1, "photo-id"))

        assert destination.read_bytes() == b"old image"
        assert repository.credit == {"photographer": "Existing"}

    def test_failed_random_refresh_preserves_existing_credit(self, monkeypatch):
        repository = _Repository()
        repository.credit = {"photographer": "Existing"}
        service = TripImageService(cast(TripRepository, repository))
        monkeypatch.setattr(service, "_can_access", lambda *_: True)
        monkeypatch.setattr(service, "_resolve_destination_city", lambda _: "Paris")
        monkeypatch.setattr("backend.trips.image_service.fetch_trip_image", AsyncMock(return_value=False))
        monkeypatch.setattr("backend.trips.image_service.find_trip_image", lambda _: None)

        with pytest.raises(TripError):
            asyncio.run(service.refresh_trip_image("trip-1", 1))

        assert repository.credit == {"photographer": "Existing"}
