"""Faz 23 Salt-Okunur Akademik Egress Güvenlik Katmanı.

Güvenlik sınırları (fail-closed):
- Yalnızca sabit 4 akademik domain allowlist'i:
  `api.semanticscholar.org`, `export.arxiv.org`, `api.openalex.org`, `api.crossref.org`.
- Subdomain spoofing, wildcard eşleştirme, homoglyph/non-ASCII host, IP literali,
  userinfo (`user:pass@`), HTTP şeması, 443 dışı port, path traversal ve redirect reddedilir.
- Yalnızca HTTPS GET desteklenir (POST/PUT/DELETE/PATCH/HEAD/OPTIONS reddedilir).
- Proxy ortam değişkenleri (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`) yoksayılır.
- DNS çözümlemesinde tek bir özel/yerel/link-local/metadata/CGNAT/loopback/IPv4-mapped IPv6
  adresi bile varsa istek fail-closed reddedilir; bağlantı doğrudan doğrulanmış IP'ye pinlenir
  ve TLS SNI + sertifika doğrulaması orijinal hostname üzerinden yapılır.
- İstek başına 512 KB (hem wire hem açılmış/decompressed), oturum başına 5 MB ve 25 istek,
  connect 5s / read 10s / total 15s zaman aşımı ve Content-Type allowlist'i uygulanır.
- Giden URL/query/header'larda sır ve yerel dosya yolu sızıntısı engellenir.
- Gelen yanıtlar daima `UntrustedContent(DATA_ONLY_NEVER_EXECUTE)` zarfına alınır.
- Varsayılan `live_network_allowed=False` (Aşama B'de canlı soket açılmaz).
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import uuid
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence
from urllib.parse import unquote, urlsplit

from data_governance import (
    SensitivityLevel,
    TrustLevel,
    UntrustedContent,
    assert_no_forbidden_secrets,
    utc_now_iso,
    wrap_untrusted_content,
)
from emergency_stop import EmergencyStopController
from research_models import EgressDeniedError, EgressPolicy, NetworkToolPolicyGate

ACADEMIC_ALLOWED_DOMAINS: frozenset[str] = frozenset(
    {
        "api.semanticscholar.org",
        "export.arxiv.org",
        "api.openalex.org",
        "api.crossref.org",
    }
)

ACADEMIC_ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/json",
        "application/atom+xml",
        "application/xml",
        "text/xml",
    }
)

MAX_RESPONSE_BYTES_PER_REQUEST: int = 524_288
MAX_DECOMPRESSED_BYTES_PER_REQUEST: int = 524_288
MAX_SESSION_BYTES: int = 5_242_880
MAX_SESSION_REQUESTS: int = 25
CONNECT_TIMEOUT_SECONDS: float = 5.0
READ_TIMEOUT_SECONDS: float = 10.0
TOTAL_REQUEST_TIMEOUT_SECONDS: float = 15.0
DEFAULT_SESSION_TTL_SECONDS: float = 900.0

_FORBIDDEN_OUTBOUND_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
    }
)

_WINDOWS_PATH_RE = re.compile(r"(?i)(?:[a-z]:[\\/]|\\\\\\\\|//[^/]+/)")
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("100.100.100.200"),
        ipaddress.ip_address("fd00:ec2::254"),
    }
)

DnsResolverFn = Callable[[str, int], list[Any]]
MockTransportFn = Callable[
    [str, str, str, dict[str, str], float],
    tuple[int, dict[str, str], bytes],
]


@dataclass(frozen=True)
class AcademicEgressConfig:
    """Akademik metadata erişimi için değişmez (immutable) güvenlik yapılandırması."""

    allowed_domains: frozenset[str] = ACADEMIC_ALLOWED_DOMAINS
    max_requests: int = MAX_SESSION_REQUESTS
    max_bytes_per_request: int = MAX_RESPONSE_BYTES_PER_REQUEST
    max_decompressed_bytes_per_request: int = MAX_DECOMPRESSED_BYTES_PER_REQUEST
    max_session_bytes: int = MAX_SESSION_BYTES
    connect_timeout_sec: float = CONNECT_TIMEOUT_SECONDS
    read_timeout_sec: float = READ_TIMEOUT_SECONDS
    total_timeout_sec: float = TOTAL_REQUEST_TIMEOUT_SECONDS
    session_ttl_sec: float = DEFAULT_SESSION_TTL_SECONDS
    allow_redirects: bool = False
    ignore_env_proxies: bool = True
    live_network_allowed: bool = False
    workspace_markers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.allow_redirects:
            raise ValueError("Akademik egress kuralı: Redirect takibi daima kapalı olmalıdır.")
        if not self.ignore_env_proxies:
            raise ValueError("Akademik egress kuralı: Ortam proxy ayarları daima yoksayılmalıdır.")
        if not self.allowed_domains or not set(self.allowed_domains).issubset(ACADEMIC_ALLOWED_DOMAINS):
            raise ValueError(
                "Akademik egress kuralı: allowed_domains yalnızca sabit 4 akademik domain alt kümesi olabilir."
            )
        if not (1 <= int(self.max_requests) <= MAX_SESSION_REQUESTS):
            raise ValueError(f"max_requests 1..{MAX_SESSION_REQUESTS} aralığında olmalıdır.")
        if not (1 <= int(self.max_bytes_per_request) <= MAX_RESPONSE_BYTES_PER_REQUEST):
            raise ValueError(
                f"max_bytes_per_request 1..{MAX_RESPONSE_BYTES_PER_REQUEST} aralığında olmalıdır."
            )
        if not (1 <= int(self.max_decompressed_bytes_per_request) <= MAX_DECOMPRESSED_BYTES_PER_REQUEST):
            raise ValueError(
                f"max_decompressed_bytes_per_request 1..{MAX_DECOMPRESSED_BYTES_PER_REQUEST} aralığında olmalıdır."
            )
        if not (1 <= int(self.max_session_bytes) <= MAX_SESSION_BYTES):
            raise ValueError(f"max_session_bytes 1..{MAX_SESSION_BYTES} aralığında olmalıdır.")
        if (
            self.connect_timeout_sec <= 0
            or self.read_timeout_sec <= 0
            or self.total_timeout_sec <= 0
            or self.session_ttl_sec <= 0
        ):
            raise ValueError("Zaman aşımı ve oturum TTL değerleri pozitif olmalıdır.")


@dataclass(frozen=True)
class AcademicHttpResponse:
    """Doğrulanmış salt-okunur akademik yanıt (gövde daima DATA_ONLY zarfındadır)."""

    url: str
    host: str
    pinned_ip: str
    status_code: int
    content_type: str
    raw_byte_count: int
    decoded_byte_count: int
    untrusted_body: UntrustedContent
    sha256: str
    elapsed_sec: float
    session_id: str
    is_mock: bool = False


def validate_academic_url(
    url: str,
    *,
    allowed_domains: frozenset[str] = ACADEMIC_ALLOWED_DOMAINS,
) -> tuple[str, str, str]:
    """URL'yi HTTPS, tam domain allowlist'i, ASCII/homoglyph, port, userinfo ve traversal için doğrular."""
    if not isinstance(url, str) or not url.strip():
        raise EgressDeniedError("Akademik egress reddi: URL boş olamaz.")
    if any(ord(ch) < 32 or ch.isspace() for ch in url) or "\x00" in url:
        raise EgressDeniedError("Akademik egress reddi: URL içinde kontrol veya boşluk karakteri yasaktır.")

    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise EgressDeniedError(
            f"Akademik egress reddi: Yalnızca HTTPS desteklenir ({parsed.scheme or 'yok'})."
        )
    if not parsed.netloc or parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise EgressDeniedError("Akademik egress reddi: URL içinde kimlik bilgisi (userinfo) yasaktır.")
    if parsed.fragment:
        raise EgressDeniedError("Akademik egress reddi: URL fragment (#) desteklenmez.")

    host_raw = parsed.hostname or ""
    try:
        host_raw.encode("ascii")
    except UnicodeEncodeError as exc:
        raise EgressDeniedError("Akademik egress reddi: Non-ASCII / homoglyph hostname reddedildi.") from exc

    host = host_raw.lower().rstrip(".")
    if not host or host.startswith("xn--") or ".xn--" in host:
        raise EgressDeniedError("Akademik egress reddi: Punycode/IDN hostname reddedildi.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise EgressDeniedError(f"Akademik egress reddi: Doğrudan IP literali yasaktır ({host}).")

    try:
        port = parsed.port
    except ValueError as exc:
        raise EgressDeniedError("Akademik egress reddi: Geçersiz port.") from exc
    if port is not None and port != 443:
        raise EgressDeniedError(f"Akademik egress reddi: Yalnızca 443 portu izinli ({port}).")

    if host not in allowed_domains:
        raise EgressDeniedError(
            f"Akademik egress reddi: '{host}' izinli akademik domain allowlist'inde değil."
        )

    raw_path = parsed.path or "/"
    decoded_path = unquote(raw_path).lower()
    if "\\" in raw_path or "\\" in decoded_path or ".." in decoded_path or "%00" in raw_path.lower():
        raise EgressDeniedError("Akademik egress reddi: URL yolunda traversal/kaçış karakteri reddedildi.")

    path_with_query = raw_path if not parsed.query else f"{raw_path}?{parsed.query}"
    normalized_url = f"https://{host}{path_with_query}"
    return normalized_url, host, path_with_query


def assert_outbound_request_safe(
    url: str,
    headers: dict[str, str] | None = None,
    *,
    workspace_markers: Sequence[str] = (),
) -> dict[str, str]:
    """Giden URL ve header'larda sır, token, kimlik bilgisi ve yerel dosya yolu sızıntısını engeller."""
    assert_no_forbidden_secrets(url, field_name="academic_egress.url")
    decoded_url = unquote(url)
    assert_no_forbidden_secrets(decoded_url, field_name="academic_egress.decoded_url")

    parsed = urlsplit(url)
    path_and_query = parsed.path or ""
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"
    decoded_pq = unquote(path_and_query)
    markers = tuple(m for m in ("localai", "agent_system", "c:\\users\\", "/users/", *workspace_markers) if m)
    low_decoded = decoded_pq.lower()
    if _WINDOWS_PATH_RE.search(decoded_pq):
        raise EgressDeniedError("Akademik egress reddi: Giden istekte yerel dosya yolu sızıntısı tespit edildi.")
    for marker in markers:
        if marker.lower() in low_decoded:
            raise EgressDeniedError(
                "Akademik egress reddi: Giden URL içinde çalışma alanı/yerel yol işareti tespit edildi."
            )

    clean_headers: dict[str, str] = {}
    for k, v in (headers or {}).items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise EgressDeniedError("Akademik egress reddi: Header anahtar ve değerleri metin olmalıdır.")
        if "\r" in k or "\n" in k or "\r" in v or "\n" in v:
            raise EgressDeniedError("Akademik egress reddi: CRLF header enjeksiyonu reddedildi.")
        low_k = k.strip().lower()
        if low_k in _FORBIDDEN_OUTBOUND_HEADERS:
            raise EgressDeniedError(f"Akademik egress reddi: Yasaklı giden header ({low_k}).")
        assert_no_forbidden_secrets(v, field_name=f"academic_egress.header.{low_k}")
        if _WINDOWS_PATH_RE.search(v):
            raise EgressDeniedError(
                f"Akademik egress reddi: Header içinde yerel dosya yolu sızıntısı ({low_k})."
            )
        clean_headers[k.strip()] = v.strip()
    return clean_headers


