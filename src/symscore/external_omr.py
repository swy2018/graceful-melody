"""GPL-3.0 arms-length External OMR Provider Protocol (v1).

Allows Graceful Melody (GPL-3.0) to invoke an external commercial or local
proprietary OMR engine strictly out-of-process over HTTP/HTTPS JSON or a
standalone native CLI subprocess, without linking proprietary code or bundling
proprietary weights inside the open-source repository.
"""

from __future__ import annotations

import base64
import email.utils
import http.client
import io
import ipaddress
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from symscore.omr import _run_cancellable_cmd
from symscore.pdf_prep import prepare_omr_pages
from symscore.validator import parse_musicxml, validate_musicxml

ProgressCb = Callable[[int, int, str], None]
PROTOCOL_VERSION = "graceful-omr-v1"
MAX_HTTP_RESPONSE_BYTES = 50 * 1024 * 1024  # 50 MiB hard cap
_FORBIDDEN_SCRIPT_EXTS = {".cmd", ".bat", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".wsh", ".com"}
_PROVIDER_CFG_LOCK = threading.Lock()
_WARMUP_LOCK = threading.Lock()
_WARMUP_LAST_BY_ORIGIN: dict[str, float] = {}
_WARMUP_INFLIGHT_ORIGINS: set[str] = set()
_WARMUP_COOLDOWN_SEC = 150.0


def _default_user_data_root() -> Path:
    data_root = (os.environ.get("SYMSCORE_DATA_DIR") or os.environ.get("SYMSCORE_DATA_ROOT") or "").strip()
    if data_root:
        return Path(data_root)
    if sys.platform == "darwin":
        try:
            return Path.home() / "Library" / "Application Support" / "GracefulMelody" / "UserData"
        except RuntimeError:
            pass
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        return Path(local_app) / "GracefulMelody" / "UserData"
    try:
        return Path.home() / ".graceful_melody"
    except RuntimeError:
        import tempfile
        return Path(tempfile.gettempdir()) / "graceful_melody_userdata"


def _provider_config_path() -> Path:
    return _default_user_data_root() / "omr_provider_config.json"


def _normalize_transcribe_endpoint(raw_url: str) -> str:
    validated = _validate_http_url(raw_url)
    p = urllib.parse.urlparse(validated)
    path = (p.path or "").rstrip("/")
    if not path:
        path = "/v1/transcribe"
    return urllib.parse.urlunparse((p.scheme, p.netloc, path, "", p.query, ""))


def _provider_base_url(endpoint: str) -> str:
    validated = _validate_http_url(endpoint)
    p = urllib.parse.urlparse(validated)
    path = (p.path or "").rstrip("/")
    if path.endswith("/v1/transcribe"):
        path = path[: -len("/v1/transcribe")]
    elif path.endswith("/transcribe"):
        path = path[: -len("/transcribe")]
    return urllib.parse.urlunparse((p.scheme, p.netloc, path, "", "", ""))


def mask_license_key(raw_key: str) -> str:
    k = (raw_key or "").strip()
    if not k:
        return ""
    if len(k) <= 10:
        return k[:3] + "****"
    return f"{k[:8]}****{k[-4:]}"


def _load_provider_config_unlocked(cfg_path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in ("endpoint", "license_key", "key_origin", "client_id"):
                    v = raw.get(k)
                    if isinstance(v, str):
                        data[k] = v.strip()
        except (OSError, json.JSONDecodeError):
            data = {}
    if not data.get("client_id"):
        data["client_id"] = f"gm-{uuid.uuid4().hex}"
        try:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_fd, tmp_name = tempfile.mkstemp(prefix=".omr_cfg_", suffix=".tmp", dir=str(cfg_path.parent))
            tmp_p = Path(tmp_name)
            try:
                with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
                tmp_p.replace(cfg_path)
            except Exception:
                tmp_p.unlink(missing_ok=True)
        except OSError:
            pass
    return {
        "endpoint": data.get("endpoint", ""),
        "license_key": data.get("license_key", ""),
        "key_origin": data.get("key_origin", ""),
        "client_id": data["client_id"],
    }


def _origin_str(url: str) -> str:
    sch, host, port = _url_origin(url)
    return f"{sch}://{host}:{port}"


def load_provider_config() -> dict[str, str]:
    """Load persisted user provider endpoint, license key, and persistent anonymous client_id."""
    cfg_path = _provider_config_path()
    with _PROVIDER_CFG_LOCK:
        return _load_provider_config_unlocked(cfg_path)


def save_provider_config(*, endpoint: str | None = None, license_key: str | None = None) -> dict[str, str]:
    """Atomically persist provider endpoint and/or license key with strict origin isolation (R01)."""
    cfg_path = _provider_config_path()
    with _PROVIDER_CFG_LOCK:
        cur = _load_provider_config_unlocked(cfg_path)
        old_origin = ""
        if cur.get("endpoint"):
            try:
                old_origin = _origin_str(_normalize_transcribe_endpoint(cur["endpoint"]))
            except ValueError:
                old_origin = ""

        if endpoint is not None:
            cleaned_ep = endpoint.strip()
            new_ep = _normalize_transcribe_endpoint(cleaned_ep) if cleaned_ep else ""
            new_origin = _origin_str(new_ep) if new_ep else ""
            cur["endpoint"] = new_ep
            # R01: Never carry a saved license_key across endpoint origins!
            if license_key is None and (not new_origin or new_origin != (cur.get("key_origin") or old_origin)):
                cur["license_key"] = ""
                cur["key_origin"] = ""

        if license_key is not None:
            cleaned_key = license_key.strip()
            cur["license_key"] = cleaned_key
            if cleaned_key and cur.get("endpoint"):
                cur["key_origin"] = _origin_str(_normalize_transcribe_endpoint(cur["endpoint"]))
            else:
                cur["key_origin"] = ""

        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".omr_cfg_", suffix=".tmp", dir=str(cfg_path.parent))
        tmp_p = Path(tmp_name)
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                json.dump(cur, fh, ensure_ascii=False, indent=2)
            tmp_p.replace(cfg_path)
        except Exception:
            tmp_p.unlink(missing_ok=True)
            raise
        return cur


def clear_provider_license_key() -> dict[str, str]:
    try:
        (_default_user_data_root() / "omr_status_cache.json").unlink(missing_ok=True)
    except OSError:
        pass
    return save_provider_config(license_key="")


