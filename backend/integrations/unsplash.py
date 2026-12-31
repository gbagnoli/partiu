"""Unsplash image search and download client with bounded, host-checked requests."""

from __future__ import annotations

import os

import httpx

API_URL = "https://api.unsplash.com"
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
HEADERS = {"User-Agent": "Partiu/1.0 (self-hosted travel planner)"}


class UnsplashError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def enabled() -> bool:
    provider = os.getenv("IMAGE_SEARCH_PROVIDER", "unsplash").strip().lower()
    return provider == "unsplash" and bool(os.getenv("UNSPLASH_ACCESS_KEY", "").strip())


def _key() -> str:
    key = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()
    if not key:
        raise UnsplashError("Unsplash is not configured", 503)
    return key


def _auth_headers() -> dict[str, str]:
    return {**HEADERS, "Authorization": f"Client-ID {_key()}"}


def _api_error(response: httpx.Response) -> UnsplashError:
    status = response.status_code
    if status in {401, 403}:
        return UnsplashError("Unsplash request failed", 502)
    return UnsplashError("Unsplash request failed", status if 400 <= status < 500 else 502)


async def _json_get(url: str, *, params: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            response = await client.get(url, params=params, headers=_auth_headers())
        if not response.is_success:
            raise _api_error(response)
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid Unsplash response")
        return data
    except UnsplashError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise UnsplashError("Unsplash is unavailable", 502) from exc


def _attribution_url(value: str) -> str:
    try:
        parsed = httpx.URL(value)
    except (TypeError, ValueError, httpx.InvalidURL):
        return ""
    if parsed.scheme != "https" or parsed.host != "unsplash.com" or parsed.port not in (None, 443):
        return ""
    return str(parsed.copy_add_param("utm_source", "partiu").copy_add_param("utm_medium", "referral"))


def _photo_id(value: str) -> bool:
    return bool(value) and len(value) <= 128 and all(c.isalnum() or c in "-_" for c in value)


def _format_photo(photo: dict) -> dict | None:
    if not isinstance(photo, dict):
        return None
    photo_id = photo.get("id")
    urls = photo.get("urls") or {}
    user = photo.get("user") or {}
    links = photo.get("links") or {}
    if not isinstance(urls, dict) or not isinstance(user, dict) or not isinstance(links, dict):
        return None
    user_links = user.get("links") or {}
    if not isinstance(user_links, dict):
        return None
    thumb = urls.get("small") or urls.get("thumb")
    source = _attribution_url(links.get("html") or "")
    photographer_url = _attribution_url(user_links.get("html") or "")
    if not (isinstance(photo_id, str) and _photo_id(photo_id) and _is_image_url(thumb) and source and photographer_url):
        return None
    title = photo.get("alt_description") or photo.get("description") or "Unsplash photo"
    photographer = user.get("name") or user.get("username") or "Unknown photographer"
    if not isinstance(title, str) or not isinstance(photographer, str):
        return None
    return {
        "photo_id": photo_id,
        "title": title,
        "thumbnail_url": thumb,
        "source_url": source,
        "license": "Unsplash License",
        "photographer": photographer,
        "photographer_url": photographer_url,
    }


def _is_image_url(value: str | None) -> bool:
    if not value:
        return False
    try:
        parsed = httpx.URL(value)
    except (TypeError, ValueError, httpx.InvalidURL):
        return False
    return parsed.scheme == "https" and parsed.host == "images.unsplash.com" and parsed.port in (None, 443)


async def search(query: str, page: int = 1) -> dict:
    query = " ".join(query.split())[:200]
    page = max(1, min(int(page), 1000))
    if not query:
        return {"items": [], "next_page": None, "provider": "unsplash"}
    data = await _json_get(
        f"{API_URL}/search/photos",
        params={"query": query, "page": page, "per_page": 20, "orientation": "landscape", "content_filter": "high"},
    )
    results = data.get("results", [])
    if not isinstance(results, list):
        results = []
    items = [item for photo in results if (item := _format_photo(photo))]
    total_pages = data.get("total_pages")
    next_page = page + 1 if isinstance(total_pages, int) and page < min(total_pages, 1000) else None
    return {"items": items, "next_page": next_page, "provider": "unsplash"}


async def _download(url: str) -> bytes:
    if not _is_image_url(url):
        raise UnsplashError("Unsplash returned an unsupported image URL", 502)
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
            async with client.stream("GET", url, headers=HEADERS) as response:
                if not response.is_success:
                    raise _api_error(response)
                length = response.headers.get("content-length")
                if length and int(length) > MAX_DOWNLOAD_BYTES:
                    raise UnsplashError("The Unsplash image is too large", 413)
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_DOWNLOAD_BYTES:
                        raise UnsplashError("The Unsplash image is too large", 413)
                return bytes(chunks)
    except UnsplashError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise UnsplashError("Could not download the Unsplash image", 502) from exc


async def select(photo_id: str) -> tuple[bytes, dict]:
    if not enabled():
        raise UnsplashError("Unsplash is not enabled", 503)
    if not _photo_id(photo_id):
        raise UnsplashError("Invalid Unsplash photo id", 422)
    photo = await _json_get(f"{API_URL}/photos/{photo_id}")
    if photo.get("id") != photo_id:
        raise UnsplashError("Unsplash returned mismatched photo metadata", 502)
    item = _format_photo(photo)
    if not item:
        raise UnsplashError("Unsplash returned invalid photo metadata", 502)
    links = photo.get("links") or {}
    download_location = links.get("download_location")
    if not isinstance(download_location, str):
        raise UnsplashError("Unsplash returned an unsupported download link", 502)
    try:
        parsed = httpx.URL(download_location)
    except httpx.InvalidURL as exc:
        raise UnsplashError("Unsplash returned an unsupported download link", 502) from exc
    if parsed.scheme != "https" or parsed.host != "api.unsplash.com" or parsed.port not in (None, 443):
        raise UnsplashError("Unsplash returned an unsupported download link", 502)
    await _json_get(download_location)
    urls = photo.get("urls") or {}
    # Keep Unsplash's ixid and request a resized JPEG to stay within the local
    # save limit. The event endpoint is still called first as required by API terms.
    image_url = urls.get("regular") or urls.get("raw")
    if not _is_image_url(image_url):
        raise UnsplashError("Unsplash returned an unsupported image URL", 502)
    assert isinstance(image_url, str)
    image_url = str(httpx.URL(image_url).copy_set_param("w", "1920").copy_set_param("fm", "jpg").copy_set_param("q", "85"))
    data = await _download(image_url)
    credit = {
        "photographer": item["photographer"],
        "photographer_url": item["photographer_url"],
        "source_url": item["source_url"],
    }
    return data, credit