def _is_public_routable_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """IP adresinin kesinlikle genel (public) ve yönlendirilebilir olduğunu doğrular (SSRF koruması)."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_routable_ip(ip_obj.ipv4_mapped)
    if ip_obj in _METADATA_IPS:
        return False
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    ):
        return False
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return False
    return True


def resolve_and_validate_public_ips(
    host: str,
    *,
    dns_resolver: DnsResolverFn | None = None,
) -> tuple[str, ...]:
    """Host adını çözer ve dönen TÜM IP adreslerinin genel (public) olduğunu doğrular."""
    resolver = dns_resolver or (lambda h, port: socket.getaddrinfo(h, port, type=socket.SOCK_STREAM))
    try:
        records = resolver(host, 443)
    except OSError as exc:
        raise EgressDeniedError(f"Akademik egress reddi: DNS çözümleme hatası ({host}): {exc}") from exc

    if not records:
        raise EgressDeniedError(f"Akademik egress reddi: DNS boş yanıt döndürdü ({host}).")

    validated_ips: list[str] = []
    for rec in records:
        if isinstance(rec, str):
            ip_str = rec
        elif isinstance(rec, (tuple, list)) and len(rec) >= 5 and isinstance(rec[4], (tuple, list)):
            ip_str = str(rec[4][0])
        else:
            raise EgressDeniedError("Akademik egress reddi: Geçersiz DNS kayıt biçimi.")
        ip_clean = ip_str.split("%", 1)[0].strip()
        try:
            ip_obj = ipaddress.ip_address(ip_clean)
        except ValueError as exc:
            raise EgressDeniedError(f"Akademik egress reddi: Geçersiz IP adresi ({ip_clean}).") from exc
        if not _is_public_routable_ip(ip_obj):
            raise EgressDeniedError(
                f"Akademik egress reddi (SSRF koruması): Özel/yerel/metadata IP engellendi ({ip_clean})."
            )
        norm_ip = str(ip_obj)
        if norm_ip not in validated_ips:
            validated_ips.append(norm_ip)

    if not validated_ips:
        raise EgressDeniedError(f"Akademik egress reddi: Geçerli public IP bulunamadı ({host}).")
    return tuple(validated_ips)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Doğrulanmış pinned IP'ye bağlanır; TLS SNI ve sertifika doğrulamasını orijinal host ile yapar."""

    def __init__(
        self,
        *,
        pinned_ip: str,
        sni_host: str,
        connect_timeout: float,
        read_timeout: float,
        ssl_context: ssl.SSLContext,
    ) -> None:
        super().__init__(
            host=sni_host,
            port=443,
            timeout=connect_timeout,
            context=ssl_context,
        )
        self._pinned_ip = pinned_ip
        self._sni_host = sni_host
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout

    def connect(self) -> None:
        raw_sock = socket.create_connection((self._pinned_ip, 443), timeout=self._connect_timeout)
        try:
            wrapped = self._context.wrap_socket(raw_sock, server_hostname=self._sni_host)
            wrapped.settimeout(self._read_timeout)
            self.sock = wrapped
        except Exception:
            raw_sock.close()
            raise