def trigger_provider_warmup(*, force: bool = False, timeout_seconds: int = 90) -> dict:
    """Fire-and-forget silent background GPU warmup (`POST /v1/warmup`) with per-origin debounce.

    Called when the user selects a scan file for GracefulOMR Pro so serverless GPU cold start
    overlaps with page-range selection instead of blocking after the user clicks Start.
    """
    eff_ep, eff_key, client_id, _cfg_err = _resolve_active_http_endpoint_and_key()
    if not eff_ep:
        return {"triggered": False, "reason": "unconfigured"}
    origin = _origin_str(eff_ep)
    now = time.monotonic()
    with _WARMUP_LOCK:
        if origin in _WARMUP_INFLIGHT_ORIGINS:
            return {"triggered": False, "reason": "inflight"}
        last_ts = _WARMUP_LAST_BY_ORIGIN.get(origin, 0.0)
        if not force and last_ts > 0.0 and (now - last_ts) < _WARMUP_COOLDOWN_SEC:
            return {"triggered": False, "reason": "cooldown"}
        _WARMUP_INFLIGHT_ORIGINS.add(origin)

    warmup_url = _provider_base_url(eff_ep).rstrip("/") + "/v1/warmup"
    parsed = urllib.parse.urlparse(warmup_url)
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Graceful-Client-Id": client_id,
    }
    if eff_key:
        headers["X-License-Key"] = eff_key
        headers["Authorization"] = f"Bearer {eff_key}"

    def _bg_warm() -> None:
        mark_warm = False
        try:
            opener = _build_safe_opener(parsed)
            req = urllib.request.Request(warmup_url, data=b"{}", headers=headers, method="POST")
            with opener.open(req, timeout=max(5, int(timeout_seconds))) as resp:
                raw = resp.read(4096)
                if int(getattr(resp, "status", 200)) < 400:
                    try:
                        payload = json.loads(raw.decode("utf-8", errors="replace"))
                    except Exception:
                        payload = {}
                    mark_warm = isinstance(payload, dict) and payload.get("status") in ("ready", "already_warm")
        except Exception:
            mark_warm = False
        finally:
            with _WARMUP_LOCK:
                _WARMUP_INFLIGHT_ORIGINS.discard(origin)
                if mark_warm:
                    _WARMUP_LAST_BY_ORIGIN[origin] = time.monotonic()

    try:
        threading.Thread(target=_bg_warm, name="gomr-warmup", daemon=True).start()
    except Exception:
        with _WARMUP_LOCK:
            _WARMUP_INFLIGHT_ORIGINS.discard(origin)
        return {"triggered": False, "reason": "thread_error"}
    return {"triggered": True, "reason": "started"}


class ExternalOmrApiError(RuntimeError):
    """Structured error surfaced cleanly from the external OMR HTTP provider (e.g. HTTP 402/401/403)."""

    def __init__(
        self,
        status_code: int,
        error_code: str,
        detail: str,
        *,
        payload: dict | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail
        self.payload = payload or {}
        self.retryable = retryable


def _build_safe_opener(parsed_url: urllib.parse.ParseResult, extra_handlers: list | None = None):
    handlers: list = [_NoRedirectHandler()]
    if extra_handlers:
        handlers.extend(extra_handlers)
    if _is_loopback_host(parsed_url.hostname):
        handlers.insert(0, urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _decode_http_error(exc: urllib.error.HTTPError) -> ExternalOmrApiError:
    raw = b""
    try:
        raw = exc.read(65536)
    except Exception:
        pass
    payload: dict = {}
    _default_details = {
        401: "GracefulOMR Pro 授权校验未通过，请检查激活码或刷新额度。",
        402: "当前设备的 3 次免费试用已用完或套餐已到期，请在爱发电获取激活码后继续使用，或切换内置免费 HOMR。",
        403: "当前激活码无权访问该服务或已达设备上限，请检查授权状态。",
        429: "云端 GracefulOMR Pro 当前请求较多，请稍后重试。",
        502: "云端 GracefulOMR Pro 网关暂时繁忙，请稍后重试。",
        503: "云端 GracefulOMR Pro 正在扩容或冷启动唤醒中，请稍后重试。",
        504: "云端 GracefulOMR Pro 识别超时，建议分批指定页码（如 1-3）后重试。",
    }
    _default_codes = {
        401: "UNAUTHORIZED",
        402: "PAYMENT_REQUIRED",
        403: "FORBIDDEN",
        429: "RATE_LIMITED",
        502: "BAD_GATEWAY",
        503: "SERVICE_UNAVAILABLE",
        504: "GATEWAY_TIMEOUT",
    }
    detail = _default_details.get(exc.code, f"外部 OMR 服务返回 HTTP {exc.code}")
    error_code = _default_codes.get(exc.code, f"HTTP_{exc.code}")
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(parsed, dict):
            payload = parsed
            if isinstance(parsed.get("detail"), str) and parsed["detail"].strip():
                detail = parsed["detail"].strip()
            if isinstance(parsed.get("error_code"), str) and parsed["error_code"].strip():
                error_code = parsed["error_code"].strip()
    except Exception:
        pass
    return ExternalOmrApiError(
        exc.code,
        error_code,
        detail,
        payload=payload,
        retryable=(exc.code in (429, 502, 503)),
    )


def _parse_retry_after_seconds(raw_hdr: str | None) -> float | None:
    if not raw_hdr:
        return None
    s = raw_hdr.strip()
    if not s:
        return None
    try:
        return max(0.2, min(6.0, float(s)))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.2, min(6.0, delta))
    except Exception:
        return None


def _decode_transport_error(exc: BaseException) -> ExternalOmrApiError:
    """Convert raw urllib/socket/SSL transport failures into clean non-retryable user-facing errors."""
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(reason, (TimeoutError, socket.timeout)):
        return ExternalOmrApiError(
            504,
            "TIMEOUT",
            "连接 GracefulOMR Pro 云端服务超时，请检查网络或分批指定页码（如 1-3）后重试。",
            retryable=False,
        )
    reason_cls = type(reason).__name__.lower()
    if "ssl" in reason_cls or "certificate" in str(reason).lower():
        return ExternalOmrApiError(
            502,
            "TLS_ERROR",
            "无法建立到 GracefulOMR Pro 的安全 HTTPS 连接，请检查本机系统时间或代理证书配置。",
            retryable=False,
        )
    return ExternalOmrApiError(
        503,
        "NETWORK_OFFLINE",
        "无法连接 GracefulOMR Pro 云端服务，请检查网络连接或暂时改用内置免费 HOMR 离线识谱。",
        retryable=False,
    )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise RuntimeError(f"External OMR HTTP redirect blocked ({code})")


def _validate_http_url(url: str) -> str:
    if not isinstance(url, str):
        raise ValueError("Unsupported external OMR endpoint URL")
    cleaned = url.strip()
    if not cleaned or "\\" in cleaned or any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("Unsupported external OMR endpoint URL")
    parsed = urllib.parse.urlparse(cleaned)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Unsupported external OMR endpoint URL (invalid port)") from exc
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and port < 1)
    ):
        raise ValueError("Unsupported external OMR endpoint URL")
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname):
        raise ValueError("Non-loopback external OMR endpoint must use HTTPS")
    return cleaned


def _redact_endpoint_url(url: str) -> str:
    """Return scheme://host[:port]/path with query string and fragment stripped."""
    p = urllib.parse.urlparse(url)
    host = p.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{p.port}" if p.port is not None else host
    return f"{p.scheme}://{netloc}{p.path or '/'}"


