#!/usr/bin/env python3
"""Safely acquire one patent PDF from a user-supplied direct URL.

This tool deliberately does not discover download links, bypass access controls,
or claim that the acquired file is a complete/identity-verified patent document.
Run prior_art_evidence_check.py after visual and section review.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


STATUS = "ARTIFACT_ACQUIRED_NOT_FULLTEXT_VERIFIED"
BENCHMARK_PROXY_NETWORKS = (ipaddress.ip_network("198.18.0.0/15"),)
SUSPICIOUS_HTML = (
    b"<!doctype html",
    b"<html",
    b"captcha",
    b"sign in",
    b"login",
    b"access denied",
    b"robot check",
)


class FetchError(RuntimeError):
    pass


def _host_allowed(host: str, allowed_hosts: set[str]) -> bool:
    host = host.lower().rstrip(".")
    return host in allowed_hosts


def _resolve_public(
    host: str,
    *,
    allow_private: bool,
    allow_benchmark_proxy: bool,
) -> None:
    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        }
    except OSError as exc:
        raise FetchError(f"cannot resolve host {host!r}: {exc}") from exc
    if not addresses:
        raise FetchError(f"host {host!r} resolved to no address")
    if allow_private:
        return
    for value in addresses:
        address = ipaddress.ip_address(value)
        if allow_benchmark_proxy and any(
            address in network for network in BENCHMARK_PROXY_NETWORKS
        ):
            continue
        if not address.is_global:
            raise FetchError(
                f"refusing non-public destination {host!r} -> {address}; "
                "use --allow-benchmark-proxy only for an RFC 2544 DNS proxy, "
                "or --allow-private-host only for a controlled local test"
            )


def validate_url(
    url: str,
    *,
    allow_http: bool,
    allow_private: bool,
    allow_benchmark_proxy: bool,
    allowed_hosts: set[str],
) -> None:
    parsed = urlparse(url)
    permitted_schemes = {"https"} | ({"http"} if allow_http else set())
    if parsed.scheme.lower() not in permitted_schemes:
        raise FetchError("only HTTPS URLs are allowed (HTTP requires --allow-http)")
    if parsed.username or parsed.password:
        raise FetchError("credentials embedded in URLs are not allowed")
    if not parsed.hostname:
        raise FetchError("URL has no hostname")
    host = parsed.hostname.lower().rstrip(".")
    if not _host_allowed(host, allowed_hosts):
        raise FetchError(
            f"redirect host {host!r} is outside the allowed set; "
            "add an explicit --allow-redirect-host if it is expected"
        )
    _resolve_public(
        host,
        allow_private=allow_private,
        allow_benchmark_proxy=allow_benchmark_proxy,
    )


class CheckedRedirectHandler(HTTPRedirectHandler):
    def __init__(
        self,
        *,
        allow_http: bool,
        allow_private: bool,
        allow_benchmark_proxy: bool,
        allowed_hosts: set[str],
    ) -> None:
        super().__init__()
        self.allow_http = allow_http
        self.allow_private = allow_private
        self.allow_benchmark_proxy = allow_benchmark_proxy
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        destination = urljoin(req.full_url, newurl)
        validate_url(
            destination,
            allow_http=self.allow_http,
            allow_private=self.allow_private,
            allow_benchmark_proxy=self.allow_benchmark_proxy,
            allowed_hosts=self.allowed_hosts,
        )
        return super().redirect_request(req, fp, code, msg, headers, destination)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inspect_pdf(path: Path) -> int:
    with path.open("rb") as handle:
        head = handle.read(8192).lower()
    if not head.startswith(b"%pdf-"):
        if any(marker in head for marker in SUSPICIOUS_HTML):
            raise FetchError("response looks like an HTML/login/CAPTCHA/error page")
        raise FetchError("response does not have a PDF file signature")
    try:
        import fitz  # type: ignore
    except ImportError as exc:
        raise FetchError(
            "PyMuPDF is required to verify that the downloaded PDF opens; "
            "install tools/requirements.txt"
        ) from exc
    try:
        with fitz.open(path) as document:
            if document.needs_pass:
                raise FetchError("downloaded PDF is password-protected")
            if document.page_count < 1:
                raise FetchError("downloaded PDF has no pages")
            for index in range(document.page_count):
                document.load_page(index)
            return document.page_count
    except FetchError:
        raise
    except Exception as exc:  # PyMuPDF exposes several parser exception types.
        raise FetchError(f"downloaded PDF cannot be parsed page by page: {exc}") from exc


def fetch_pdf(
    url: str,
    output: Path,
    *,
    timeout: float,
    max_bytes: int,
    allow_http: bool,
    allow_private: bool,
    allow_benchmark_proxy: bool,
    redirect_hosts: Iterable[str],
    overwrite: bool,
) -> dict[str, object]:
    original = urlparse(url)
    if not original.hostname:
        raise FetchError("URL has no hostname")
    allowed_hosts = {original.hostname.lower().rstrip(".")}
    for host in redirect_hosts:
        host = host.strip().lower().rstrip(".")
        if not host or "://" in host or "/" in host:
            raise FetchError(f"invalid --allow-redirect-host value: {host!r}")
        allowed_hosts.add(host)
    validate_url(
        url,
        allow_http=allow_http,
        allow_private=allow_private,
        allow_benchmark_proxy=allow_benchmark_proxy,
        allowed_hosts=allowed_hosts,
    )

    output = output.resolve()
    if output.suffix.lower() != ".pdf":
        raise FetchError("output path must end in .pdf")
    if output.exists() and not overwrite:
        raise FetchError(f"output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".part")
    if temporary.exists():
        raise FetchError(f"temporary path already exists: {temporary}")

    redirect_handler = CheckedRedirectHandler(
        allow_http=allow_http,
        allow_private=allow_private,
        allow_benchmark_proxy=allow_benchmark_proxy,
        allowed_hosts=allowed_hosts,
    )
    opener = build_opener(redirect_handler)
    request = Request(
        url,
        headers={
            "User-Agent": "patent-drafting-fulltext-fetch/1.0",
            "Accept": "application/pdf,application/octet-stream;q=0.9",
        },
        method="GET",
    )
    total = 0
    final_url = url
    content_type = ""
    try:
        with opener.open(request, timeout=timeout) as response:
            final_url = response.geturl()
            validate_url(
                final_url,
                allow_http=allow_http,
                allow_private=allow_private,
                allow_benchmark_proxy=allow_benchmark_proxy,
                allowed_hosts=allowed_hosts,
            )
            content_type = response.headers.get_content_type().lower()
            declared = response.headers.get("Content-Length")
            if declared:
                try:
                    if int(declared) > max_bytes:
                        raise FetchError(
                            f"declared response size {declared} exceeds limit {max_bytes}"
                        )
                except ValueError:
                    pass
            with temporary.open("xb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise FetchError(f"response exceeds limit {max_bytes} bytes")
                    handle.write(chunk)
        if content_type in {"text/html", "application/xhtml+xml"}:
            raise FetchError(f"server returned {content_type}, not a PDF")
        page_count = _inspect_pdf(temporary)
        digest = _sha256(temporary)
        os.replace(temporary, output)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise FetchError(f"download failed: {exc}") from exc
    finally:
        if temporary.exists():
            temporary.unlink()

    return {
        "status": STATUS,
        "source_url": url,
        "final_url": final_url,
        "content_type": content_type,
        "local_path": str(output),
        "bytes": total,
        "sha256": digest,
        "page_count": page_count,
        "next_action": (
            "visually review every page, record identity/sections/citations, then run "
            "prior_art_evidence_check.py"
        ),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Download one direct patent PDF safely. Success means only that a parseable "
            "PDF artifact was acquired, not that full text or identity was verified."
        )
    )
    parser.add_argument("url", help="direct PDF URL; HTTPS is required by default")
    parser.add_argument("output", type=Path, help="new local .pdf path")
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--max-mib", type=float, default=100.0)
    parser.add_argument(
        "--allow-redirect-host",
        action="append",
        default=[],
        help="explicit additional redirect host; may be repeated",
    )
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--allow-http",
        action="store_true",
        help="allow cleartext HTTP; intended only for controlled local tests",
    )
    parser.add_argument(
        "--allow-benchmark-proxy",
        action="store_true",
        help=(
            "allow only RFC 2544 benchmark-range DNS proxy addresses "
            "(198.18.0.0/15); loopback and RFC1918 remain blocked"
        ),
    )
    parser.add_argument(
        "--allow-private-host",
        action="store_true",
        help="allow loopback/private destinations; intended only for controlled local tests",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.timeout <= 0:
        print("FULLTEXT_FETCH: FAIL: --timeout must be positive", file=sys.stderr)
        return 2
    if args.max_mib <= 0:
        print("FULLTEXT_FETCH: FAIL: --max-mib must be positive", file=sys.stderr)
        return 2
    try:
        result = fetch_pdf(
            args.url,
            args.output,
            timeout=args.timeout,
            max_bytes=max(1, int(args.max_mib * 1024 * 1024)),
            allow_http=args.allow_http,
            allow_private=args.allow_private_host,
            allow_benchmark_proxy=args.allow_benchmark_proxy,
            redirect_hosts=args.allow_redirect_host,
            overwrite=args.overwrite,
        )
    except FetchError as exc:
        print(f"FULLTEXT_FETCH: FAIL: {exc}", file=sys.stderr)
        return 1
    print("FULLTEXT_FETCH_JSON:" + json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