def _decode_bounded_body(
    raw_bytes: bytes,
    *,
    content_encoding: str,
    max_decompressed_bytes: int,
) -> bytes:
    enc = content_encoding.strip().lower()
    if not enc or enc == "identity":
        if len(raw_bytes) > max_decompressed_bytes:
            raise EgressDeniedError("Akademik egress reddi: Yanıt boyutu sınırı aşıldı.")
        return raw_bytes

    if enc == "gzip":
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif enc == "deflate":
        decompressor = zlib.decompressobj(zlib.MAX_WBITS)
    else:
        raise EgressDeniedError(f"Akademik egress reddi: Desteklenmeyen Content-Encoding ({enc}).")

    out = bytearray()
    chunk_size = 8192
    for idx in range(0, len(raw_bytes), chunk_size):
        piece = decompressor.decompress(raw_bytes[idx : idx + chunk_size], max_decompressed_bytes - len(out) + 1)
        out.extend(piece)
        if len(out) > max_decompressed_bytes or decompressor.unconsumed_tail:
            raise EgressDeniedError(
                f"Akademik egress reddi: Açılmış (decompressed) yanıt sınırı aşıldı (>{max_decompressed_bytes} bayt)."
            )
    tail = decompressor.flush()
    if len(out) + len(tail) > max_decompressed_bytes:
        raise EgressDeniedError(
            f"Akademik egress reddi: Açılmış (decompressed) yanıt sınırı aşıldı (>{max_decompressed_bytes} bayt)."
        )
    out.extend(tail)
    return bytes(out)