def _url_origin(url: str) -> tuple[str, str, int]:
    p = urllib.parse.urlparse(url)
    port = p.port if p.port is not None else (443 if p.scheme == "https" else 80)
    return (p.scheme.lower(), (p.hostname or "").lower(), port)


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    low = hostname.strip().lower()
    if low == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(low)
        if addr.is_loopback:
            return True
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.is_loopback
        return False
    except ValueError:
        return False


def _resolve_cli_command(cmd_spec: str) -> str | None:
    cand = cmd_spec.strip()
    if not cand:
        return None
    p = Path(cand)
    resolved = p.resolve() if p.is_file() else (Path(found).resolve() if (found := shutil.which(cand)) else None)
    if resolved is None:
        return None
    # Reject shell batch/script wrappers on Windows to eliminate cmd.exe metacharacter injection.
    if os.name == "nt" and resolved.suffix.lower() in _FORBIDDEN_SCRIPT_EXTS:
        raise ValueError(f"Shell wrapper scripts are not permitted as external OMR CLI: {resolved.name}")
    return str(resolved)


def _sanitize_part_name(part_name: str | None) -> str | None:
    if part_name is None:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in part_name):
        raise ValueError("part_name contains disallowed control characters")
    return part_name.strip() or None


def find_external_omr_provider(*, redact: bool = False) -> dict[str, str] | None:
    """Detect an installed out-of-process external OMR provider (HTTP API or native CLI binary)."""
    env_url = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL", "").strip()
    if env_url:
        try:
            validated = _normalize_transcribe_endpoint(env_url)
            return {"transport": "http", "endpoint": _redact_endpoint_url(validated) if redact else validated}
        except ValueError:
            return None

    cfg = load_provider_config()
    if cfg.get("endpoint"):
        try:
            validated = _normalize_transcribe_endpoint(cfg["endpoint"])
            return {"transport": "http", "endpoint": _redact_endpoint_url(validated) if redact else validated}
        except ValueError:
            pass

    official_ep = os.environ.get("GRACEFUL_OMR_OFFICIAL_ENDPOINT", "").strip()
    if official_ep:
        try:
            validated = _normalize_transcribe_endpoint(official_ep)
            return {"transport": "http", "endpoint": _redact_endpoint_url(validated) if redact else validated}
        except ValueError:
            pass

    env_cmd = os.environ.get("SYMSCORE_EXTERNAL_OMR_CMD", "").strip()
    if env_cmd:
        try:
            resolved = _resolve_cli_command(env_cmd)
        except ValueError:
            return None
        if resolved:
            return {"transport": "cli", "command": resolved}

    bin_name = "graceful-omr-engine.exe" if os.name == "nt" else "graceful-omr-engine"
    default_bin = _default_user_data_root() / "extensions" / "graceful_omr_engine" / bin_name
    if default_bin.is_file():
        return {"transport": "cli", "command": str(default_bin)}
    return None


def _resolve_active_http_endpoint_and_key(
    endpoint: str | None = None,
    license_key: str | None = None,
) -> tuple[str, str, str, str]:
    """Return `(endpoint, key, client_id, config_error)` with strict origin isolation (R01/R02/R13)."""
    cfg = load_provider_config()
    client_id = cfg["client_id"]
    env_url = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL", "").strip()
    env_norm = ""
    cfg_error = ""
    if env_url:
        try:
            env_norm = _normalize_transcribe_endpoint(env_url)
        except ValueError as exc:
            cfg_error = str(exc)

    eff_ep = ""
    if endpoint and endpoint.strip():
        eff_ep = _normalize_transcribe_endpoint(endpoint)
        if not env_url:
            cfg_error = ""
    elif env_norm:
        eff_ep = env_norm
    elif not env_url and cfg.get("endpoint"):
        try:
            eff_ep = _normalize_transcribe_endpoint(cfg["endpoint"])
            cfg_error = ""
        except ValueError as exc:
            cfg_error = str(exc)
    elif not env_url:
        official_ep = os.environ.get("GRACEFUL_OMR_OFFICIAL_ENDPOINT", "").strip()
        if official_ep:
            try:
                eff_ep = _normalize_transcribe_endpoint(official_ep)
                cfg_error = ""
            except ValueError as exc:
                cfg_error = str(exc)

    eff_key = (license_key or "").strip()
    if not eff_key and eff_ep:
        eff_origin = _origin_str(eff_ep)
        # R02: Only attach SYMSCORE_EXTERNAL_OMR_KEY when SYMSCORE_EXTERNAL_OMR_URL is set, valid, and matches origin!
        env_key = os.environ.get("SYMSCORE_EXTERNAL_OMR_KEY", "").strip()
        if env_key and env_norm and eff_origin == _origin_str(env_norm):
            eff_key = env_key
        elif cfg.get("license_key"):
            key_orig = cfg.get("key_origin", "")
            if not key_orig and cfg.get("endpoint"):
                try:
                    key_orig = _origin_str(_normalize_transcribe_endpoint(cfg["endpoint"]))
                except ValueError:
                    key_orig = ""
            if key_orig and eff_origin == key_orig:
                eff_key = cfg["license_key"]
    return eff_ep, eff_key, client_id, cfg_error


