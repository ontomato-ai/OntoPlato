"""Verify Python model gateway log redaction matches the shared service-logging contract."""

from __future__ import annotations

import io
import json
import logging
import unittest
from pathlib import Path

from redaction import RedactingFormatter, redact_sensitive_text

FIXTURES_PATH = Path(__file__).resolve().parents[2] / "contracts" / "src" / "service-logging-fixtures.json"


class GatewayRedactionTest(unittest.TestCase):
    def test_shared_redaction_fixtures(self) -> None:
        fixtures = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
        for example in fixtures["redaction"]:
            with self.subTest(name=example["name"]):
                self.assertEqual(redact_sensitive_text(example["input"]), example["expected"])

    def test_formatter_redacts_debug_headers_and_tracebacks_while_preserving_non_sensitive_headers(self) -> None:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(RedactingFormatter("gateway %(levelname)s %(message)s"))
        logger = logging.getLogger("gateway.redaction.test")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        logger.handlers = [handler]
        try:
            logger.debug(
                "send_request_headers.started headers=[(b'host', b'api.example.com'), "
                "(b'authorization', b'Bearer lease-secret'), (b'x-api-key', b'provider-key-secret'), "
                "(b'x-ontomato-query-service-token', b'svc-secret'), (b'x-ontomato-share', b'share-secret'), "
                "(b'x-correlation-id', b'corr-py-1')]"
            )
            try:
                raise RuntimeError("Upstream rejected Authorization: Bearer traceback-secret and Cookie: sid=cookie-secret")
            except RuntimeError:
                logger.exception("model call failed")
        finally:
            logger.handlers = []

        output = stream.getvalue()
        for secret in ("lease-secret", "provider-key-secret", "svc-secret", "share-secret", "traceback-secret", "cookie-secret"):
            self.assertNotIn(secret, output)
        self.assertIn("b'host', b'api.example.com'", output)
        self.assertIn("b'x-correlation-id', b'corr-py-1'", output)
        self.assertIn("(b'authorization', b'[REDACTED]')", output)
        self.assertIn("(b'x-api-key', b'[REDACTED]')", output)
        self.assertIn("(b'x-ontomato-query-service-token', b'[REDACTED]')", output)
        self.assertIn("(b'x-ontomato-share', b'[REDACTED]')", output)
        self.assertIn("Authorization: [REDACTED]", output)
        self.assertIn("Cookie: [REDACTED]", output)


if __name__ == "__main__":
    unittest.main()
