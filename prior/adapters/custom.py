"""Generic adapter wrapper.

``wrap`` calls the developer's function and writes an execution onto the case.
It records quote, fill, slippage, fees, and transaction signature when the
function returns them. It does not sign, does not read a private key, and does
not open a network connection.

The spine owns ``prior.core.models.Execution``. This module does not import it
at load time. When that model is importable, the execution written onto an
object case is an instance of it. Until then, the case gets ``ExecutionRecord``,
which matches the spec's execution object.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ExecutionStatus = Literal["filled", "failed", "partial", "not_sent"]

_SELL_ACTIONS = frozenset({"sell", "bet_no", "open_short", "close"})
_SECRET_NAMES = frozenset(
    {
        "secret",
        "secretkey",
        "privatekey",
        "seed",
        "seedphrase",
        "mnemonic",
        "bs58privatekey",
        "privatekeybytes",
        "secretkeybytes",
        "keypair",
        "walletsecret",
    }
)
_STATUS_ALIASES = {
    "filled": "filled",
    "success": "filled",
    "ok": "filled",
    "failed": "failed",
    "error": "failed",
    "partial": "partial",
    "not_sent": "not_sent",
    "notsent": "not_sent",
}
_READ_NAMES = (
    "quote_price",
    "fill_price",
    "slippage_pct",
    "fees_usd",
    "fee_usd",
    "feesUsd",
    "tx_sig",
    "txSig",
    "signature",
    "status",
    "filled_pct",
    "filledPct",
    "fills",
    "qty",
    "at",
    "code",
    "error",
    "swapMode",
    "inAmount",
    "outAmount",
    "priceImpact",
    "priceImpactPct",
    "inUsdValue",
    "outUsdValue",
    "swapUsdValue",
    "feeBps",
    "outputDecimals",
    "outDecimals",
    "inputAmountResult",
    "outputAmountResult",
    "totalInputAmount",
    "totalOutputAmount",
    "quote",
    "order",
    "execute",
    "execution",
    "platformFee",
    "action",
)


class KeypairRefusal(Exception):
    """Raised when a value looks like a keypair or private key.

    The message is fixed. The refused object is not stored on the exception,
    so a handler that logs ``str(exc)`` cannot pick up key material.
    """

    def __init__(self) -> None:
        super().__init__("refusing to store an object that looks like a keypair")


class AdapterSettings(BaseModel):
    """Per-agent adapter settings from spec section 10."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_quotes: bool = True
    record_failed: bool = True
    slippage_alert_pct: float = 2.0

    @field_validator("slippage_alert_pct")
    @classmethod
    def _threshold(cls, value: float) -> float:
        if isinstance(value, bool) or not math.isfinite(value) or value < 0:
            raise ValueError("slippage_alert_pct must be a finite number >= 0")
        return value