def _is_cold_start_retryable_exc(exc: BaseException) -> bool:
    """Return True only for transient cold-start read timeouts, remote disconnects, or 502/503/504 bounces."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (502, 503, 504)
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionResetError, http.client.RemoteDisconnected)):
        return True
    if isinstance(reason, (TimeoutError, socket.timeout, ConnectionResetError, http.client.RemoteDisconnected)):
        return True
    if isinstance(reason, ConnectionRefusedError):
        return False
    low = str(reason).lower()
    return "timed out" in low or "remote end closed" in low or "connection reset" in low


def _is_timeout_exc(exc: BaseException) -> bool:
    reason = getattr(exc, "reason", exc)
    return (
        isinstance(exc, (TimeoutError, socket.timeout))
        or isinstance(reason, (TimeoutError, socket.timeout))
        or "timed out" in str(reason).lower()
    )


def get_provider_license_status(*, timeout_seconds: int = 15) -> dict:
    """Query local provider config and live remote license / 3-trial entitlement status."""
    eff_ep, eff_key, client_id, cfg_error = _resolve_active_http_endpoint_and_key()
    default_plans = [
        {"code": "day", "label_zh": "天卡", "label_en": "Day Pass", "duration_days": 1, "price_cny": 28, "price_usd": 4.99, "price_label_zh": "¥28", "price_label_en": "¥28 ($4.99)"},
        {"code": "month", "label_zh": "月卡", "label_en": "Monthly Pass", "duration_days": 30, "price_cny": 58, "price_usd": 9.99, "price_label_zh": "¥58", "price_label_en": "¥58 ($9.99)"},
        {"code": "year", "label_zh": "年卡", "label_en": "Annual Pass", "duration_days": 365, "price_cny": 598, "price_usd": 99.99, "price_label_zh": "¥598", "price_label_en": "¥598 ($99.99)"},
    ]
    base_resp = {
        "configured": bool(eff_ep),
        "reachable": False,
        "endpoint": _redact_endpoint_url(eff_ep) if eff_ep else "",
        "has_license_key": bool(eff_key),
        "masked_key": mask_license_key(eff_key),
        "client_id": client_id,
        "valid": False,
        "mode": ("invalid_endpoint" if cfg_error else "unconfigured") if not eff_ep else "offline",
        "plan": None,
        "plan_label_zh": "",
        "plan_label_en": "",
        "trial_used": 0,
        "trial_limit": 3,
        "trial_remaining": 3,
        "trial_max_pages": 10,
        "bound_devices": 0,
        "max_devices": 0,
        "daily_pages_used": 0,
        "daily_pages_limit": 0,
        "expires_at": None,
        "remaining_days": None,
        "plans": default_plans,
        "message": (
            f"服务地址配置无效：{cfg_error}"
            if (cfg_error and not eff_ep)
            else (
                "未配置云端识谱服务地址；如需接入团队内网或自建节点，可展开「高级：自定义引擎节点」。"
                if not eff_ep
                else "正在连接 GracefulOMR Pro 服务…"
            )
        ),
    }
    if not eff_ep:
        return base_resp

    status_url = _provider_base_url(eff_ep).rstrip("/") + "/v1/license/status"
    parsed = urllib.parse.urlparse(status_url)
    headers = {
        "Accept": "application/json",
        "X-Graceful-Client-Id": client_id,
    }
    if eff_key:
        headers["X-License-Key"] = eff_key
        headers["Authorization"] = f"Bearer {eff_key}"

    opener = _build_safe_opener(parsed)
    for attempt in range(2):
        req = urllib.request.Request(status_url, headers=headers, method="GET")
        try:
            with opener.open(req, timeout=timeout_seconds) as resp:
                data = json.loads(resp.read(65536).decode("utf-8"))
            if isinstance(data, dict):
                base_resp.update(
                    {
                        "reachable": True,
                        "valid": bool(data.get("valid", False)),
                        "mode": str(data.get("mode") or "trial"),
                        "plan": data.get("plan"),
                        "plan_label_zh": str(data.get("plan_label_zh") or ""),
                        "plan_label_en": str(data.get("plan_label_en") or ""),
                        "trial_used": int(data["trial_used"]) if data.get("trial_used") is not None else 0,
                        "trial_limit": int(data["trial_limit"]) if data.get("trial_limit") is not None else 3,
                        "trial_remaining": int(data["trial_remaining"]) if data.get("trial_remaining") is not None else 0,
                        "trial_max_pages": int(data.get("trial_max_pages") or 10),
                        "bound_devices": int(data.get("bound_devices") or 0),
                        "max_devices": int(data.get("max_devices") or 0),
                        "daily_pages_used": int(data.get("daily_pages_used") or 0),
                        "daily_pages_limit": int(data.get("daily_pages_limit") or 0),
                        "expires_at": data.get("expires_at"),
                        "remaining_days": data.get("remaining_days"),
                        "plans": data.get("plans") or default_plans,
                        "message": str(data.get("message") or ""),
                    }
                )
            break
        except urllib.error.HTTPError as exc:
            if attempt == 0 and _is_cold_start_retryable_exc(exc):
                exc.close()
                time.sleep(0.8)
                continue
            err = _decode_http_error(exc)
            base_resp["reachable"] = True
            base_resp["mode"] = "error"
            base_resp["message"] = err.detail
            break
        except Exception as exc:
            if attempt == 0 and _is_cold_start_retryable_exc(exc):
                time.sleep(0.8)
                continue
            base_resp["reachable"] = False
            base_resp["mode"] = "offline"
            if _is_timeout_exc(exc):
                base_resp["message"] = "云端引擎正在唤醒或网络较慢，请稍后点击「刷新额度」重试；也可改用下方离线 HOMR。"
            else:
                base_resp["message"] = "暂时无法连接云端服务，请检查网络后点击「刷新额度」重试。"
            break
    return base_resp


def activate_provider_license(
    *,
    endpoint: str | None = None,
    license_key: str | None = None,
    timeout_seconds: int = 18,
) -> dict:
    """Validate/activate on remote server FIRST, then atomically persist endpoint & license key (R01/R14)."""
    cleaned_ep = (endpoint or "").strip()
    cleaned_key = (license_key or "").strip()

    eff_ep, _, client_id, cfg_error = _resolve_active_http_endpoint_and_key(endpoint=cleaned_ep or None)
    # D10: Fail closed when SYMSCORE_EXTERNAL_OMR_URL is explicitly set to an invalid URL
    env_url_raw = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL", "").strip()
    if env_url_raw:
        try:
            env_norm = _normalize_transcribe_endpoint(env_url_raw)
        except ValueError as exc:
            raise ValueError(f"当前环境变量 SYMSCORE_EXTERNAL_OMR_URL 配置无效：{exc}") from exc
        if cleaned_ep and eff_ep and _origin_str(eff_ep) != _origin_str(env_norm):
            raise ValueError(
                f"当前环境变量 SYMSCORE_EXTERNAL_OMR_URL 已锁定服务地址 {_redact_endpoint_url(env_norm)}，请先取消该环境变量后再切换到其他服务器。"
            )
    if not eff_ep:
        raise ValueError(
            f"服务地址配置无效：{cfg_error}"
            if cfg_error
            else "未配置云端识谱服务地址；如需接入团队内网或自建节点，请展开下方「高级：自定义引擎节点」填写地址。"
        )

    if not cleaned_key:
        # Save endpoint (clearing any cross-origin key!) & refresh 3-trial status
        if cleaned_ep:
            save_provider_config(endpoint=eff_ep)
        return get_provider_license_status(timeout_seconds=timeout_seconds)

    act_url = _provider_base_url(eff_ep).rstrip("/") + "/v1/license/activate"
    parsed = urllib.parse.urlparse(act_url)
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Graceful-Client-Id": client_id,
    }
    body = json.dumps({"license_key": cleaned_key, "client_id": client_id}).encode("utf-8")
    opener = _build_safe_opener(parsed)
    data = None
    for attempt in range(2):
        req = urllib.request.Request(act_url, data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout_seconds) as resp:
                data = json.loads(resp.read(65536).decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            if attempt == 0 and _is_cold_start_retryable_exc(exc):
                exc.close()
                time.sleep(0.8)
                continue
            raise _decode_http_error(exc) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, http.client.HTTPException) as exc:
            if attempt == 0 and _is_cold_start_retryable_exc(exc):
                time.sleep(0.8)
                continue
            raise _decode_transport_error(exc) from exc

    if not isinstance(data, dict) or data.get("valid") is not True:
        raise RuntimeError("目标服务未返回有效的 GracefulOMR Pro 授权响应，请检查服务地址。")

    save_provider_config(endpoint=eff_ep, license_key=cleaned_key)
    status = get_provider_license_status(timeout_seconds=10)
    if data.get("message"):
        status["message"] = str(data["message"])
    return status


_MAX_QR_PNG_BYTES = 128 * 1024  # 128 KiB safety cap for rendered QR PNG


def _is_local_or_noncanonical_host(hostname: str | None) -> bool:
    """Reject localhost variants, percent/IDNA/fullwidth spoofs, unspecified/loopback IPs, and shorthand IPv4 (D3-4/D4-2)."""
    if not hostname:
        return True
    low = hostname.strip().lower()
    if "%" in low:
        return True
    if not low.isascii():
        try:
            low = low.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return True
    stripped = low.rstrip(".")
    if not stripped or stripped == "localhost" or stripped.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(low)
        if addr.is_loopback or addr.is_unspecified:
            return True
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.is_loopback or addr.ipv4_mapped.is_unspecified
        return False
    except ValueError:
        pass
    # Catch shorthand/hex/octal/integer IPv4 forms (e.g. 127.1, 0x7f000001, 2130706433, 0177.0.0.1, 0)
    try:
        packed = socket.inet_aton(stripped)
        v4 = ipaddress.IPv4Address(packed)
        if v4.is_loopback or v4.is_unspecified or stripped != str(v4):
            return True
    except OSError:
        pass
    return False


def _validate_checkout_url(raw_url: str | None, *, allow_loopback: bool = False) -> str:
    """Strictly allow HTTPS checkout URLs; allow loopback only when provider endpoint itself is loopback (D2-6/D3-4)."""
    if not isinstance(raw_url, str):
        return ""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    try:
        validated = _validate_http_url(cleaned)
    except ValueError:
        return ""
    host = urllib.parse.urlparse(validated).hostname
    if not allow_loopback and _is_local_or_noncanonical_host(host):
        return ""
    return validated


def _validate_qr_png_base64(raw_b64: str | None) -> str:
    """Verify server-supplied QR PNG is a valid non-animated <=128 KiB, <=2048x2048 PNG with intact IDAT (D8/D2-6)."""
    if not isinstance(raw_b64, str):
        return ""
    cleaned = raw_b64.strip()
    if not cleaned or len(cleaned) > (_MAX_QR_PNG_BYTES * 4 // 3) + 16:
        return ""
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except Exception:
        return ""
    if not raw or len(raw) > _MAX_QR_PNG_BYTES or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as im:
            if (im.format or "").upper() != "PNG" or getattr(im, "is_animated", False):
                return ""
            w, h = im.size
            if w < 16 or h < 16 or w > 2048 or h > 2048:
                return ""
            im.load()
    except Exception:
        return ""
    return base64.b64encode(raw).decode("ascii")


def _default_billing_channels() -> list[dict]:
    return [
        {"code": "alipay", "label_zh": "支付宝", "label_en": "Alipay", "currency": "CNY", "ux_type": "qr_or_web", "enabled": False, "backend": "unconfigured"},
        {"code": "wechat_pay", "label_zh": "微信支付", "label_en": "WeChat Pay", "currency": "CNY", "ux_type": "qr_or_web", "enabled": False, "backend": "unconfigured"},
        {"code": "card", "label_zh": "银行卡", "label_en": "Bank Card", "currency": "CNY", "ux_type": "web", "enabled": False, "backend": "unconfigured"},
        {"code": "paypal", "label_zh": "PayPal", "label_en": "PayPal", "currency": "USD", "ux_type": "web", "enabled": False, "backend": "unconfigured"},
    ]


def get_billing_channels(*, timeout_seconds: int = 8) -> dict:
    """Fetch available payment channels (Alipay / WeChat Pay / Bank Card / PayPal) and live prices."""
    eff_ep, _, _, _ = _resolve_active_http_endpoint_and_key()
    default_plans = [
        {"code": "day", "label_zh": "天卡", "label_en": "Day Pass", "duration_days": 1, "price_cny": 28, "price_usd": 4.99, "price_label_zh": "¥28", "price_label_en": "¥28 ($4.99)"},
        {"code": "month", "label_zh": "月卡", "label_en": "Monthly Pass", "duration_days": 30, "price_cny": 58, "price_usd": 9.99, "price_label_zh": "¥58", "price_label_en": "¥58 ($9.99)"},
        {"code": "year", "label_zh": "年卡", "label_en": "Annual Pass", "duration_days": 365, "price_cny": 598, "price_usd": 99.99, "price_label_zh": "¥598", "price_label_en": "¥598 ($99.99)"},
    ]
    out = {
        "configured": bool(eff_ep),
        "reachable": False,
        "billing_enabled": False,
        "plans": default_plans,
        "channels": _default_billing_channels(),
    }
    if not eff_ep:
        return out

    url = _provider_base_url(eff_ep).rstrip("/") + "/v1/billing/channels"
    parsed = urllib.parse.urlparse(url)
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    opener = _build_safe_opener(parsed)
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            data = json.loads(resp.read(65536).decode("utf-8"))
        if isinstance(data, dict):
            out["reachable"] = True
            out["billing_enabled"] = bool(data.get("billing_enabled", False))
            if isinstance(data.get("plans"), list) and data["plans"]:
                out["plans"] = data["plans"]
            if isinstance(data.get("channels"), list) and data["channels"]:
                out["channels"] = data["channels"]
    except Exception:
        out["reachable"] = False
    return out


def create_billing_order(
    *,
    plan: str,
    channel: str,
    currency: str | None = None,
    endpoint: str | None = None,
    timeout_seconds: int = 15,
) -> dict:
    """Create a live commercial payment order and return validated checkout URL / QR PNG."""
    norm_plan = (plan or "").strip().lower()
    norm_chan = (channel or "").strip().lower()
    norm_curr = (currency or "").strip().upper() or None
    if norm_plan not in ("day", "month", "year"):
        raise ValueError("套餐仅支持 day / month / year")
    if norm_chan not in ("alipay", "wechat_pay", "card", "paypal", "afdian"):
        raise ValueError("支付渠道仅支持 alipay / wechat_pay / card / paypal / afdian")
    if norm_curr is not None and norm_curr not in ("CNY", "USD"):
        raise ValueError("币种仅支持 CNY 或 USD")

    cleaned_ep = (endpoint or "").strip() if isinstance(endpoint, str) else ""
    eff_ep, _, client_id, cfg_error = _resolve_active_http_endpoint_and_key(endpoint=cleaned_ep or None)
    env_url_raw = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL", "").strip()
    if env_url_raw:
        try:
            env_norm = _normalize_transcribe_endpoint(env_url_raw)
        except ValueError as exc:
            raise ValueError(f"当前环境变量 SYMSCORE_EXTERNAL_OMR_URL 配置无效：{exc}") from exc
        if cleaned_ep and eff_ep and _origin_str(eff_ep) != _origin_str(env_norm):
            raise ValueError(
                f"当前环境变量 SYMSCORE_EXTERNAL_OMR_URL 已锁定服务地址 {_redact_endpoint_url(env_norm)}，无法向其他服务器下单。"
            )
    if not eff_ep:
        raise ValueError(
            f"服务地址配置无效：{cfg_error}" if cfg_error else "请先配置 GracefulOMR Pro 服务地址后再下单购买。"
        )

    order_url = _provider_base_url(eff_ep).rstrip("/") + "/v1/billing/orders"
    parsed = urllib.parse.urlparse(order_url)
    payload: dict = {"plan": norm_plan, "channel": norm_chan}
    if norm_curr is not None:
        payload["currency"] = norm_curr
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Graceful-Client-Id": client_id,
    }
    opener = _build_safe_opener(parsed)
    req = urllib.request.Request(order_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            data = json.loads(resp.read(262_144).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _decode_http_error(exc) from exc

    if not isinstance(data, dict) or not data.get("order_id") or not data.get("order_token"):
        raise RuntimeError("支付服务未返回有效的订单凭证。")

    # D7/D2-6: Validate checkout_url & QR BEFORE returning, block remote-to-loopback checkout URLs,
    # require at least one valid payment artifact, and NEVER clobber saved config until claim!
    ep_is_loopback = _is_loopback_host(parsed.hostname)
    safe_checkout = _validate_checkout_url(data.get("checkout_url"), allow_loopback=ep_is_loopback)
    safe_qr_b64 = _validate_qr_png_base64(data.get("qr_png_base64"))
    if not safe_checkout and not safe_qr_b64:
        raise RuntimeError("支付服务未返回有效的支付链接或二维码图像。")

    return {
        "order_id": str(data["order_id"]),
        "order_token": str(data["order_token"]),
        "endpoint": eff_ep,
        "plan": str(data.get("plan") or norm_plan),
        "plan_label_zh": str(data.get("plan_label_zh") or ""),
        "plan_label_en": str(data.get("plan_label_en") or ""),
        "channel": str(data.get("channel") or norm_chan),
        "provider": str(data.get("provider") or ""),
        "currency": str(data.get("currency") or "CNY"),
        "amount_minor": int(data.get("amount_minor") or 0),
        "amount_display": str(data.get("amount_display") or ""),
        "status": str(data.get("status") or "pending"),
        "checkout_url": safe_checkout,
        "qr_png_base64": safe_qr_b64,
        "expires_at": data.get("expires_at"),
    }


def poll_and_autoclaim_billing_order(
    *,
    order_id: str,
    order_token: str,
    endpoint: str | None = None,
    timeout_seconds: int = 8,
) -> dict:
    """Poll order payment status; upon payment confirmation, auto-claim & origin-locked save license key."""
    oid = (order_id or "").strip() if isinstance(order_id, str) else ""
    otok = (order_token or "").strip() if isinstance(order_token, str) else ""
    if not oid or not otok:
        raise ValueError("缺少订单号或查询凭证。")

    cleaned_ep = (endpoint or "").strip() if isinstance(endpoint, str) else ""
    eff_ep, _, client_id, cfg_error = _resolve_active_http_endpoint_and_key(endpoint=cleaned_ep or None)
    env_url_raw = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL", "").strip()
    if env_url_raw:
        try:
            env_norm = _normalize_transcribe_endpoint(env_url_raw)
        except ValueError as exc:
            raise ValueError(f"当前环境变量 SYMSCORE_EXTERNAL_OMR_URL 配置无效：{exc}") from exc
        if cleaned_ep and eff_ep and _origin_str(eff_ep) != _origin_str(env_norm):
            raise ValueError("服务地址与环境变量锁定地址不一致。")
    if not eff_ep:
        raise ValueError(f"服务地址配置无效：{cfg_error}" if cfg_error else "未配置 GracefulOMR Pro 服务地址。")

    step_timeout = max(3, min(int(timeout_seconds), 8))
    base = _provider_base_url(eff_ep).rstrip("/")
    safe_oid = urllib.parse.quote(oid, safe="")
    headers = {
        "Accept": "application/json",
        "X-Graceful-Client-Id": client_id,
        "X-Order-Token": otok,
    }
    status_url = f"{base}/v1/billing/orders/{safe_oid}"
    opener = _build_safe_opener(urllib.parse.urlparse(status_url))
    req = urllib.request.Request(status_url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=step_timeout) as resp:
            st = json.loads(resp.read(65536).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _decode_http_error(exc) from exc

    if not isinstance(st, dict):
        raise RuntimeError("订单状态响应格式异常。")

    if st.get("status") == "paid" and st.get("can_claim"):
        claim_url = f"{base}/v1/billing/orders/{safe_oid}/claim"
        c_req = urllib.request.Request(claim_url, data=b"{}", headers={**headers, "Content-Type": "application/json"}, method="POST")
        try:
            with opener.open(c_req, timeout=step_timeout) as c_resp:
                claimed = json.loads(c_resp.read(65536).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise _decode_http_error(exc) from exc

        raw_key = str((claimed or {}).get("license_key") or "").strip()
        if not raw_key:
            raise RuntimeError("自动领取密钥失败：服务端未返回有效密钥。")
        save_provider_config(endpoint=eff_ep, license_key=raw_key)
        provider_status = get_provider_license_status(timeout_seconds=step_timeout)
        # D2-5/D3-3: Only mark activated=True when live provider status confirms THIS exact key on THIS exact origin
        expected_mask = mask_license_key(raw_key)
        pst_mask = str(provider_status.get("masked_key") or "")
        pst_ep = str(provider_status.get("endpoint") or "")
        same_origin = False
        if pst_ep:
            try:
                same_origin = _origin_str(pst_ep) == _origin_str(eff_ep)
            except ValueError:
                same_origin = False
        is_verified_active = bool(
            same_origin
            and provider_status.get("valid") is True
            and provider_status.get("mode") in ("licensed", "unrestricted")
            and bool(pst_mask)
            and pst_mask == expected_mask
        )
        return {
            "order_id": oid,
            "status": "paid",
            "claimed": True,
            "activated": is_verified_active,
            "license_key": raw_key,
            "masked_key": expected_mask,
            "provider_status": provider_status,
        }

    # D4/D2-5: Distinguish already-claimed-elsewhere from locally activated; never cross-origin attach status
    already_claimed = bool(st.get("claimed", False))
    res_out = {
        "order_id": oid,
        "status": str(st.get("status") or "pending"),
        "claimed": already_claimed,
        "activated": False,
        "can_claim": bool(st.get("can_claim", False)),
        "amount_display": str(st.get("amount_display") or ""),
        "expires_at": st.get("expires_at"),
    }
    if already_claimed:
        saved_ep, _, _, _ = _resolve_active_http_endpoint_and_key()
        if saved_ep and _origin_str(saved_ep) == _origin_str(eff_ep):
            res_out["provider_status"] = get_provider_license_status(timeout_seconds=step_timeout)
    return res_out


def _read_upload_bytes(inp: Path, pages: list[int] | None) -> tuple[bytes, list[int] | None]:
    """Slice PDF inputs to only the requested pages before external upload to avoid leaking unselected pages."""
    if pages and inp.suffix.lower() == ".pdf":
        import pymupdf

        src = pymupdf.open(inp)
        dst = pymupdf.open()
        try:
            selected = [p for p in pages if 1 <= p <= len(src)]
            if not selected:
                raise ValueError(f"Requested pages {pages} out of range for PDF with {len(src)} pages")
            for pno in selected:
                dst.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
            return dst.tobytes(), list(range(1, len(selected) + 1))
        finally:
            dst.close()
            src.close()
    return inp.read_bytes(), pages


def _invoke_http_provider(
    endpoint: str,
    inp: Path,
    *,
    pages: list[int] | None,
    part_name: str | None,
    api_key: str | None,
    allow_env_key: bool,
    timeout_seconds: int,
    cancel_event: threading.Event | None,
    progress_cb: ProgressCb | None = None,
) -> dict:
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OMR_CANCELLED")
    url = _validate_http_url(endpoint)
    parsed = urllib.parse.urlparse(url)
    upload_bytes, mapped_pages = _read_upload_bytes(inp, pages)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OMR_CANCELLED")
    payload = {
        "protocol": PROTOCOL_VERSION,
        "filename": inp.name,
        "content_base64": base64.b64encode(upload_bytes).decode("ascii"),
        "pages": mapped_pages,
        "part_name": part_name,
        "return_measure_confidence": True,
    }
    cfg = load_provider_config()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Graceful-Client-Id": cfg["client_id"],
    }
    token = (api_key or "").strip()
    if not token and allow_env_key:
        token = os.environ.get("SYMSCORE_EXTERNAL_OMR_KEY", "").strip()
    if not token and cfg.get("license_key"):
        key_orig = cfg.get("key_origin", "")
        if not key_orig and cfg.get("endpoint"):
            try:
                key_orig = _origin_str(_normalize_transcribe_endpoint(cfg["endpoint"]))
            except ValueError:
                key_orig = ""
        if key_orig and _origin_str(url) == key_orig:
            token = cfg["license_key"]
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["X-License-Key"] = token

    body_bytes = json.dumps(payload).encode("utf-8")
    _retry_delays = (2.0, 5.0)
    t_invoke = time.perf_counter()
    deadline = t_invoke + max(1.0, float(timeout_seconds))

    def _run_attempt(attempt_timeout: float) -> tuple[bytes | None, BaseException | None, float | None]:
        active_conns: list = []
        active_resps: list = []
        conn_lock = threading.Lock()

        class _TrackedHTTPHandler(urllib.request.HTTPHandler):
            def do_open(self, http_class, req, **http_conn_args):  # noqa: ANN001
                def _factory(*a, **kw):  # noqa: ANN002, ANN003
                    c = http_class(*a, **kw)
                    with conn_lock:
                        active_conns.append(c)
                    return c

                return super().do_open(_factory, req, **http_conn_args)

        class _TrackedHTTPSHandler(urllib.request.HTTPSHandler):
            def do_open(self, http_class, req, **http_conn_args):  # noqa: ANN001
                def _factory(*a, **kw):  # noqa: ANN002, ANN003
                    c = http_class(*a, **kw)
                    with conn_lock:
                        active_conns.append(c)
                    return c

                return super().do_open(_factory, req, **http_conn_args)

        handlers: list = [_NoRedirectHandler(), _TrackedHTTPHandler(), _TrackedHTTPSHandler()]
        if _is_loopback_host(parsed.hostname):
            handlers.insert(0, urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")

        result_box: dict = {}
        done_ev = threading.Event()

        def _worker() -> None:
            try:
                if cancel_event is not None and cancel_event.is_set():
                    result_box["error"] = RuntimeError("OMR_CANCELLED")
                    return
                with opener.open(req, timeout=attempt_timeout) as resp:
                    with conn_lock:
                        active_resps.append(resp)
                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            result_box["error"] = RuntimeError("OMR_CANCELLED")
                            return
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_HTTP_RESPONSE_BYTES:
                            result_box["error"] = RuntimeError("External OMR HTTP response exceeded 50 MiB limit")
                            return
                        chunks.append(chunk)
                    result_box["raw"] = b"".join(chunks)
            except urllib.error.HTTPError as exc:
                retry_hdr = exc.headers.get("Retry-After") if exc.headers else None
                parsed_ra = _parse_retry_after_seconds(retry_hdr)
                if parsed_ra is not None:
                    result_box["retry_after"] = parsed_ra
                result_box["error"] = _decode_http_error(exc)
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
                result_box["error"] = _decode_transport_error(exc)
            except Exception as exc:
                result_box["error"] = exc
            finally:
                done_ev.set()

        worker = threading.Thread(target=_worker, daemon=True)
        worker.start()

        last_tick = time.perf_counter()
        while not done_ev.wait(timeout=0.05):
            if cancel_event is not None and cancel_event.is_set():
                with conn_lock:
                    for r_obj in list(active_resps):
                        raw_fp = getattr(getattr(r_obj, "fp", None), "raw", None)
                        sock = getattr(raw_fp, "_sock", None)
                        if sock is not None:
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            try:
                                sock.close()
                            except OSError:
                                pass
                    for c in list(active_conns):
                        sock = getattr(c, "sock", None)
                        if sock is not None:
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            try:
                                sock.close()
                            except OSError:
                                pass
                worker.join(timeout=1.5)
                raise RuntimeError("OMR_CANCELLED")
            if progress_cb is not None:
                now = time.perf_counter()
                if now - last_tick >= 1.5:
                    last_tick = now
                    elapsed = int(now - t_invoke)
                    pct = min(85, 45 + int(min(40.0, elapsed * 1.4)))
                    if elapsed < 25:
                        msg = f"正在唤醒云端识别引擎，首次约需 20–40 秒（已用 {elapsed} 秒）…"
                    else:
                        msg = f"正在由云端识别引擎逐行识别乐谱（已用 {elapsed} 秒）…"
                    progress_cb(pct, 100, msg)

        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("OMR_CANCELLED")
        return result_box.get("raw"), result_box.get("error"), result_box.get("retry_after")

    raw_bytes: bytes | None = None
    last_err: BaseException | None = None
    for attempt in range(len(_retry_delays) + 1):
        rem_timeout = deadline - time.perf_counter()
        if rem_timeout <= 0.1:
            raise _decode_transport_error(TimeoutError("overall deadline exceeded"))
        raw_bytes, err, retry_after = _run_attempt(max(0.5, rem_timeout))
        if err is None and raw_bytes is not None:
            break
        last_err = err
        is_transient = isinstance(err, ExternalOmrApiError) and err.retryable
        if not is_transient or attempt >= len(_retry_delays):
            raise err  # type: ignore[misc]
        wait_s = retry_after if retry_after is not None else _retry_delays[attempt]
        rem_after = deadline - time.perf_counter()
        if rem_after <= wait_s + 0.5:
            raise err  # type: ignore[misc]
        wait_lbl = f"{wait_s:.1f}" if wait_s < 1.0 else str(max(1, round(wait_s)))
        if progress_cb is not None:
            progress_cb(
                42,
                100,
                f"GracefulOMR Pro 云端节点唤醒中，{wait_lbl} 秒后自动重试（{attempt + 1}/{len(_retry_delays)}）…",
            )
        if cancel_event is not None:
            if cancel_event.wait(timeout=wait_s):
                raise RuntimeError("OMR_CANCELLED")
        else:
            time.sleep(wait_s)

    if raw_bytes is None:
        raise last_err or RuntimeError("External OMR HTTP provider returned empty response")

    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("musicxml"), str) or not data["musicxml"].strip():
        raise RuntimeError("External OMR HTTP provider returned no valid 'musicxml' payload")
    return data


def _validate_and_write_musicxml_atomic(xml_bytes: bytes, dest: Path) -> bytes:
    """Reject ZIP/.mxl containers or malformed payloads, validate MusicXML, then atomically write."""
    if not xml_bytes or xml_bytes.lstrip().startswith(b"PK"):
        raise RuntimeError("External OMR provider returned an invalid or compressed non-XML payload")
    parse_musicxml(xml_bytes)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".ext_omr_", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            fh.write(xml_bytes)
        tmp_path.replace(dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return xml_bytes


def run_external_omr_provider(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    pages: list[int] | None = None,
    part_name: str | None = None,
    endpoint: str | None = None,
    api_key: str | None = None,
    command: str | None = None,
    timeout_seconds: int = 300,
    progress_cb: ProgressCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Transcribe a score via an external out-of-process OMR provider (HTTP or native CLI)."""
    t0 = time.perf_counter()
    inp = Path(input_path).resolve()
    if not inp.is_file():
        raise FileNotFoundError(f"Input file not found: {inp}")
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    safe_part_name = _sanitize_part_name(part_name)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OMR_CANCELLED")

    env_url_raw = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL", "").strip()
    env_origin = None
    if env_url_raw:
        try:
            env_origin = _url_origin(_normalize_transcribe_endpoint(env_url_raw))
        except ValueError:
            env_origin = None

    provider: dict[str, str] | None = None
    allow_env_key = False
    if endpoint and endpoint.strip():
        validated = _normalize_transcribe_endpoint(endpoint)
        provider = {"transport": "http", "endpoint": validated}
        # Prevent auth-token exfiltration: only reuse SYMSCORE_EXTERNAL_OMR_KEY when override matches valid env origin.
        allow_env_key = env_origin is not None and _url_origin(validated) == env_origin
    elif command and command.strip():
        resolved = _resolve_cli_command(command)
        if not resolved:
            raise RuntimeError(f"External OMR CLI binary not found: {command}")
        provider = {"transport": "cli", "command": resolved}
    else:
        provider = find_external_omr_provider()
        if provider and provider.get("transport") == "http":
            allow_env_key = env_origin is not None and _url_origin(provider["endpoint"]) == env_origin

    if provider is None:
        raise ExternalOmrApiError(
            503,
            "UNCONFIGURED",
            "GracefulOMR Pro 云端节点尚未连接；可展开「高级：自定义引擎节点」填入服务地址，或切换下方「HOMR 离线基础识谱」。",
        )

    if progress_cb:
        progress_cb(15, 100, "正在准备原稿对照页…")
    prep = prepare_omr_pages(inp, out_dir / "prepared_pages", pages=pages, target_width=1600, clean_pencil_noise=False)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OMR_CANCELLED")

    final_xml = out_dir / f"{inp.stem}.musicxml"
    engine_label = f"external-omr ({provider['transport']})"
    repairs: list[str] = []
    confidence = None
    measure_confidence: list[dict] | None = None
    entitlement: dict | None = None

    if provider["transport"] == "http":
        if progress_cb:
            progress_cb(45, 100, "正在唤醒云端识别引擎，首次约需 20–40 秒…")
        resp = _invoke_http_provider(
            provider["endpoint"],
            inp,
            pages=pages,
            part_name=safe_part_name,
            api_key=api_key,
            allow_env_key=allow_env_key,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            progress_cb=progress_cb,
        )
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("OMR_CANCELLED")
        xml_bytes = _validate_and_write_musicxml_atomic(resp["musicxml"].encode("utf-8"), final_xml)
        engine_label = str(resp.get("engine") or engine_label)
        raw_rep = resp.get("repairs_applied")
        if isinstance(raw_rep, list):
            repairs = [str(item) for item in raw_rep]
        else:
            repairs = [f"Transcribed via external HTTP provider ({engine_label})"]
        confidence = resp.get("confidence")
        raw_mc = resp.get("measure_confidence")
        if isinstance(raw_mc, list) and all(isinstance(item, dict) for item in raw_mc):
            measure_confidence = raw_mc
        if isinstance(resp.get("entitlement"), dict):
            entitlement = resp["entitlement"]
    else:
        if progress_cb:
            progress_cb(45, 100, "正在调用独立外部 OMR 进程…")
        safe_ext = "".join(ch for ch in inp.suffix.lower() if ch.isalnum() or ch == ".") or ".bin"
        with tempfile.TemporaryDirectory(prefix="ext_omr_cli_", dir=str(out_dir)) as stage_dir_str:
            stage_dir = Path(stage_dir_str)
            staged_inp = stage_dir / f"input{safe_ext}"
            upload_bytes, mapped_pages = _read_upload_bytes(inp, pages)
            staged_inp.write_bytes(upload_bytes)
            cli_tmp_out = stage_dir / "output.musicxml"
            cmd = [
                provider["command"],
                f"--input={staged_inp}",
                f"--output={cli_tmp_out}",
            ]
            if mapped_pages:
                cmd.append("--pages=" + ",".join(str(int(p)) for p in mapped_pages))
            if safe_part_name:
                cmd.append(f"--part-name={safe_part_name}")
            rc, tail = _run_cancellable_cmd(cmd, timeout_seconds=timeout_seconds, cancel_event=cancel_event)
            if rc != 0 or not cli_tmp_out.is_file():
                raise RuntimeError(f"External OMR CLI exited with code {rc}: {tail}")
            raw_bytes = cli_tmp_out.read_bytes()
            xml_bytes = _validate_and_write_musicxml_atomic(raw_bytes, final_xml)
        repairs = [f"Transcribed via external CLI provider ({Path(provider['command']).name})"]

    rep = validate_musicxml(xml_bytes)

    return {
        "engine": engine_label,
        "input": str(inp),
        "musicxml_path": str(final_xml),
        "pages_processed": len(prep["rendered_pages"]),
        "rendered_pages": prep["rendered_pages"],
        "skipped_pages": prep["skipped_pages"],
        "repairs_applied": repairs,
        "confidence": confidence,
        "measure_confidence": measure_confidence,
        "entitlement": entitlement,
        "validation": rep.to_dict(),
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    }
