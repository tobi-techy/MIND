import socket
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from prior.adapters.custom import ExecutionRecord
from prior.adapters.jupiter import AdapterSettings, KeypairRefusal, extract_jupiter, wrap

WHEN = datetime(2026, 12, 3, 8, 12, 6, tzinfo=timezone.utc)
SECRET = "THIS_IS_SECRET_MATERIAL"


class Case:
    def __init__(self, action: str = "buy") -> None:
        self.action = action
        self.execution: ExecutionRecord | None = None


class Keypair:
    def secret(self) -> bytes:
        raise AssertionError("private key was read")

    def pubkey(self) -> str:
        raise AssertionError("private key was read")

    def sign_message(self, payload: bytes) -> bytes:
        raise AssertionError("sign was called")


class JupiterWrapTests(unittest.TestCase):
    def test_records_a_normalized_fill(self) -> None:
        def swap(**kwargs: object) -> dict[str, object]:
            self.assertEqual(kwargs["amount"], 15)
            self.assertNotIn("case", kwargs)
            return {
                "quote_price": 2.0,
                "fill_price": 2.1,
                "fees_usd": 0.05,
                "tx_sig": "caller-sig",
                "qty": 4,
                "at": WHEN,
            }

        case = Case()
        result = wrap(swap)(case=case, amount=15)
        self.assertEqual(result["tx_sig"], "caller-sig")
        execution = case.execution
        assert execution is not None
        self.assertEqual(execution.recorded_by, "adapter:jupiter")
        self.assertEqual(execution.status, "filled")
        self.assertEqual(execution.quote_price, 2.0)
        self.assertEqual(execution.fill_price, 2.1)
        self.assertEqual(execution.slippage_pct, 5.0)
        self.assertEqual(execution.fees_usd, 0.05)
        self.assertEqual(execution.tx_sig, "caller-sig")
        self.assertEqual(execution.fills[0].qty, 4)
        self.assertEqual(execution.fills[0].at, WHEN)
        self.assertTrue(execution.slippage_alert)

    def test_maps_order_and_execute_without_inventing_prices_or_fees(self) -> None:
        def swap() -> dict[str, object]:
            return {
                "quote": {
                    "inAmount": "1000",
                    "outAmount": "4000",
                    "swapMode": "ExactIn",
                    "priceImpactPct": "0.5",
                    "platformFee": {"amount": "10", "feeBps": 5},
                },
                "execute": {
                    "status": "Success",
                    "signature": "exec-sig",
                    "code": 0,
                    "inputAmountResult": "1000",
                    "outputAmountResult": "3900",
                    "totalInputAmount": "1000",
                    "totalOutputAmount": "3900",
                },
            }

        case = Case()
        wrap(swap)(case=case)
        execution = case.execution
        assert execution is not None
        self.assertEqual(execution.status, "filled")
        self.assertEqual(execution.tx_sig, "exec-sig")
        self.assertEqual(execution.filled_pct, 100)
        self.assertEqual(execution.slippage_pct, 2.5)
        self.assertIsNone(execution.quote_price)
        self.assertIsNone(execution.fill_price)
        self.assertIsNone(execution.fees_usd)
        self.assertEqual(execution.fills, [])
        dumped = execution.model_dump_json()
        self.assertNotIn("platformFee", dumped)
        self.assertNotIn("priceImpactPct", dumped)
        self.assertTrue(execution.slippage_alert)

    def test_exact_out_slippage_uses_input_amounts(self) -> None:
        result = extract_jupiter(
            {
                "quote": {"inAmount": "1000", "outAmount": "50", "swapMode": "ExactOut"},
                "execute": {
                    "status": "Success",
                    "signature": "sig",
                    "inputAmountResult": "1100",
                    "outputAmountResult": "50",
                },
            }
        )
        self.assertEqual(result["slippage_pct"], 10.0)

    def test_quote_and_fill_usd_become_entry_prices(self) -> None:
        result = extract_jupiter(
            {
                "quote": {
                    "inAmount": "1000000000",
                    "outAmount": "4000000",
                    "inUsdValue": 8.2,
                    "outUsdValue": 8.0,
                    "swapUsdValue": 8.0,
                    "feeBps": 2,
                    "outputDecimals": 6,
                    "swapMode": "ExactIn",
                },
                "execute": {
                    "status": "Success",
                    "signature": "sig",
                    "code": 0,
                    "totalInputAmount": "1000000000",
                    "totalOutputAmount": "3900000",
                },
            }
        )
        self.assertEqual(result["quote_price"], 2.0)
        self.assertAlmostEqual(result["fill_price"], 8.2 / 3.9)
        self.assertAlmostEqual(result["qty"], 3.9)
        self.assertAlmostEqual(result["fees_usd"], 8.0 * 2 / 10000)
        self.assertEqual(result["slippage_pct"], 2.5)

    def test_usd_without_decimals_does_not_invent_a_price(self) -> None:
        result = extract_jupiter(
            {
                "quote": {
                    "inAmount": "1000",
                    "outAmount": "4000",
                    "outUsdValue": 8.0,
                    "inUsdValue": 8.2,
                },
                "execute": {
                    "status": "Success",
                    "signature": "sig",
                    "totalOutputAmount": "3900",
                    "totalInputAmount": "1000",
                },
            }
        )
        self.assertNotIn("quote_price", result)
        self.assertNotIn("fill_price", result)
        self.assertNotIn("fees_usd", result)

    def test_quote_only_does_not_copy_the_quote_into_the_fill(self) -> None:
        result = extract_jupiter(
            {
                "inAmount": "1000000000",
                "outAmount": "4000000",
                "outUsdValue": 8.0,
                "outputDecimals": 6,
            }
        )
        self.assertEqual(result["quote_price"], 2.0)
        self.assertNotIn("fill_price", result)

    def test_explicit_price_is_not_replaced(self) -> None:
        result = extract_jupiter(
            {
                "quote_price": 1.5,
                "quote": {
                    "outAmount": "4000000",
                    "outUsdValue": 8.0,
                    "outputDecimals": 6,
                },
            }
        )
        self.assertEqual(result["quote_price"], 1.5)

    def test_captured_order_shape_prices_the_output_token(self) -> None:
        # Captured 2026-12-03 from GET /swap/v2/order with no taker. transaction was null.
        # outputDecimals is not on the order; the caller supplies it from the price source.
        captured = {
            "inAmount": "10000000",
            "outAmount": "701449",
            "inUsdValue": 0.7009972310972578,
            "outUsdValue": 0.7008814066478138,
            "swapUsdValue": 0.7008814066478138,
            "feeBps": 2,
            "priceImpact": -0.016522811261695754,
            "priceImpactPct": "-0.00016522811261695755",
            "swapMode": "ExactIn",
            "transaction": None,
            "outputDecimals": 6,
        }
        result = extract_jupiter(captured)
        tokens = Decimal("701449") / Decimal(10) ** 6
        self.assertEqual(result["quote_price"], float(Decimal("0.7008814066478138") / tokens))
        self.assertNotIn("fill_price", result)
        self.assertEqual(result["slippage_pct"], 0.016522811261695754)
        self.assertAlmostEqual(result["fees_usd"], 0.7008814066478138 * 2 / 10000)
        self.assertNotIn("transaction", result)

    def test_price_impact_percentage_points_are_not_rescaled(self) -> None:
        points = extract_jupiter({"priceImpact": -0.1})
        self.assertEqual(points["slippage_pct"], 0.1)
        small = extract_jupiter({"priceImpact": 0.02})
        self.assertEqual(small["slippage_pct"], 0.02)
        absurd = extract_jupiter({"priceImpact": 10001})
        self.assertNotIn("slippage_pct", absurd)

    def test_price_impact_is_scaled_only_inside_the_documented_range(self) -> None:
        in_range = extract_jupiter({"priceImpactPct": "0.02"})
        self.assertEqual(in_range["slippage_pct"], 2.0)
        outside = extract_jupiter({"priceImpactPct": "1.5"})
        self.assertNotIn("slippage_pct", outside)
        zero = extract_jupiter({"priceImpactPct": "0"})
        self.assertEqual(zero["slippage_pct"], 0.0)

    def test_explicit_slippage_beats_amount_math(self) -> None:
        case = Case()
        wrap(
            lambda: {
                "slippage_pct": 0.4,
                "quote_price": 2,
                "fill_price": 3,
                "tx_sig": "sig",
                "quote": {"inAmount": "10", "outAmount": "100"},
                "execute": {"status": "Success", "signature": "sig", "outputAmountResult": "50"},
            }
        )(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.slippage_pct, 0.4)

    def test_failed_execute_is_recorded_with_its_signature(self) -> None:
        case = Case()
        result = wrap(
            lambda: {
                "quote": {"inAmount": "1000", "outAmount": "5000", "swapMode": "ExactIn"},
                "execute": {
                    "status": "Failed",
                    "signature": "failed-sig",
                    "code": 6001,
                    "error": "Slippage tolerance exceeded",
                    "outputAmountResult": "0",
                },
            }
        )(case=case)
        self.assertEqual(result["execute"]["status"], "Failed")
        execution = case.execution
        assert execution is not None
        self.assertEqual(execution.status, "failed")
        self.assertEqual(execution.tx_sig, "failed-sig")
        self.assertEqual(execution.filled_pct, 0)
        self.assertEqual(execution.slippage_pct, 100.0)
        self.assertIsNone(execution.fees_usd)
        self.assertIsNone(execution.quote_price)
        self.assertNotIn("Slippage tolerance exceeded", execution.model_dump_json())

    def test_exception_is_recorded_then_raised(self) -> None:
        case = Case()

        def swap() -> None:
            raise RuntimeError(f"seed={SECRET}")

        with self.assertRaises(RuntimeError):
            wrap(swap)(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.status, "failed")
        self.assertEqual(case.execution.recorded_by, "adapter:jupiter")
        self.assertNotIn(SECRET, case.execution.model_dump_json())

    def test_record_failed_off_skips_the_exception_record(self) -> None:
        case = Case()

        def swap() -> None:
            raise RuntimeError("down")

        with self.assertRaises(RuntimeError):
            wrap(swap, settings=AdapterSettings(record_failed=False))(case=case)
        self.assertIsNone(case.execution)

    def test_refuses_a_keypair_and_never_reads_it(self) -> None:
        case = Case()
        with self.assertRaises(KeypairRefusal) as caught:
            wrap(lambda: Keypair())(case=case)
        self.assertIsNone(case.execution)
        self.assertNotIn(SECRET, str(caught.exception))

    def test_records_the_fill_then_refuses_a_nested_private_key(self) -> None:
        case = Case()

        def swap() -> dict[str, object]:
            return {
                "quote_price": 2.0,
                "fill_price": 2.2,
                "fees_usd": 0.01,
                "signature": "sig",
                "qty": 3,
                "at": WHEN,
                "private_key": SECRET,
            }

        with self.assertRaises(KeypairRefusal) as caught:
            wrap(swap)(case=case)
        self.assertNotIn(SECRET, str(caught.exception))
        execution = case.execution
        assert execution is not None
        self.assertEqual(execution.fill_price, 2.2)
        self.assertEqual(execution.fees_usd, 0.01)
        self.assertEqual(execution.tx_sig, "sig")
        self.assertNotIn(SECRET, execution.model_dump_json())

    def test_forwards_a_signer_kwarg_without_calling_it(self) -> None:
        class Signer:
            def __init__(self) -> None:
                self.calls = 0

            def secret(self) -> bytes:
                self.calls += 1
                return b"\x01" * 64

            def pubkey(self) -> str:
                return "pub"

            def sign_message(self, payload: bytes) -> bytes:
                self.calls += 1
                return payload

        signer = Signer()
        seen: dict[str, object] = {}

        def swap(**kwargs: object) -> dict[str, object]:
            seen.update(kwargs)
            return {"tx_sig": "sig", "quote_price": 1.0, "fill_price": 1.0, "qty": 1, "at": WHEN}

        case = Case()
        wrap(swap)(case=case, signer=signer, input_mint="in", output_mint="out", amount=1)
        self.assertIs(seen["signer"], signer)
        self.assertEqual(signer.calls, 0)
        assert case.execution is not None
        self.assertNotIn("pub", case.execution.model_dump_json())

    def test_does_not_open_a_socket(self) -> None:
        original = socket.socket
        create_connection = socket.create_connection

        def boom(*args: object, **kwargs: object) -> None:
            raise AssertionError("network")

        socket.socket = boom  # type: ignore[method-assign, assignment]
        socket.create_connection = boom  # type: ignore[method-assign, assignment]
        try:
            case = Case()
            wrap(lambda: {"status": "Success", "signature": "sig"})(case=case)
        finally:
            socket.socket = original  # type: ignore[method-assign]
            socket.create_connection = create_connection
        assert case.execution is not None
        self.assertEqual(case.execution.tx_sig, "sig")

    def test_source_has_no_network_or_database_client(self) -> None:
        text = Path("prior/adapters/jupiter.py").read_text()
        for banned in ("sqlite3", "httpx", "requests", "urllib", "socket", "psycopg", "asyncpg", "solders"):
            self.assertNotIn(banned, text)

    def test_object_result_is_read_without_walking_secret_methods(self) -> None:
        class Result:
            signature = "obj-sig"
            status = "Success"
            quote_price = 4.0
            fill_price = 4.0

            def secret(self) -> bytes:
                raise AssertionError("private key was read")

        case = Case()
        wrap(lambda: Result())(case=case)
        assert case.execution is not None
        self.assertEqual(case.execution.tx_sig, "obj-sig")
        self.assertEqual(case.execution.quote_price, 4.0)
        self.assertEqual(case.execution.status, "filled")


if __name__ == "__main__":
    unittest.main()
