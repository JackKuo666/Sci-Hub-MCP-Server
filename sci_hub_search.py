import ipaddress
import logging
import math
import os
import re
import secrets
import socket
from urllib.parse import quote, unquote, urljoin, urlparse

import requests
import urllib3  # noqa: F401  (kept as a dependency of requests; warnings are NOT suppressed)
from bs4 import BeautifulSoup
from scihub import SciHub

try:
    from curl_cffi import requests as curl_requests
except Exception:  # pragma: no cover - optional dependency
    curl_requests = None

DEFAULT_SCIHUB_BASE_URL = "https://sci-hub.fr"
DEFAULT_TIMEOUT_SECONDS = 20.0
MAX_TIMEOUT_SECONDS = 120.0
MAX_NUM_RESULTS = 100
MAX_REDIRECTS = 5
DEFAULT_MAX_PDF_BYTES = 200 * 1024 * 1024
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

LOGGER = logging.getLogger(__name__)
logging.getLogger("scihub").setLevel(logging.ERROR)


def _get_http_client_name():
    requested = os.getenv("SCIHUB_HTTP_CLIENT", "").strip().lower()
    if requested in {"curl_cffi", "requests"}:
        if requested == "curl_cffi" and curl_requests is None:
            LOGGER.warning("SCIHUB_HTTP_CLIENT=curl_cffi requested but curl_cffi is not installed. Falling back to requests.")
            return "requests"
        return requested

    if requested:
        LOGGER.warning("Unknown SCIHUB_HTTP_CLIENT=%r. Falling back to auto selection.", requested)
    return "curl_cffi" if curl_requests is not None else "requests"


def _normalize_mirror(value):
    """Convert mirror URL/host input to host format."""
    raw = (value or "").strip()
    if not raw:
        return ""

    if "\\" in raw or "\x00" in raw or any(ch.isspace() for ch in raw):
        return ""

    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.netloc or parsed.path or "").strip().strip("/")
    # Host only: drop path, then any userinfo ("user:pass@") before the host.
    host = host.split("/")[0].rsplit("@", 1)[-1]
    if not host or ".." in host:
        return ""

    return host


