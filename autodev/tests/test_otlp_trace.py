"""Testes do módulo reaproveitável de observabilidade OTLP (`otlp_trace.py`)."""
import json
import unittest


class OtlpTraceTest(unittest.TestCase):
    def test_build_span_is_pure_and_formats_otlp_fields(self):
        from autodev.core.otlp_trace import build_span

        sp = build_span(
            "autodev.T-001.builder",
            "0123456789abcdef0123456789abcdef",
            "0123456789abcdef",
            1_000_000_000,
            2_500_000_000,
            attrs={"task": "T-001", "tokens": 420, "ok": True},
            status="ok",
            parent_id="fedcba9876543210",
        )
        self.assertEqual(sp["name"], "autodev.T-001.builder")
        self.assertEqual(sp["traceId"], "0123456789abcdef0123456789abcdef")
        self.assertEqual(sp["spanId"], "0123456789abcdef")
        self.assertEqual(sp["parentSpanId"], "fedcba9876543210")
        self.assertEqual(sp["startTimeUnixNano"], "1000000000")
        self.assertEqual(sp["endTimeUnixNano"], "2500000000")
        self.assertEqual(sp["status"]["code"], 1)
        keys = {a["key"]: a["value"] for a in sp["attributes"]}
        self.assertEqual(keys["task"], {"stringValue": "T-001"})
        self.assertEqual(keys["tokens"], {"intValue": "420"})
        self.assertEqual(keys["ok"], {"boolValue": True})

    def test_build_otlp_payload_wraps_resource_spans(self):
        from autodev.core.otlp_trace import build_otlp_payload, build_span

        sp = build_span("op", "a" * 32, "b" * 16, 10, 20, status="error")
        self.assertEqual(sp["status"]["code"], 2)
        payload = build_otlp_payload("dilis-os", [sp])
        rs = payload["resourceSpans"][0]
        svc = {a["key"]: a["value"] for a in rs["resource"]["attributes"]}["service.name"]
        self.assertEqual(svc, {"stringValue": "dilis-os"})
        self.assertEqual(len(rs["scopeSpans"][0]["spans"]), 1)

    def test_emit_spans_uses_injected_post_fn_and_never_raises_on_failure(self):
        from autodev.core.otlp_trace import build_span, emit_spans

        seen = {}

        def fake_post(url, body, headers, timeout):
            seen["url"] = url
            seen["body"] = json.loads(body.decode("utf-8"))
            seen["headers"] = headers
            return 200

        sp = build_span("ping", "a" * 32, "b" * 16, 10, 20)
        ok = emit_spans("http://127.0.0.1:5080/api/default/v1/traces", "autodev", [sp], headers={"Authorization": "Basic abc"}, post_fn=fake_post)
        self.assertTrue(ok)
        self.assertEqual(seen["url"], "http://127.0.0.1:5080/api/default/v1/traces")
        self.assertIn("resourceSpans", seen["body"])

        def boom(*_a, **_kw):
            raise ConnectionError("collector offline")

        self.assertFalse(emit_spans("http://127.0.0.1:5080/v1/traces", "autodev", [sp], post_fn=boom))
        self.assertFalse(emit_spans("", "autodev", [sp]))


if __name__ == "__main__":
    unittest.main()