class Fill(BaseModel):
    """One fill. ``at`` is timezone-aware. Prices are the caller's, never invented."""

    model_config = ConfigDict(extra="forbid")

    qty: float
    price: float
    at: datetime

    @field_validator("qty", "price")
    @classmethod
    def _non_negative(cls, value: float) -> float:
        if isinstance(value, bool) or not math.isfinite(value) or value < 0:
            raise ValueError("qty and price must be finite and >= 0")
        return value

    @field_validator("at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("at must be timezone-aware")
        return value


class ExecutionRecord(BaseModel):
    """Spec execution object, plus the adapter's slippage alert flag.

    ``slippage_alert`` is true when ``slippage_pct`` is above
    ``AdapterSettings.slippage_alert_pct``. It is dropped if the spine's
    Execution model rejects it.
    """

    model_config = ConfigDict(extra="forbid")

    status: ExecutionStatus
    fills: list[Fill] = Field(default_factory=list)
    filled_pct: float | None = None
    tx_sig: str | None = None
    quote_price: float | None = None
    fill_price: float | None = None
    slippage_pct: float | None = None
    fees_usd: float | None = None
    recorded_by: str
    slippage_alert: bool = False

    @field_validator("filled_pct")
    @classmethod
    def _pct(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not math.isfinite(value) or value < 0 or value > 100:
            raise ValueError("filled_pct must be between 0 and 100")
        return value

    @field_validator("recorded_by")
    @classmethod
    def _recorder(cls, value: str) -> str:
        if not value.strip() or any(ch.isspace() for ch in value):
            raise ValueError("recorded_by must be a non-empty token")
        return value


def wrap(
    fn: Callable[..., Any],
    *,
    extract: Callable[[Any], Mapping[str, Any]],
    settings: AdapterSettings | None = None,
    recorded_by: str = "adapter:custom",
) -> Callable[..., Any]:
    """Call ``fn`` and record its execution onto ``case``.

    ``case`` is keyword-only and is not forwarded. ``extract(result)`` returns
    the execution fields the developer wants stored. A failed call is recorded
    as ``status="failed"`` when ``record_failed`` is on, then the original
    exception propagates. The exception text is not copied onto the case.

    A return value that looks like a keypair or private key is never written
    onto the case. ``KeypairRefusal`` is raised instead. Safe scalar fields
    already extracted from a larger result are kept; the key is not.
    """

    if not callable(fn):
        raise TypeError("fn must be callable")
    if not callable(extract):
        raise TypeError("extract must be callable")
    resolved = settings if settings is not None else AdapterSettings()
    if not isinstance(resolved, AdapterSettings):
        raise TypeError("settings must be AdapterSettings")
    recorder = recorded_by.strip()
    if not recorder or any(ch.isspace() for ch in recorder):
        raise TypeError("recorded_by must be a non-empty token")

    @functools.wraps(fn)
    def wrapped(*args: Any, case: Any, **kwargs: Any) -> Any:
        if case is None:
            raise TypeError("case is required")
        try:
            result = fn(*args, **kwargs)
        except Exception:
            if resolved.record_failed:
                try:
                    _attach(case, _failed_execution(recorder))
                except Exception:
                    pass
            raise
        if _is_keypair_object(result):
            raise KeypairRefusal()
        extracted = extract(result)
        if not isinstance(extracted, Mapping):
            raise TypeError("extract must return a mapping")
        if contains_keypair(extracted):
            raise KeypairRefusal()
        execution = _execution_from(
            extracted,
            case=case,
            settings=resolved,
            recorded_by=recorder,
        )
        if execution.status == "failed" and not resolved.record_failed:
            if contains_keypair(result):
                raise KeypairRefusal()
            return result
        _attach(case, execution)
        if contains_keypair(result):
            raise KeypairRefusal()
        return result

    return wrapped


def project_execution(record: ExecutionRecord) -> Any:
    """Use the spine Execution model when it imports, else the adapter record.

    Import errors mean the spine is not on this checkout yet. A model that
    rejects the payload is left unused; the adapter record still matches the spec.
    """

    try:
        from prior.core import models as core_models
    except ImportError:
        return record
    execution_type = getattr(core_models, "Execution", None)
    if not isinstance(execution_type, type):
        return record
    payload = record.model_dump(mode="json", exclude={"slippage_alert"})
    try:
        return execution_type.model_validate(payload)
    except Exception:
        return record


def contains_keypair(obj: Any, seen: set[int] | None = None, depth: int = 0) -> bool:
    """True when ``obj`` is, or contains, something that looks like a keypair.

    Detection uses type name, attribute names, mapping keys, and the Solana
    keypair-file shape (a list of 32 or 64 byte-sized ints). It does not call
    ``secret``, ``sign``, or ``pubkey``.
    """

    if obj is None or isinstance(obj, (str, int, float, bool)):
        return False
    if depth > 12:
        return False
    if _is_keypair_object(obj):
        return True
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return False
    seen = set() if seen is None else seen
    marker = id(obj)
    if marker in seen:
        return False
    seen.add(marker)
    if isinstance(obj, Mapping):
        for key in obj:
            if _is_secret_name(key):
                return True
        for key in obj:
            if _is_secret_name(key):
                continue
            if contains_keypair(obj[key], seen, depth + 1):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        return any(contains_keypair(item, seen, depth + 1) for item in obj)
    fields = getattr(type(obj), "model_fields", None)
    if isinstance(fields, Mapping) and any(_is_secret_name(name) for name in fields):
        return True
    raw = getattr(obj, "__dict__", None)
    if isinstance(raw, dict):
        return contains_keypair(raw, seen, depth + 1)
    return False


def read_fields(obj: Any) -> dict[str, Any]:
    """Copy allowlisted fields. Secret-named keys are omitted, not read into the copy."""

    if obj is None or _is_keypair_object(obj):
        return {}
    if isinstance(obj, Mapping):
        copied: dict[str, Any] = {}
        for key in obj:
            if _is_secret_name(key):
                continue
            if key in _READ_NAMES or key in ("quote", "order", "execute", "execution"):
                copied[key] = obj[key]
        return copied
    out: dict[str, Any] = {}
    declared = _declared_names(obj)
    for name in _READ_NAMES:
        if name not in declared:
            continue
        value = getattr(obj, name)
        if _is_keypair_object(value):
            continue
        out[name] = value
    return out


def _execution_from(
    fields: Mapping[str, Any],
    *,
    case: Any,
    settings: AdapterSettings,
    recorded_by: str,
) -> ExecutionRecord:
    quote = _number(fields.get("quote_price"))
    fill = _number(fields.get("fill_price"))
    slippage = _number(fields.get("slippage_pct"))
    if slippage is None and quote is not None and fill is not None:
        slippage = _price_slippage(quote, fill, _action(case))
    if not settings.record_quotes:
        quote = None
    status, status_explicit = _status(fields)
    filled_pct = _number(_first(fields, "filled_pct", "filledPct"))
    if not status_explicit and filled_pct is not None and status == "filled" and 0 < filled_pct < 100:
        status = "partial"
    if filled_pct is None:
        if status == "filled":
            filled_pct = 100.0
        elif status == "failed":
            filled_pct = 0.0
    fees = _number(_first(fields, "fees_usd", "fee_usd", "feesUsd"))
    alert = slippage is not None and slippage > settings.slippage_alert_pct
    return ExecutionRecord(
        status=status,
        fills=_fills(fields, fill_price=fill),
        filled_pct=filled_pct,
        tx_sig=_signature(fields),
        quote_price=quote,
        fill_price=fill,
        slippage_pct=slippage,
        fees_usd=fees,
        recorded_by=recorded_by,
        slippage_alert=alert,
    )


def _failed_execution(recorded_by: str) -> ExecutionRecord:
    return ExecutionRecord(status="failed", filled_pct=0, recorded_by=recorded_by)


def _attach(case: Any, record: ExecutionRecord) -> None:
    projected = project_execution(record)
    if isinstance(case, dict):
        body = projected.model_dump(mode="json") if hasattr(projected, "model_dump") else projected
        case["execution"] = body
        return
    try:
        setattr(case, "execution", projected)
    except Exception:
        body = record.model_dump(mode="json")
        setattr(case, "execution", body)


def _fills(fields: Mapping[str, Any], *, fill_price: float | None) -> list[Fill]:
    raw = fields.get("fills")
    if isinstance(raw, (list, tuple)) and raw:
        return [_fill(item) for item in raw]
    qty = _number(fields.get("qty"))
    if fill_price is None or qty is None:
        return []
    when = _when(fields.get("at"))
    if when is None:
        return []
    return [Fill(qty=qty, price=fill_price, at=when)]


def _fill(item: Any) -> Fill:
    if isinstance(item, Mapping):
        known = {key: item[key] for key in ("qty", "price", "at") if key in item}
        return Fill.model_validate(known)
    return Fill.model_validate(item)


def _when(value: Any) -> datetime | None:
    """The fill time the caller supplied, or None. A missing time invents nothing."""

    if isinstance(value, datetime):
        return value
    return _parse_time(value)


def _status(fields: Mapping[str, Any]) -> tuple[ExecutionStatus, bool]:
    raw = fields.get("status")
    explicit = isinstance(raw, str) and bool(raw.strip())
    mapped: ExecutionStatus | None = None
    if explicit:
        key = str(raw).strip().lower().replace(" ", "_").replace("-", "_")
        alias = _STATUS_ALIASES.get(key)
        if alias is None:
            return "not_sent", True
        mapped = alias
    if mapped is None:
        code = fields.get("code")
        if isinstance(code, int) and not isinstance(code, bool) and code != 0:
            mapped = "failed"
        elif isinstance(code, int) and not isinstance(code, bool) and code == 0:
            mapped = "filled"
        elif isinstance(fields.get("error"), str) and fields.get("error"):
            mapped = "failed"
        elif _signature(fields) or _number(fields.get("fill_price")) is not None:
            mapped = "filled"
        else:
            mapped = "not_sent"
    return mapped, explicit


def _price_slippage(quote: float, fill: float, action: str | None) -> float | None:
    quote_d = Decimal(str(quote))
    if quote_d == 0:
        return None
    fill_d = Decimal(str(fill))
    if action in _SELL_ACTIONS:
        raw = (quote_d - fill_d) / quote_d * 100
    else:
        raw = (fill_d - quote_d) / quote_d * 100
    return float(raw)


def _signature(fields: Mapping[str, Any]) -> str | None:
    for key in ("tx_sig", "txSig", "signature"):
        value = fields.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text and not any(ch.isspace() for ch in text):
            return text
    return None


def _action(case: Any) -> str | None:
    if isinstance(case, Mapping):
        value = case.get("action")
    else:
        value = getattr(case, "action", None)
    value = getattr(value, "value", value)
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace(" ", "_").replace("-", "_")
    return text or None


def _first(fields: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in fields and fields[key] is not None:
            return fields[key]
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal, Fraction)):
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return None
    elif isinstance(value, str):
        try:
            number = float(Decimal(value))
        except (InvalidOperation, ValueError):
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return number


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _is_secret_name(key: Any) -> bool:
    return str(key).replace("_", "").replace("-", "").lower() in _SECRET_NAMES


def _is_secret_byte_list(obj: Any) -> bool:
    if not isinstance(obj, (list, tuple)) or len(obj) not in (32, 64):
        return False
    return all(isinstance(item, int) and not isinstance(item, bool) and 0 <= item <= 255 for item in obj)


def _is_keypair_object(obj: Any) -> bool:
    if obj is None or isinstance(obj, (str, int, float, bool, bytes, bytearray, memoryview)):
        return False
    if _is_secret_byte_list(obj):
        return True
    name = type(obj).__name__.lower().replace("_", "")
    if name in {"keypair", "keypairbytes"}:
        return True
    lowered = {item.lower() for item in _declared_names(obj)}
    secretish = lowered & {"secret", "secret_key", "private_key", "_secret"}
    publicish = lowered & {"pubkey", "public_key", "publickey"}
    return bool(secretish and publicish)


def _declared_names(obj: Any) -> set[str]:
    names: set[str] = set()
    raw = getattr(obj, "__dict__", None)
    if isinstance(raw, dict):
        names.update(raw)
    for cls in type(obj).__mro__:
        class_dict = getattr(cls, "__dict__", None)
        if isinstance(class_dict, Mapping):
            names.update(class_dict)
    fields = getattr(type(obj), "model_fields", None)
    if isinstance(fields, Mapping):
        names.update(fields)
    return names
