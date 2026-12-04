import json
import socket
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from prior.adapters.custom import (
    AdapterSettings,
    ExecutionRecord,
    KeypairRefusal,
    project_execution,
    wrap,
)

WHEN = datetime(2026, 12, 3, 8, 12, 6, tzinfo=timezone.utc)
SECRET = "THIS_IS_SECRET_MATERIAL"


class Case(BaseModel):
    action: str = "buy"
    execution: ExecutionRecord | None = None


class Signer:
    def __init__(self) -> None:
        self.secret_calls = 0
        self.sign_calls = 0

    def secret(self) -> bytes:
        self.secret_calls += 1
        return b"\x11" * 32

    def pubkey(self) -> str:
        return "not-a-real-key"

    def sign_message(self, payload: bytes) -> bytes:
        self.sign_calls += 1
        return payload


class Keypair:
    def secret(self) -> bytes:
        raise AssertionError("private key was read")

    def pubkey(self) -> str:
        raise AssertionError("private key was read")

    def sign_message(self, payload: bytes) -> bytes:
        raise AssertionError("sign was called")


def _filled(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "quote_price": 2.0,
        "fill_price": 2.1,
        "fees_usd": 0.05,
        "tx_sig": "sig-from-caller",
        "qty": 10,
        "at": WHEN,
    }
    body.update(overrides)
    return body