def _parse_bool_env(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _tls_verify():
    """TLS certificate verification; disable only explicitly via SCIHUB_TLS_VERIFY=0."""
    return _parse_bool_env("SCIHUB_TLS_VERIFY", True)


def _get_max_pdf_bytes():
    raw = os.getenv("SCIHUB_MAX_PDF_BYTES")
    if not raw:
        return DEFAULT_MAX_PDF_BYTES
    try:
        value = int(raw)
        if value <= 0:
            raise ValueError("max bytes must be positive")
        return value
    except ValueError:
        LOGGER.warning("Invalid SCIHUB_MAX_PDF_BYTES=%r. Falling back to %d", raw, DEFAULT_MAX_PDF_BYTES)
        return DEFAULT_MAX_PDF_BYTES


class UnsafeURLError(requests.exceptions.RequestException):
    """Raised when a URL (or redirect target) is not a public http(s) URL."""


def _is_public_ip(value):
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global and not ip.is_multicast


def _is_public_http_url(url):
    """True only for http(s) URLs without userinfo whose host resolves exclusively to public IPs."""
    try:
        parsed = urlparse(url or "")
        if parsed.scheme not in {"http", "https"}:
            return False
        if "@" in parsed.netloc or "\\" in parsed.netloc:
            return False
        host = (parsed.hostname or "").strip().rstrip(".").lower()
        if not host or host == "localhost" or host.endswith(".localhost"):
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False

    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return _is_public_ip(host)
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    addresses = {info[4][0] for info in infos}
    return bool(addresses) and all(_is_public_ip(address) for address in addresses)


def _safe_request(session, method, url, **kwargs):
    """Issue a request, following redirects manually and validating every hop is a public URL.

    Note: DNS is resolved here for validation and again by the HTTP client, so a DNS-rebinding
    race is not fully closed; use network egress controls for stronger isolation.
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not _is_public_http_url(current):
            raise UnsafeURLError("blocked_non_public_url")
        response = session.request(method, current, allow_redirects=False, verify=_tls_verify(), **kwargs)
        location = response.headers.get("location")
        if response.status_code not in {301, 302, 303, 307, 308} or not location:
            return response
        response.close()
        current = urljoin(current, location)
        if response.status_code in {301, 302, 303}:
            method = "get"
            kwargs.pop("data", None)
    raise UnsafeURLError("too_many_redirects")


def _get_timeout():
    raw = os.getenv("SCIHUB_TIMEOUT_SECONDS")
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        timeout = float(raw)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        return min(timeout, MAX_TIMEOUT_SECONDS)
    except ValueError:
        LOGGER.warning("Invalid SCIHUB_TIMEOUT_SECONDS=%r. Falling back to %.1f", raw, DEFAULT_TIMEOUT_SECONDS)
        return DEFAULT_TIMEOUT_SECONDS


def _build_session():
    client_name = _get_http_client_name()
    if client_name == "curl_cffi":
        session = curl_requests.Session(impersonate=os.getenv("SCIHUB_IMPERSONATE", "chrome124"))
    else:
        session = requests.Session()

    session.headers.update(
        {
            "User-Agent": os.getenv("SCIHUB_USER_AGENT", DEFAULT_USER_AGENT),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": os.getenv("SCIHUB_REFERER", "https://sci-hub.ren/"),
        }
    )

    cookie_header = os.getenv("SCIHUB_COOKIE", "").strip()
    if cookie_header:
        session.headers["Cookie"] = cookie_header

    proxy = os.getenv("SCIHUB_PROXY", "").strip()
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}

    return session


def _sanitize_filename(name):
    cleaned = re.sub(r"[^\w.\-]+", "_", name or "paper.pdf").strip("._")
    if not cleaned:
        cleaned = "paper.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned


def _default_download_dir():
    configured = os.getenv("SCIHUB_DOWNLOAD_DIR", "").strip()
    if configured:
        return os.path.realpath(os.path.expanduser(configured))
    return os.path.realpath(os.path.join(os.path.expanduser("~"), "Downloads"))


def _looks_like_vm_path(path):
    normalized = path.replace("\\", "/")
    return normalized.startswith("/home/claude/") or normalized.startswith("/sessions/")


def _is_within(root, path):
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:
        return False


def _prepare_output_path(output_path, pdf_url):
    """Resolve a safe, not-yet-existing target path confined to the download root.

    The root is SCIHUB_DOWNLOAD_DIR (default ~/Downloads). Relative paths resolve under it.
    Raises ValueError/FileExistsError/OSError instead of writing outside the root,
    through symlinks, or over existing files.
    """
    requested = (output_path or "").strip()
    if "\x00" in requested or "\x00" in (pdf_url or ""):
        raise ValueError("NUL characters are not allowed in output_path or pdf_url")
    if ".." in re.split(r"[\\/]", requested):
        raise ValueError("'..' segments are not allowed in output_path")

    root = _default_download_dir()
    os.makedirs(root, exist_ok=True)
    root = os.path.realpath(root)

    parsed = urlparse(pdf_url or "")
    fallback_name = _sanitize_filename(os.path.basename(parsed.path) or "paper.pdf")

    if not requested:
        candidate = os.path.join(root, fallback_name)
    elif _looks_like_vm_path(requested):
        candidate = os.path.join(root, _sanitize_filename(os.path.basename(requested)))
    else:
        expanded = os.path.expanduser(requested)
        if not os.path.isabs(expanded):
            expanded = os.path.join(root, expanded)
        candidate = os.path.abspath(expanded)
        if not os.path.basename(candidate):
            raise ValueError("output_path must include a file name")
        candidate = os.path.join(os.path.dirname(candidate), _sanitize_filename(os.path.basename(candidate)))

    if os.path.islink(candidate):
        raise ValueError("output_path must not be a symbolic link")

    parent = os.path.realpath(os.path.dirname(candidate))
    if not _is_within(root, parent):
        raise ValueError(f"output_path must be inside the download directory ({root})")
    target = os.path.join(parent, os.path.basename(candidate))
    if target == root or not _is_within(root, target):
        raise ValueError(f"output_path must be a file inside the download directory ({root})")
    if os.path.lexists(target):
        raise FileExistsError(f"Refusing to overwrite existing path: {target}")

    os.makedirs(parent, exist_ok=True)
    test_path = os.path.join(root, f".__scihub_write_test_{os.getpid()}")
    with open(test_path, "wb"):
        pass
    os.remove(test_path)
    return target


def _get_configured_mirrors():
    """Build prioritized mirror list."""
    primary = _normalize_mirror(os.getenv("SCIHUB_BASE_URL", DEFAULT_SCIHUB_BASE_URL))
    if not primary:
        primary = _normalize_mirror(DEFAULT_SCIHUB_BASE_URL)

    mirrors = [primary]

    extra_raw = os.getenv("SCIHUB_BASE_URLS", "")
    for candidate in [item.strip() for item in extra_raw.split(",") if item.strip()]:
        normalized = _normalize_mirror(candidate)
        if normalized and normalized not in mirrors:
            mirrors.append(normalized)

    include_defaults = _parse_bool_env("SCIHUB_INCLUDE_DEFAULT_MIRRORS", False)
    if include_defaults:
        for candidate in SciHub().available_base_url_list:
            normalized = _normalize_mirror(candidate)
            if normalized and normalized not in mirrors:
                mirrors.append(normalized)

    return mirrors


def _is_cloudflare_challenge(response):
    text = response.text[:20000] if response.text else ""
    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if response.status_code in {403, 429, 503} and (
        "Just a moment..." in text
        or "cf-browser-verification" in text
        or "Attention Required!" in text
        or "challenge-platform" in text
    ):
        return True
    return False


def _normalize_pdf_candidate(candidate, page_url):
    if not candidate:
        return ""
    src = candidate.strip()
    if src.startswith("//"):
        src = f"https:{src}"
    elif src.startswith("/"):
        src = urljoin(page_url, src)
    elif src.startswith("./") or src.startswith("../"):
        src = urljoin(page_url, src)

    if src.startswith("http://") or src.startswith("https://"):
        return src
    return ""


def _extract_doi_from_url(value):
    parsed = urlparse(value or "")
    if not parsed.path:
        return ""

    path = unquote(parsed.path).strip("/")
    if path.lower().startswith("pdf/"):
        path = path[4:]
    if path.lower().endswith(".pdf"):
        path = path[:-4]

    # Common DOI pattern with numeric prefix.
    match = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", path)
    if match:
        return match.group(1)

    # If path itself looks like DOI after stripping.
    if path.startswith("10.") and "/" in path:
        return path
    return ""


def _extract_pdf_url_from_html(html, page_url):
    soup = BeautifulSoup(html or "", "html.parser")
    candidates = []

    tag_attr_pairs = [
        ("iframe", "src"),
        ("embed", "src"),
        ("object", "data"),
        ("meta", "content"),
        ("a", "href"),
    ]

    for tag, attr in tag_attr_pairs:
        for element in soup.find_all(tag):
            if tag == "meta" and element.get("name", "").lower() != "citation_pdf_url":
                continue
            value = element.get(attr)
            if value:
                candidates.append(value)

    # Fallback regex for direct PDF links in inline scripts/content.
    for match in re.findall(r"https?://[^\\\"'\\s<>]+\\.pdf(?:\\?[^\\\"'\\s<>]*)?", html or "", re.IGNORECASE):
        candidates.append(match)

    for candidate in candidates:
        normalized = _normalize_pdf_candidate(candidate, page_url)
        if normalized:
            return normalized

    return ""


def _is_probably_pdf_response(response):
    content_type = (response.headers.get("content-type") or "").lower()
    if "application/pdf" in content_type:
        return True
    if response.status_code >= 400:
        return False

    try:
        first_chunk = next(response.iter_content(chunk_size=16), b"")
    except Exception:
        return False
    return first_chunk.startswith(b"%PDF")


def _validate_pdf_candidate(session, pdf_url, timeout):
    try:
        response = _safe_request(session, "get", pdf_url, timeout=timeout, stream=True)
    except requests.exceptions.RequestException as exc:
        return "", f"candidate_request_error:{type(exc).__name__}"

    try:
        if _is_cloudflare_challenge(response):
            return "", "candidate_cloudflare_challenge"
        if _is_probably_pdf_response(response):
            return pdf_url, "ok"
        return "", f"candidate_not_pdf_status_{response.status_code}"
    finally:
        response.close()


def _download_candidate_to_file(session, pdf_url, output_path, timeout):
    response = _safe_request(session, "get", pdf_url, timeout=timeout, stream=True)
    try:
        if _is_cloudflare_challenge(response):
            return False, "cloudflare_challenge"
        if response.status_code >= 400:
            return False, f"http_{response.status_code}"

        max_bytes = _get_max_pdf_bytes()
        try:
            declared = int(response.headers.get("content-length", "") or 0)
        except ValueError:
            declared = 0
        if declared > max_bytes:
            return False, "too_large"

        parent = os.path.dirname(output_path)
        temp_path = os.path.join(parent, f".{os.getpid()}.{secrets.token_hex(8)}.scihub.part")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(temp_path, flags, 0o600)
        try:
            first_chunk = b""
            written = 0
            with os.fdopen(fd, "wb") as handle:
                for chunk in response.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    if not first_chunk:
                        first_chunk = chunk
                        if not first_chunk.startswith(b"%PDF"):
                            return False, "not_pdf_content"
                    written += len(chunk)
                    if written > max_bytes:
                        return False, "too_large"
                    handle.write(chunk)

            if not first_chunk:
                return False, "empty_response"
            if os.path.islink(output_path) or os.path.lexists(output_path):
                return False, "output_path_exists"
            os.replace(temp_path, output_path)
            temp_path = None
            return True, "ok"
        finally:
            if temp_path is not None:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
    finally:
        response.close()


def _try_identifier_with_mirror(session, mirror_host, identifier, timeout):
    mirror_host = _normalize_mirror(mirror_host)
    if not mirror_host or not _is_public_http_url(f"https://{mirror_host}/"):
        return "", "mirror_not_public"

    endpoints = [
        ("get", f"https://{mirror_host}/{identifier}", None),
        ("post", f"https://{mirror_host}/", {"request": identifier}),
    ]

    last_reason = "no_response"
    for method, url, payload in endpoints:
        try:
            if method == "get":
                response = _safe_request(session, "get", url, timeout=timeout)
            else:
                response = _safe_request(session, "post", url, data=payload, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            last_reason = f"request_error:{type(exc).__name__}"
            continue

        if _is_cloudflare_challenge(response):
            last_reason = "cloudflare_challenge"
            continue

        content_type = (response.headers.get("content-type") or "").lower()
        if "application/pdf" in content_type:
            validated_url, reason = _validate_pdf_candidate(session, response.url, timeout)
            if validated_url:
                return validated_url, "ok"
            last_reason = reason
            continue

        pdf_url = _extract_pdf_url_from_html(response.text, response.url)
        if pdf_url:
            validated_url, reason = _validate_pdf_candidate(session, pdf_url, timeout)
            if validated_url:
                return validated_url, "ok"
            last_reason = reason
            continue

        last_reason = f"no_pdf_marker_status_{response.status_code}"

    return "", last_reason


def _resolve_pdf_url(identifier):
    mirrors = _get_configured_mirrors()
    timeout = _get_timeout()
    session = _build_session()
    errors = []

    for mirror in mirrors:
        pdf_url, reason = _try_identifier_with_mirror(session, mirror, identifier, timeout)
        if pdf_url:
            return pdf_url, mirror, errors
        errors.append(f"{mirror}:{reason}")

    return "", "", errors


def _crossref_title(item):
    titles = item.get("title")
    return titles[0] if titles else ""


def _crossref_year(item):
    for field in ("published-print", "published-online", "issued"):
        date_parts = item.get(field, {}).get("date-parts", [])
        if date_parts and date_parts[0]:
            return str(date_parts[0][0])
    return ""


def _crossref_authors(item):
    authors = []
    for author in item.get("author", []):
        given = (author.get("given") or "").strip()
        family = (author.get("family") or "").strip()
        full = " ".join(part for part in [given, family] if part).strip()
        if full:
            authors.append(full)
    return ", ".join(authors)


def _get_crossref_metadata(doi):
    try:
        response = requests.get(
            f"https://api.crossref.org/works/{quote(doi, safe='')}",
            timeout=15,
            headers={"User-Agent": os.getenv("SCIHUB_USER_AGENT", DEFAULT_USER_AGENT)},
        )
        if response.status_code != 200:
            return {}

        payload = response.json().get("message", {})
        return {
            "title": _crossref_title(payload),
            "author": _crossref_authors(payload),
            "year": _crossref_year(payload),
        }
    except Exception as exc:
        LOGGER.debug("CrossRef metadata lookup failed for DOI %s: %s", doi, exc)
        return {}


def create_scihub_instance():
    """Create a SciHub instance with configured mirrors."""
    sh = SciHub()
    sh.timeout = int(max(_get_timeout(), 1))
    sh.available_base_url_list = _get_configured_mirrors()
    sh.current_base_url_index = 0
    return sh


def search_paper_by_doi(doi):
    """Search Sci-Hub by DOI and return PDF URL + metadata if found."""
    pdf_url, mirror, errors = _resolve_pdf_url(doi)
    if not pdf_url:
        error_msg = "; ".join(errors[:8]) if errors else "no_mirror_response"
        return {
            "doi": doi,
            "status": "not_found",
            "error": (
                "Failed to resolve PDF URL from configured mirrors. "
                f"Details: {error_msg}. "
                "If mirrors return Cloudflare challenge pages, set SCIHUB_PROXY or SCIHUB_COOKIE."
            ),
        }

    metadata = _get_crossref_metadata(doi)
    return {
        "doi": doi,
        "pdf_url": pdf_url,
        "status": "success",
        "mirror": mirror,
        "title": metadata.get("title", ""),
        "author": metadata.get("author", ""),
        "year": metadata.get("year", ""),
    }


def search_paper_by_title(title):
    """Search by title via CrossRef DOI lookup then Sci-Hub DOI resolution."""
    try:
        response = requests.get(
            "https://api.crossref.org/works",
            params={"query.title": title, "rows": 1},
            timeout=15,
            headers={"User-Agent": os.getenv("SCIHUB_USER_AGENT", DEFAULT_USER_AGENT)},
        )
        if response.status_code == 200:
            data = response.json()
            items = data.get("message", {}).get("items", [])
            if items:
                doi = items[0].get("DOI")
                if doi:
                    return search_paper_by_doi(doi)
    except Exception as exc:
        LOGGER.debug("CrossRef title lookup failed for %r: %s", title, exc)

    return {
        "title": title,
        "status": "not_found",
    }


def search_papers_by_keyword(keyword, num_results=10):
    """Search keyword via CrossRef and resolve each DOI through Sci-Hub."""
    papers = []
    try:
        num_results = max(1, min(int(num_results), MAX_NUM_RESULTS))
        fetch_rows = min(max(num_results * 4, 20), 100)
        response = requests.get(
            "https://api.crossref.org/works",
            params={"query": keyword, "rows": fetch_rows},
            timeout=20,
            headers={"User-Agent": os.getenv("SCIHUB_USER_AGENT", DEFAULT_USER_AGENT)},
        )
        if response.status_code == 200:
            data = response.json()
            for item in data.get("message", {}).get("items", []):
                doi = item.get("DOI")
                if not doi:
                    continue
                base = {
                    "doi": doi,
                    "title": _crossref_title(item),
                    "author": _crossref_authors(item),
                    "year": _crossref_year(item),
                    "status": "metadata_only",
                }

                resolved = search_paper_by_doi(doi)
                if resolved.get("status") == "success":
                    base.update(
                        {
                            "status": "success",
                            "pdf_url": resolved.get("pdf_url", ""),
                            "mirror": resolved.get("mirror", ""),
                        }
                    )
                else:
                    if resolved.get("error"):
                        base["error"] = resolved["error"]

                papers.append(base)
                if len(papers) >= num_results:
                    break
    except Exception as exc:
        LOGGER.debug("Keyword search failed for %r: %s", keyword, exc)

    return papers


def _with_fragment_stripped(url):
    return [url, url.split("#", 1)[0]]


def download_paper(pdf_url, output_path):
    """Download PDF from resolved Sci-Hub PDF URL."""
    session = _build_session()
    timeout = _get_timeout()
    resolved_output_path = _prepare_output_path(output_path, pdf_url)
    candidates = []

    if pdf_url:
        candidates.extend(_with_fragment_stripped(pdf_url))

    doi = _extract_doi_from_url(pdf_url)
    if doi:
        refreshed = search_paper_by_doi(doi)
        refreshed_url = refreshed.get("pdf_url", "")
        if refreshed_url:
            candidates.extend(_with_fragment_stripped(refreshed_url))

    # If a non-PDF Sci-Hub page URL is provided, resolve from identifier/path.
    parsed = urlparse(pdf_url or "")
    if parsed.netloc and "sci-hub" in parsed.netloc.lower() and ".pdf" not in parsed.path.lower():
        identifier = parsed.path.strip("/")
        if identifier:
            resolved, _mirror, _errors = _resolve_pdf_url(unquote(identifier))
            if resolved:
                candidates.extend(_with_fragment_stripped(resolved))

    # Deduplicate while preserving order.
    deduped_candidates = list(dict.fromkeys(c for c in ((cand or "").strip() for cand in candidates) if c))

    errors = []
    try:
        for candidate in deduped_candidates:
            try:
                ok, reason = _download_candidate_to_file(session, candidate, resolved_output_path, timeout)
                if ok:
                    return {"success": True, "path": resolved_output_path, "source_url": candidate}
                errors.append(f"{candidate}:{reason}")
            except Exception as exc:
                errors.append(f"{candidate}:{type(exc).__name__}")
    except Exception as exc:
        errors.append(f"global:{type(exc).__name__}:{exc}")

    # Last-resort path: return a rich error with diagnosis.
    reason = "; ".join(errors[:6]) if errors else "no_candidate_urls"
    return {
        "success": False,
        "path": resolved_output_path,
        "error": (
            "Unable to download PDF from available URLs. "
            f"Details: {reason}. "
            "If host access is restricted in your runtime, download the returned pdf_url from a machine that can reach it."
        ),
    }
