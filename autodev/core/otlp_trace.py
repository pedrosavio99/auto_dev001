"""MÓDULO REAPROVEITÁVEL DE OBSERVABILIDADE (OTLP/HTTP em biblioteca padrão do Python, zero dependências externas).

Copiável direto para `dilis-os`, `harness-pessoal`, `2brain` ou `deep-modules` sem arrastar nada do projeto hospedeiro.

Contrato
  Entrada:
    - `build_span(...)`: nome, trace_id (32 hex), span_id (16 hex), start_ns, end_ns, attrs opcional, status ("ok"|"error"), parent_id opcional.
    - `build_otlp_payload(service_name, spans)`: nome do serviço e lista de spans gerados por `build_span`.
    - `emit_spans(endpoint, service_name, spans, *, headers=None, timeout=2.0, post_fn=None)`: envia via HTTP POST OTLP/JSON (ex: OpenObserve, Arize Phoenix, SigNoz).
  Saída: dicionários OTLP válidos (`build_span`, `build_otlp_payload`) e `bool` indicando sucesso no envio (`emit_spans`).
  Não faz: guardar estado global, ler relógio escondido, instalar pacotes externos ou derrubar o projeto se o coletor estiver fora do ar.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any, Callable, Dict, List, Optional


def _attr_value(val: Any) -> Dict[str, Any]:
    if isinstance(val, bool):
        return {"boolValue": val}
    if isinstance(val, int):
        return {"intValue": str(val)}
    if isinstance(val, float):
        return {"doubleValue": val}
    return {"stringValue": str(val)}


def build_span(
    name: str,
    trace_id: str,
    span_id: str,
    start_ns: int,
    end_ns: int,
    *,
    attrs: Optional[Dict[str, Any]] = None,
    status: str = "ok",
    parent_id: str = "",
) -> Dict[str, Any]:
    """Núcleo puro: monta um span no padrão OTLP/JSON sem rede nem relógio oculto."""
    span: Dict[str, Any] = {
        "traceId": str(trace_id),
        "spanId": str(span_id),
        "name": str(name),
        "kind": 1,
        "startTimeUnixNano": str(int(start_ns)),
        "endTimeUnixNano": str(max(int(start_ns), int(end_ns))),
        "attributes": [{"key": str(k), "value": _attr_value(v)} for k, v in (attrs or {}).items()],
        "status": {"code": 2 if status == "error" else 1},
    }
    if parent_id:
        span["parentSpanId"] = str(parent_id)
    return span


def build_otlp_payload(service_name: str, spans: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Núcleo puro: empacota spans no envelope `resourceSpans` aceito por coletores OTLP."""
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": str(service_name)}}]},
                "scopeSpans": [{"scope": {"name": str(service_name)}, "spans": list(spans)}],
            }
        ]
    }


def _default_post(url: str, body: bytes, headers: Dict[str, str], timeout: float) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status)


def emit_spans(
    endpoint: str,
    service_name: str,
    spans: List[Dict[str, Any]],
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 2.0,
    post_fn: Optional[Callable[[str, bytes, Dict[str, str], float], int]] = None,
) -> bool:
    """Adaptador fino: envia spans OTLP/JSON sem nunca levantar exceção caso o coletor falhe."""
    url = str(endpoint or "").strip()
    if not url or not spans:
        return False
    payload = json.dumps(build_otlp_payload(service_name, spans), ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    sender = post_fn or _default_post
    try:
        code = sender(url, payload, hdrs, timeout)
        return 200 <= int(code) < 300
    except Exception:
        return False