class CustomWrapTests(unittest.TestCase):
    def test_records_quote_fill_slippage_fees_and_sig(self) -> None:
        seen: dict[str, object] = {}

        def swap(**kwargs: object) -> dict[str, object]:
            seen.update(kwargs)
            return _filled()

        case = Case()
        result = wrap(swap, extract=lambda value: value)(
            case=case,
            input_mint="in",
            output_mint="out",
            amount=10,
        )
        self.assertEqual(seen, {"input_mint": "in", "output_mint": "out", "amount": 10})
        self.assertEqual(result["tx_sig"], "sig-from-caller")
        execution = case.execution
        assert execution is not None
        self.assertEqual(execution.status, "filled")
        self.assertEqual(execution.quote_price, 2.0)
        self.assertEqual(execution.fill_price, 2.1)
        self.assertEqual(execution.slippage_pct, 5.0)
        self.assertEqual(execution.fees_usd, 0.05)
        self.assertEqual(execution.tx_sig, "sig-from-caller")
        self.assertEqual(execution.filled_pct, 100)
        self.assertEqual(execution.recorded_by, "adapter:custom")
        self.assertEqual(len(execution.fills), 1)
        self.assertEqual(execution.fills[0].qty, 10)
        self.assertEqual(execution.fills[0].price, 2.1)
        self.assertEqual(execution.fills[0].at, WHEN)
        self.assertTrue(execution.slippage_alert)

    def test_records_onto_a_dict_case(self) -> None:
        case: dict[str, object] = {"action": "buy"}
        wrap(lambda: _filled(), extract=lambda value: value)(case=case)
        execution = case["execution"]
        assert isinstance(execution, dict)
        self.assertEqual(execution["status"], "filled")
        self.assertEqual(execution["tx_sig"], "sig-from-caller")
        self.assertEqual(execution["fees_usd"], 0.05)
        self.assertEqual(execution["fills"][0]["qty"], 10)

    def test_keeps_explicit_slippage(self) -> None:
        case = Case()
        wrap(lambda: _filled(slippage_pct=0.4), extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.slippage_pct, 0.4)
        self.assertFalse(case.execution.slippage_alert)

    def test_sell_slippage_is_positive_when_the_fill_is_worse(self) -> None:
        case = Case(action="sell")
        wrap(lambda: _filled(quote_price=2.0, fill_price=1.8), extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.slippage_pct, 10.0)
        self.assertTrue(case.execution.slippage_alert)

    def test_better_buy_does_not_alert(self) -> None:
        case = Case(action="buy")
        wrap(lambda: _filled(quote_price=2.0, fill_price=1.8), extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.slippage_pct, -10.0)
        self.assertFalse(case.execution.slippage_alert)

    def test_threshold_is_exclusive(self) -> None:
        case = Case()
        settings = AdapterSettings(slippage_alert_pct=5)
        wrap(lambda: _filled(), extract=lambda value: value, settings=settings)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.slippage_pct, 5.0)
        self.assertFalse(case.execution.slippage_alert)

    def test_zero_quote_does_not_divide(self) -> None:
        case = Case()
        wrap(lambda: _filled(quote_price=0, fill_price=1), extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertIsNone(case.execution.slippage_pct)
        self.assertFalse(case.execution.slippage_alert)

    def test_record_quotes_off_drops_the_quote_and_keeps_the_fill(self) -> None:
        case = Case()
        settings = AdapterSettings(record_quotes=False)
        wrap(lambda: _filled(), extract=lambda value: value, settings=settings)(case=case)
        assert case.execution is not None
        self.assertIsNone(case.execution.quote_price)
        self.assertEqual(case.execution.fill_price, 2.1)
        self.assertEqual(case.execution.slippage_pct, 5.0)
        self.assertEqual(case.execution.tx_sig, "sig-from-caller")

    def test_failed_call_is_recorded_and_reraised_without_the_message(self) -> None:
        case = Case()

        def swap() -> None:
            raise RuntimeError(f"private_key={SECRET}")

        with self.assertRaises(RuntimeError):
            wrap(swap, extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.status, "failed")
        self.assertEqual(case.execution.filled_pct, 0)
        self.assertEqual(case.execution.recorded_by, "adapter:custom")
        self.assertNotIn(SECRET, case.execution.model_dump_json())

    def test_record_failed_off_leaves_the_case_alone(self) -> None:
        case = Case()
        settings = AdapterSettings(record_failed=False)

        def swap() -> None:
            raise RuntimeError("down")

        with self.assertRaises(RuntimeError):
            wrap(swap, extract=lambda value: value, settings=settings)(case=case)
        self.assertIsNone(case.execution)

    def test_returned_failure_is_recorded_without_raising(self) -> None:
        case = Case()
        result = wrap(
            lambda: {"status": "Failed", "signature": "landed-sig"},
            extract=lambda value: value,
        )(case=case)
        self.assertEqual(result["signature"], "landed-sig")
        assert case.execution is not None
        self.assertEqual(case.execution.status, "failed")
        self.assertEqual(case.execution.tx_sig, "landed-sig")
        self.assertEqual(case.execution.filled_pct, 0)

    def test_returned_failure_is_skipped_when_record_failed_is_off(self) -> None:
        case = Case()
        settings = AdapterSettings(record_failed=False)
        wrap(
            lambda: {"status": "failed", "tx_sig": "sig"},
            extract=lambda value: value,
            settings=settings,
        )(case=case)
        self.assertIsNone(case.execution)

    def test_partial_fill_from_filled_pct(self) -> None:
        case = Case()
        wrap(
            lambda: {"filled_pct": 40, "fill_price": 2.0, "quote_price": 2.0, "tx_sig": "sig"},
            extract=lambda value: value,
        )(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.status, "partial")
        self.assertEqual(case.execution.filled_pct, 40)

    def test_unknown_status_is_not_treated_as_filled(self) -> None:
        case = Case()
        wrap(lambda: {"status": "pending", "tx_sig": "sig"}, extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.status, "not_sent")
        self.assertEqual(case.execution.tx_sig, "sig")

    def test_empty_result_is_not_sent(self) -> None:
        case = Case()
        wrap(lambda: {}, extract=lambda value: value)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.status, "not_sent")
        self.assertIsNone(case.execution.tx_sig)
        self.assertIsNone(case.execution.fees_usd)
        self.assertIsNone(case.execution.quote_price)

    def test_forwards_a_signer_without_reading_or_storing_it(self) -> None:
        signer = Signer()
        seen: dict[str, object] = {}

        def swap(**kwargs: object) -> dict[str, object]:
            seen.update(kwargs)
            return _filled()

        case = Case()
        wrap(swap, extract=lambda value: value)(case=case, signer=signer)
        self.assertIs(seen["signer"], signer)
        self.assertEqual(signer.secret_calls, 0)
        self.assertEqual(signer.sign_calls, 0)
        dumped = case.execution.model_dump_json() if case.execution else ""
        self.assertNotIn("not-a-real-key", dumped)

    def test_refuses_a_keypair_result_and_does_not_store_it(self) -> None:
        case = Case()
        with self.assertRaises(KeypairRefusal) as caught:
            wrap(lambda: Keypair(), extract=lambda value: value)(case=case)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertIsNone(case.execution)

    def test_refuses_a_secret_field_and_does_not_attach_it(self) -> None:
        case = Case()

        def extract(result: dict[str, object]) -> dict[str, object]:
            return {"tx_sig": "sig", "private_key": result["private_key"]}

        with self.assertRaises(KeypairRefusal) as caught:
            wrap(lambda: {"private_key": SECRET}, extract=extract)(case=case)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertIsNone(case.execution)

    def test_records_safe_fields_then_refuses_a_nested_keypair(self) -> None:
        case = Case()

        def swap() -> dict[str, object]:
            return {**_filled(), "signer": Keypair()}

        with self.assertRaises(KeypairRefusal) as caught:
            wrap(swap, extract=lambda value: {k: v for k, v in value.items() if k != "signer"})(case=case)
        self.assertNotIn(SECRET, str(caught.exception))
        assert case.execution is not None
        self.assertEqual(case.execution.tx_sig, "sig-from-caller")
        self.assertEqual(case.execution.fill_price, 2.1)
        self.assertNotIn(SECRET, case.execution.model_dump_json())

    def test_refuses_a_solana_keypair_file_shape(self) -> None:
        case = Case()
        secret_bytes = list(range(64))
        with self.assertRaises(KeypairRefusal):
            wrap(lambda: secret_bytes, extract=lambda value: value)(case=case)
        self.assertIsNone(case.execution)
        dumped = json.dumps(case.model_dump(), default=str)
        self.assertNotIn("63", dumped)

    def test_does_not_open_a_socket(self) -> None:
        original = socket.socket
        create_connection = socket.create_connection

        def boom(*args: object, **kwargs: object) -> None:
            raise AssertionError("network")

        socket.socket = boom  # type: ignore[method-assign, assignment]
        socket.create_connection = boom  # type: ignore[method-assign, assignment]
        try:
            case = Case()
            wrap(lambda: _filled(), extract=lambda value: value)(case=case)
        finally:
            socket.socket = original  # type: ignore[method-assign]
            socket.create_connection = create_connection
        assert case.execution is not None
        self.assertEqual(case.execution.status, "filled")

    def test_source_has_no_network_or_database_client(self) -> None:
        text = Path("prior/adapters/custom.py").read_text()
        for banned in ("sqlite3", "httpx", "requests", "urllib", "socket", "psycopg", "asyncpg", "solders"):
            self.assertNotIn(banned, text)

    def test_settings_reject_a_negative_threshold(self) -> None:
        with self.assertRaises(ValidationError):
            AdapterSettings(slippage_alert_pct=-1)

    def test_case_is_required(self) -> None:
        wrapped = wrap(lambda: _filled(), extract=lambda value: value)
        with self.assertRaises(TypeError):
            wrapped(amount=1)  # type: ignore[call-arg]

    def test_naive_fill_time_is_rejected(self) -> None:
        case = Case()
        naive = datetime(2026, 12, 3, 8, 12, 6)
        with self.assertRaises(ValidationError):
            wrap(lambda: _filled(at=naive), extract=lambda value: value)(case=case)
        self.assertIsNone(case.execution)


class SpineBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        import prior

        self._packages = {name: sys.modules.get(name) for name in ("prior.core", "prior.core.models")}
        self._core_attribute = getattr(prior, "core", None)

    def tearDown(self) -> None:
        for name, module in self._packages.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        import prior

        if self._core_attribute is None:
            if hasattr(prior, "core"):
                delattr(prior, "core")
        else:
            prior.core = self._core_attribute

    def test_uses_core_execution_when_it_imports(self) -> None:
        core = types.ModuleType("prior.core")
        models = types.ModuleType("prior.core.models")

        class Execution(BaseModel):
            model_config = ConfigDict(extra="forbid")
            status: str
            fills: list[dict[str, object]] = []
            filled_pct: float | None = None
            tx_sig: str | None = None
            quote_price: float | None = None
            fill_price: float | None = None
            slippage_pct: float | None = None
            fees_usd: float | None = None
            recorded_by: str

        models.Execution = Execution
        core.models = models
        sys.modules["prior.core"] = core
        sys.modules["prior.core.models"] = models
        import prior

        prior.core = core
        holder: dict[str, object] = {"action": "buy"}
        wrap(lambda: _filled(), extract=lambda value: value)(case=holder)
        self.assertIsInstance(holder["execution"], dict)
        record = ExecutionRecord(
            status="filled",
            recorded_by="adapter:custom",
            tx_sig="sig-from-caller",
        )
        projected = project_execution(record)
        self.assertIsInstance(projected, Execution)
        self.assertEqual(projected.tx_sig, "sig-from-caller")
        self.assertFalse(hasattr(projected, "slippage_alert") and projected.slippage_alert)

    def test_keeps_the_adapter_record_when_core_rejects_the_payload(self) -> None:
        core = types.ModuleType("prior.core")
        models = types.ModuleType("prior.core.models")

        class Execution(BaseModel):
            model_config = ConfigDict(extra="forbid")
            status: str
            required_marker: str

        models.Execution = Execution
        core.models = models
        sys.modules["prior.core"] = core
        sys.modules["prior.core.models"] = models
        import prior

        prior.core = core
        record = ExecutionRecord(status="filled", recorded_by="adapter:custom")
        self.assertIs(project_execution(record), record)


if __name__ == "__main__":
    unittest.main()