class AcademicEgressSession:
    """Oturum kapsamlı, kullanıcı onaylı, salt-okunur akademik metadata oturumu."""

    def __init__(
        self,
        *,
        user_approved: bool,
        emergency_stop: EmergencyStopController,
        config: AcademicEgressConfig | None = None,
        dns_resolver: DnsResolverFn | None = None,
        mock_transport: MockTransportFn | None = None,
        clock_fn: Callable[[], float] | None = None,
    ) -> None:
        if not isinstance(emergency_stop, EmergencyStopController):
            raise TypeError("Geçerli EmergencyStopController zorunludur.")
        self.config = config or AcademicEgressConfig()
        self.emergency_stop = emergency_stop
        self._user_approved = bool(user_approved)
        self._dns_resolver = dns_resolver
        self._mock_transport = mock_transport
        self._clock_fn = clock_fn or time.monotonic
        self.session_id = f"egress-{uuid.uuid4().hex[:12]}"
        self._created_monotonic = float(self._clock_fn())
        self._expires_monotonic = self._created_monotonic + float(self.config.session_ttl_sec)
        self._revoked = False
        self._lock = threading.Lock()
        self._requests_used = 0
        self._bytes_used = 0
        self._audit_log: list[dict[str, Any]] = []

        policy = EgressPolicy(
            network_enabled=True,
            allowed_domains=tuple(sorted(self.config.allowed_domains)),
            purpose="Phase 23 read-only academic metadata retrieval",
            max_requests=self.config.max_requests,
            max_bytes=self.config.max_session_bytes,
            timeout_seconds=self.config.total_timeout_sec,
            allow_downloads=False,
        )
        self._policy_gate = NetworkToolPolicyGate(policy, emergency_stop=self.emergency_stop)

    @property
    def requests_used(self) -> int:
        with self._lock:
            return self._requests_used

    @property
    def bytes_used(self) -> int:
        with self._lock:
            return self._bytes_used

    @property
    def audit_log(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._audit_log)

    def revoke(self) -> None:
        with self._lock:
            self._revoked = True

    def _assert_session_active(self) -> None:
        self.emergency_stop.assert_tool_allowed("academic_egress.get", is_mutating=False)
        if not self._user_approved:
            raise EgressDeniedError(
                "Akademik egress reddi: Kullanıcı onayı olmadan dış ağ isteği yapılamaz."
            )
        with self._lock:
            if self._revoked:
                raise EgressDeniedError("Akademik egress reddi: Oturum iptal edildi.")
            now = float(self._clock_fn())
            if now > self._expires_monotonic:
                raise EgressDeniedError("Akademik egress reddi: Oturum süresi doldu (TTL).")

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        method: str = "GET",
    ) -> AcademicHttpResponse:
        """Salt-okunur HTTPS GET isteği yürütür; her katmanda fail-closed doğrular."""
        if str(method).upper() != "GET":
            raise EgressDeniedError(
                f"Akademik egress reddi: Yalnızca GET desteklenir ({method} yasak)."
            )

        self._assert_session_active()
        normalized_url, host, path_with_query = validate_academic_url(
            url, allowed_domains=self.config.allowed_domains
        )
        clean_headers = assert_outbound_request_safe(
            normalized_url,
            headers,
            workspace_markers=self.config.workspace_markers,
        )
        public_ips = resolve_and_validate_public_ips(host, dns_resolver=self._dns_resolver)
        pinned_ip = public_ips[0]

        # NetworkToolPolicyGate bütçe ve domain ön kontrolü
        self._policy_gate.assert_request_allowed(
            domain=host,
            estimated_bytes=0,
            is_download=False,
        )

        if self._mock_transport is None and not self.config.live_network_allowed:
            raise EgressDeniedError(
                "Akademik egress reddi (Stage B fail-closed): Canlı ağ erişimi açıkça yetkilendirilmeden kapalıdır."
            )

        req_headers = {
            "Host": host,
            "Accept": "application/json, application/atom+xml, application/xml;q=0.9",
            "Accept-Encoding": "identity",
            "User-Agent": "LocalAI-AcademicResearch/1.0 (read-only)",
            **clean_headers,
        }

        start_t = float(self._clock_fn())
        if self._mock_transport is not None:
            status_code, resp_headers_raw, raw_body = self._mock_transport(
                normalized_url, host, pinned_ip, dict(req_headers), self.config.total_timeout_sec
            )
            elapsed = max(0.0, float(self._clock_fn()) - start_t)
            if elapsed > self.config.total_timeout_sec:
                raise EgressDeniedError("Akademik egress reddi: Toplam istek zaman aşımı aşıldı.")
            is_mock = True
        else:
            status_code, resp_headers_raw, raw_body, elapsed = self._execute_live_pinned_get(
                host=host,
                pinned_ip=pinned_ip,
                path_with_query=path_with_query,
                req_headers=req_headers,
                start_t=start_t,
            )
            is_mock = False

        if 300 <= status_code < 400:
            raise EgressDeniedError(
                f"Akademik egress reddi: HTTP yönlendirmesi (redirect {status_code}) yasaktır."
            )
        if status_code != 200:
            raise EgressDeniedError(
                f"Akademik egress reddi: Beklenmeyen HTTP durum kodu ({status_code})."
            )

        if len(raw_body) > self.config.max_bytes_per_request:
            raise EgressDeniedError(
                f"Akademik egress reddi: İstek yanıt boyutu sınırı aşıldı ({len(raw_body)} > {self.config.max_bytes_per_request})."
            )

        resp_headers = {str(k).lower(): str(v) for k, v in resp_headers_raw.items()}
        ct_raw = resp_headers.get("content-type", "")
        media_type = ct_raw.split(";", 1)[0].strip().lower()
        if media_type not in ACADEMIC_ALLOWED_CONTENT_TYPES:
            raise EgressDeniedError(
                f"Akademik egress reddi: İzin verilmeyen Content-Type reddedildi ({media_type or 'yok'})."
            )

        decoded_bytes = _decode_bounded_body(
            raw_body,
            content_encoding=resp_headers.get("content-encoding", ""),
            max_decompressed_bytes=self.config.max_decompressed_bytes_per_request,
        )
        try:
            decoded_text = decoded_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise EgressDeniedError("Akademik egress reddi: Yanıt geçerli UTF-8 değil.") from exc

        with self._lock:
            if self._requests_used + 1 > self.config.max_requests:
                raise EgressDeniedError("Akademik egress reddi: Oturum istek sayısı bütçesi aşıldı.")
            if self._bytes_used + len(raw_body) > self.config.max_session_bytes:
                raise EgressDeniedError("Akademik egress reddi: Oturum toplam veri bütçesi aşıldı.")
            self._requests_used += 1
            self._bytes_used += len(raw_body)
            self._audit_log.append(
                {
                    "session_id": self.session_id,
                    "host": host,
                    "pinned_ip": pinned_ip,
                    "status_code": status_code,
                    "raw_bytes": len(raw_body),
                    "decoded_bytes": len(decoded_bytes),
                    "is_mock": is_mock,
                    "timestamp": utc_now_iso(),
                }
            )

        untrusted = wrap_untrusted_content(
            content_kind="web",
            payload=decoded_text,
            source=f"academic_egress:{host}",
            trust_level=TrustLevel.UNTRUSTED_EXTERNAL,
            sensitivity=SensitivityLevel.PUBLIC,
        )
        return AcademicHttpResponse(
            url=normalized_url,
            host=host,
            pinned_ip=pinned_ip,
            status_code=status_code,
            content_type=media_type,
            raw_byte_count=len(raw_body),
            decoded_byte_count=len(decoded_bytes),
            untrusted_body=untrusted,
            sha256=hashlib.sha256(decoded_bytes).hexdigest(),
            elapsed_sec=elapsed,
            session_id=self.session_id,
            is_mock=is_mock,
        )

    def _execute_live_pinned_get(
        self,
        *,
        host: str,
        pinned_ip: str,
        path_with_query: str,
        req_headers: dict[str, str],
        start_t: float,
    ) -> tuple[int, dict[str, str], bytes, float]:
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ssl_ctx.verify_mode = ssl.CERT_REQUIRED
        ssl_ctx.check_hostname = True

        conn = _PinnedHTTPSConnection(
            pinned_ip=pinned_ip,
            sni_host=host,
            connect_timeout=self.config.connect_timeout_sec,
            read_timeout=self.config.read_timeout_sec,
            ssl_context=ssl_ctx,
        )
        try:
            conn.request("GET", path_with_query, headers=req_headers)
            resp = conn.getresponse()
            buf = bytearray()
            while True:
                if float(self._clock_fn()) - start_t > self.config.total_timeout_sec:
                    raise EgressDeniedError("Akademik egress reddi: Toplam istek zaman aşımı aşıldı.")
                chunk = resp.read(8192)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > self.config.max_bytes_per_request:
                    raise EgressDeniedError(
                        f"Akademik egress reddi: Yanıt boyutu sınırı aşıldı (>{self.config.max_bytes_per_request})."
                    )
            elapsed = max(0.0, float(self._clock_fn()) - start_t)
            headers_dict = {k: v for k, v in resp.getheaders()}
            return int(resp.status), headers_dict, bytes(buf), elapsed
        except EgressDeniedError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            raise EgressDeniedError(f"Akademik egress bağlantı/TLS hatası: {exc}") from exc
        finally:
            conn.close()
