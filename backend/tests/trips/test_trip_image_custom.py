"""Upload and Commons selection safety for trip banner images."""

import asyncio
import io
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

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

    def set_image_fetched_at(self, trip_id, value):
        self.fetched_at = value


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
