"""Fetches and caches a trip's destination photo from Wikipedia — a distinct
concern from trip CRUD, kept out of service.py."""

import asyncio
import io
import random
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from ..integrations import unsplash
from ..integrations.wikipedia import commons
from ..integrations.wikipedia.client import (
    atomic_write_image,
    fetch_trip_image,
    find_trip_image,
    trip_image_path,
)
from .errors import TripError
from .repository import TripRepository

UPLOAD_MAX_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 50_000_000
MAX_IMAGE_DIMENSION = 1920


def _webp_image(data: bytes) -> bytes:
    if len(data) > UPLOAD_MAX_BYTES:
        raise TripError("The image is too large", 413)
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in {"JPEG", "PNG", "WEBP"}:
                raise TripError("Upload a JPEG, PNG, or WebP image", 415)
            if probe.width * probe.height > MAX_IMAGE_PIXELS:
                raise TripError("The image is too large", 413)
            image = ImageOps.exif_transpose(probe).convert("RGB")
            image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)
    except TripError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise TripError("That file is not a valid image", 422)
    output = io.BytesIO()
    image.save(output, "WEBP", quality=82, method=4)
    return output.getvalue()


class TripImageService:
    def __init__(self, repository: TripRepository | None = None):
        self._repository = repository or TripRepository()

    def _resolve_destination_city(self, trip_id: str) -> str | None:
        """The city whose photo becomes this trip's cover.

        A **typed** destination wins: those are the only places a person chose,
        they are already populated places (the picker filters to city/town/
        village), and they are all a trip with no flights has. One is picked at
        random, so "find a different image" on a multi-stop trip can move
        between its cities rather than re-rolling photos of the first one.

        Only when there are none does this fall back to the destination
        airport's city, then to the last flight's arrival airport — which is why
        a rail or road trip had no cover photo at all before: an IATA code was
        the only handle.
        """
        destinations = self._repository.list_destinations([trip_id]).get(trip_id, [])
        names = [
            cleaned
            for place in destinations
            if (cleaned := place["name"].split("(")[0].split(",")[0].strip())
        ]
        if names:
            return random.choice(names)

        iata = self._repository.get_destination_airport(trip_id)
        if not iata:
            iata = self._repository.get_last_flight_arrival_airport(trip_id)
        if not iata:
            return None

        city = self._repository.get_airport_city(iata) or iata
        # Strip parenthetical suffix (e.g. "Paris (Roissy-en-France)" → "Paris")
        # then strip region/state suffix (e.g. "London, Essex" → "London")
        if city:
            city = city.split("(")[0].split(",")[0].strip()
        return city or iata

    async def search_commons(
        self, trip_id: str, user_id: int, query: str
    ) -> list[dict]:
        self._require_access(trip_id, user_id)
        try:
            return await commons.search_commons(query)
        except commons.CommonsError as exc:
            raise TripError(str(exc), exc.status_code) from exc

    async def search_images(self, trip_id: str, user_id: int, query: str, page: int) -> dict:
        self._require_access(trip_id, user_id)
        if unsplash.enabled():
            try:
                return await unsplash.search(query, page)
            except unsplash.UnsplashError as exc:
                raise TripError(str(exc), exc.status_code) from exc
        try:
            return await commons.search_page(query, page)
        except commons.CommonsError as exc:
            raise TripError(str(exc), exc.status_code) from exc

    async def select_commons_image(self, trip_id: str, user_id: int, page_id: int) -> None:
        self._require_access(trip_id, user_id)
        try:
            data = await commons.select_commons_image(page_id)
        except commons.CommonsError as exc:
            raise TripError(str(exc), exc.status_code) from exc
        converted = await asyncio.to_thread(_webp_image, data)
        await asyncio.to_thread(atomic_write_image, trip_image_path(trip_id), converted)
        self._repository.set_image_fetched_at(trip_id, _now_iso())

    async def select_unsplash_image(self, trip_id: str, user_id: int, photo_id: str) -> dict[str, str]:
        self._require_access(trip_id, user_id)
        try:
            data, credit = await unsplash.select(photo_id)
        except unsplash.UnsplashError as exc:
            raise TripError(str(exc), exc.status_code) from exc
        converted = await asyncio.to_thread(_webp_image, data)
        await asyncio.to_thread(atomic_write_image, trip_image_path(trip_id), converted)
        self._repository.set_image_credit(trip_id, _now_iso(), credit)
        return credit

    def upload_image(self, trip_id: str, user_id: int, data: bytes) -> None:
        self._require_access(trip_id, user_id)
        converted = _webp_image(data)
        atomic_write_image(trip_image_path(trip_id), converted)
        self._repository.set_image_fetched_at(trip_id, _now_iso())

    def _require_access(self, trip_id: str, user_id: int) -> None:
        if not self._can_access(trip_id, user_id):
            raise TripError("Trip not found", 404)

    async def get_trip_image_path(self, trip_id: str, user_id: int) -> Path:
        """Return the on-disk Path to the trip's cached destination photo,
        fetching it on first request. Raises TripError if none is available."""
        if not self._can_access(trip_id, user_id):
            raise TripError("Trip not found", 404)
        trip = self._repository.get_by_id(trip_id)
        if trip is None:
            raise TripError("Trip not found", 404)

        existing = find_trip_image(trip_id)
        if existing:
            return existing

        # Already attempted and failed — don't hammer Wikipedia on every request
        if trip.image_fetched_at:
            raise TripError("No image available", 404)

        city_name = self._resolve_destination_city(trip_id)
        if not city_name:
            raise TripError("No destination city found", 404)

        success = await fetch_trip_image(trip_id, city_name)
        self._repository.set_image_fetched_at(trip_id, _now_iso())

        existing = find_trip_image(trip_id)
        if success and existing:
            return existing

        raise TripError("No image available", 404)

    async def refresh_trip_image(self, trip_id: str, user_id: int) -> None:
        """Fetch a different random image, preserving the current one on failure."""
        if not self._can_access(trip_id, user_id):
            raise TripError("Trip not found", 404)

        city_name = self._resolve_destination_city(trip_id)
        if not city_name:
            raise TripError("No destination city found", 404)

        success = await fetch_trip_image(trip_id, city_name, force_refresh=True)

        if success and find_trip_image(trip_id):
            self._repository.set_image_fetched_at(trip_id, _now_iso())
            return

        raise TripError("No image available", 404)

    def _can_access(self, trip_id: str, user_id: int) -> bool:
        from ..auth import can_access_trip
        from ..database import db_conn

        with db_conn() as conn:
            return can_access_trip(trip_id, user_id, conn)


def _now_iso() -> str:
    from ..utils import now_iso

    return now_iso()


trip_image_service = TripImageService()
