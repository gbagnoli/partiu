"""Small, defensive Wikimedia Commons search and image download client."""

from __future__ import annotations

from urllib.parse import quote

import httpx

API_URL = "https://commons.wikimedia.org/w/api.php"
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
HEADERS = {
    "User-Agent": "Partiu/1.0 (self-hosted travel planner; https://github.com/thiagodsti/partiu)"
}


class CommonsError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def _license(info: dict) -> str | None:
    metadata = info.get("extmetadata") or {}
    for key in ("LicenseShortName", "UsageTerms", "License"):
        value = metadata.get(key, {})
        text = value.get("value", "") if isinstance(value, dict) else str(value)
        normalized = " ".join(text.lower().replace("-", " ").split())
        if normalized == "cc0" or normalized.startswith("cc0 "):
            return "CC0"
        if normalized.startswith("public domain") or normalized in {"pd", "pdm"}:
            return "Public domain"
    return None


async def _api(params: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            response = await client.get(API_URL, params=params, headers=HEADERS)
        response.raise_for_status()
        data = response.json()
        if data.get("error"):
            raise CommonsError("Wikimedia Commons search is temporarily unavailable", 502)
        return data
    except (httpx.HTTPError, ValueError) as exc:
        raise CommonsError("Wikimedia Commons is unavailable", 502) from exc


async def search_commons(query: str) -> list[dict]:
    result = await search_page(query, 1)
    return result["items"]


async def search_page(query: str, page: int = 1) -> dict:
    """Return one bounded Commons results page in the shared image-search shape."""
    page = max(1, min(int(page), 1000))
    query = " ".join(query.split())[:200]
    if not query:
        return {"items": [], "next_page": None, "provider": "commons"}
    params = {
        "action": "query", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6,
        "gsrlimit": 30, "gsroffset": (page - 1) * 30,
        "prop": "imageinfo", "iiprop": "url|extmetadata|mime",
        "iiurlwidth": 800,
        "iiextmetadatafilter": "LicenseShortName|UsageTerms|License",
        "format": "json", "formatversion": 2,
    }
    search_failed = False
    try:
        data = await _api(params)
    except CommonsError:
        if page > 1:
            raise
        search_failed = True
        data = {}
    items = _format_search_results(data)
    if page == 1 and not items:
        # Match the compatibility search's category-index fallback when the
        # Commons keyword index is empty or temporarily behind.
        try:
            category = await _api(
                {
                    "action": "query", "generator": "categorymembers",
                    "gcmtitle": "Category:" + query[:1].upper() + query[1:],
                    "gcmtype": "file", "gcmlimit": 40,
                    "prop": "imageinfo", "iiprop": "url|extmetadata|mime",
                    "iiurlwidth": 800,
                    "iiextmetadatafilter": "LicenseShortName|UsageTerms|License",
                    "format": "json", "formatversion": 2,
                }
            )
        except CommonsError as exc:
            raise CommonsError("Wikimedia Commons search is temporarily unavailable", 502) from exc
        items = _format_search_results(category)
        # A category continuation is not a keyword-search offset, so expose no
        # integer next-page cursor when the fallback supplied the results.
        if not items and search_failed:
            raise CommonsError("Wikimedia Commons search is temporarily unavailable", 502)
        return {"items": items, "next_page": None, "provider": "commons"}
    continuation = data.get("continue")
    return {
        "items": items,
        "next_page": page + 1 if continuation and page < 1000 else None,
        "provider": "commons",
    }


def _format_search_results(data: dict) -> list[dict]:
    results = []
    for page in data.get("query", {}).get("pages", []):
        infos = page.get("imageinfo") or []
        if page.get("ns") != 6 or not infos:
            continue
        info = infos[0]
        license_name = _license(info)
        thumb = info.get("thumburl")
        title_path = quote(page.get("title", "").replace(" ", "_"), safe=":")
        source = f"https://commons.wikimedia.org/wiki/{title_path}"
        if (
            license_name
            and _is_upload_url(thumb)
            and info.get("mime") in {"image/jpeg", "image/png", "image/webp"}
        ):
            results.append(
                {
                    "page_id": page["pageid"],
                    "title": page.get("title", ""),
                    "thumbnail_url": thumb,
                    "source_url": source,
                    "license": license_name,
                }
            )
    return results


async def select_commons_image(page_id: int) -> bytes:
    if page_id <= 0:
        raise CommonsError("Invalid Commons page id", 422)
    data = await _api(
        {
            "action": "query",
            "pageids": page_id,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|mime",
            "iiurlwidth": 1600,
            "iiextmetadatafilter": "LicenseShortName|UsageTerms|License",
            "format": "json",
            "formatversion": 2,
        }
    )
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing") is not None or pages[0].get("ns") != 6:
        raise CommonsError("Commons image not found", 404)
    infos = pages[0].get("imageinfo") or []
    if not infos or not _license(infos[0]):
        raise CommonsError("This image is not public domain or CC0", 422)
    if infos[0].get("mime") not in {"image/jpeg", "image/png", "image/webp"}:
        raise CommonsError("This Commons file is not a supported image", 422)
    url = infos[0].get("thumburl") or infos[0].get("url", "")
    if not _is_upload_url(url):
        raise CommonsError("Commons returned an unsupported image URL", 502)
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
            async with client.stream("GET", url, headers=HEADERS) as response:
                response.raise_for_status()
                length = response.headers.get("content-length")
                if length and int(length) > MAX_DOWNLOAD_BYTES:
                    raise CommonsError("The Commons image is too large", 413)
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_DOWNLOAD_BYTES:
                        raise CommonsError("The Commons image is too large", 413)
                return bytes(chunks)
    except CommonsError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise CommonsError("Could not download the Commons image", 502) from exc


def _is_upload_url(url: str | None) -> bool:
    if not url:
        return False
    parsed = httpx.URL(url)
    return (
        parsed.scheme == "https"
        and parsed.host == "upload.wikimedia.org"
        and parsed.port in (None, 443)
    )
