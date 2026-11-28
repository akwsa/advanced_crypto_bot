# Tujuan: AI decision layer berbasis Gemini untuk sinyal STRONG_BUY/STRONG_SELL.
# Caller: signal_pipeline.py, dipanggil setelah final_gate/decision_layer lokal lolos.
# Dependensi: google-generativeai, core.config.Config (GEMINI_API_KEY, GEMINI_MODEL).
# Main Functions: evaluate_strong_signal_with_gemini(signal, pair) -> GeminiDecision.
# Side Effects: HTTP call ke Gemini API (hanya saat STRONG_BUY/STRONG_SELL), logging lokal.
#
# Safety:
# - Hanya dipanggil untuk sinyal STRONG_BUY / STRONG_SELL (hemat quota free tier).
# - Fail-open ke keputusan lokal jika Gemini error/timeout/quota habis — TIDAK PERNAH
#   menghentikan bot hanya karena AI layer gagal.
# - Tidak pernah override DRY RUN; ini hanya lapisan "approve/reject", eksekusi tetap
#   melalui autotrade/trading_engine.py yang sudah ada safety-nya sendiri.
# - Setiap panggilan (prompt, response, keputusan final) dicatat ke logger untuk audit.

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

logger = logging.getLogger("crypto_bot")

ACTIONABLE_FOR_AI = {"STRONG_BUY", "STRONG_SELL"}

# Cache sederhana in-memory: hindari panggil Gemini berulang untuk pair+label
# yang sama dalam window singkat (market tidak banyak berubah dalam beberapa menit).
_AI_DECISION_CACHE: dict[str, tuple[float, "GeminiDecision"]] = {}
AI_DECISION_CACHE_TTL_SECONDS = 180  # 3 menit


@dataclass(frozen=True)
class GeminiDecision:
    approved: bool
    confidence_adjustment: float  # -0.10 .. +0.10, dipakai sebagai modifier opsional
    reasoning: str
    raw_response: Optional[str] = None
    source: str = "gemini"  # "gemini" | "fallback_local" | "cache"
    latency_ms: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "confidence_adjustment": self.confidence_adjustment,
            "reasoning": self.reasoning,
            "source": self.source,
            "latency_ms": self.latency_ms,
        }


def _fallback_decision(reason: str) -> GeminiDecision:
    """Fail-open: approve sinyal lokal apa adanya, tanpa AI, dengan alasan tercatat."""
    return GeminiDecision(
        approved=True,
        confidence_adjustment=0.0,
        reasoning=f"[FALLBACK_LOCAL] {reason}",
        source="fallback_local",
    )


def _build_prompt(signal: dict, pair: str) -> str:
    """Bangun prompt terstruktur berisi konteks sinyal untuk Gemini."""
    recommendation = signal.get("recommendation", "HOLD")
    ml_confidence = signal.get("ml_confidence", 0.0)
    combined_strength = signal.get("combined_strength", 0.0)
    risk_reward = signal.get("risk_reward_ratio", 0.0)
    price = signal.get("price", 0)
    support_1 = signal.get("support_1", 0)
    resistance_1 = signal.get("resistance_1", 0)
    indicators = signal.get("indicators", {}) or {}
    sentiment = signal.get("sentiment", {}) or {}

    return f"""Anda adalah asisten analisa risiko trading crypto. Tugas Anda HANYA memvalidasi
sinyal yang sudah dihasilkan oleh sistem rule-based + ML lokal — Anda TIDAK membuat sinyal baru.

Pair: {pair}
Sinyal yang diajukan: {recommendation}
ML confidence: {ml_confidence:.1%}
Combined strength: {combined_strength:.2f}
Risk/Reward ratio: {risk_reward:.2f}
Harga saat ini: {price}
Support 1: {support_1}
Resistance 1: {resistance_1}
RSI: {indicators.get('rsi', '-')}
MACD: {indicators.get('macd_signal', '-')}
MA Trend: {indicators.get('ma_trend', '-')}
Bollinger Band: {indicators.get('bb', '-')}
Volume: {indicators.get('volume', '-')}
Sentiment berita: {sentiment.get('sentiment', 'NEUTRAL')}

Pertimbangkan apakah sinyal {recommendation} ini masuk akal untuk dieksekusi SEKARANG,
mengingat konteks di atas. Bot berjalan dalam mode simulasi (DRY RUN), jadi fokus Anda
adalah menilai KUALITAS keputusan, bukan menghindari risiko finansial nyata.

Jawab HANYA dalam format JSON valid, tanpa teks lain, dengan schema:
{{
  "approved": true/false,
  "confidence_adjustment": <float antara -0.10 dan 0.10>,
  "reasoning": "<alasan singkat 1-2 kalimat dalam Bahasa Indonesia>"
}}"""


def _parse_gemini_json(text: str) -> dict:
    """Parse respons Gemini jadi dict, toleran terhadap markdown code fence."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
    cleaned = cleaned.strip()
    return json.loads(cleaned)


def _cache_key(pair: str, signal: dict) -> str:
    recommendation = signal.get("recommendation", "HOLD")
    return f"{pair}:{recommendation}"


def evaluate_strong_signal_with_gemini(signal: dict, pair: str) -> GeminiDecision:
    """Evaluasi sinyal STRONG_BUY/STRONG_SELL lewat Gemini sebagai AI decision layer.

    Fail-open: setiap error (API key kosong, network, quota, parse error) akan
    mengembalikan keputusan fallback lokal (approved=True) + alasan tercatat,
    TIDAK PERNAH melempar exception ke caller.
    """
    recommendation = signal.get("recommendation", "HOLD")
    if recommendation not in ACTIONABLE_FOR_AI:
        return _fallback_decision(f"recommendation={recommendation} bukan STRONG_BUY/STRONG_SELL, skip AI layer")

    cache_key = _cache_key(pair, signal)
    cached = _AI_DECISION_CACHE.get(cache_key)
    if cached:
        cached_at, cached_decision = cached
        if time.time() - cached_at < AI_DECISION_CACHE_TTL_SECONDS:
            logger.info(f"🤖 [GEMINI_CACHE] {pair}: pakai keputusan cache ({cached_decision.reasoning[:60]})")
            return GeminiDecision(
                approved=cached_decision.approved,
                confidence_adjustment=cached_decision.confidence_adjustment,
                reasoning=cached_decision.reasoning,
                source="cache",
                latency_ms=0.0,
            )

    try:
        from core.config import Config
    except Exception as e:
        return _fallback_decision(f"gagal import Config: {e}")

    api_key = getattr(Config, "GEMINI_API_KEY", None) or os.getenv("GEMINI_API_KEY")
    if not api_key:
        return _fallback_decision("GEMINI_API_KEY tidak diset, skip AI validation")

    model_name = getattr(Config, "GEMINI_MODEL", None) or os.getenv("GEMINI_MODEL", "gemini-flash-latest")

    try:
        import google.generativeai as genai
    except ImportError as e:
        return _fallback_decision(f"library google-generativeai tidak tersedia: {e}")

    prompt = _build_prompt(signal, pair)
    start = time.monotonic()
    try:
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel(model_name)
        response = model.generate_content(
            prompt,
            generation_config={"temperature": 0.2, "max_output_tokens": 300},
        )
        latency_ms = (time.monotonic() - start) * 1000
        raw_text = response.text or ""

        logger.info(
            f"🤖 [GEMINI_CALL] {pair} {recommendation} | model={model_name} | "
            f"latency={latency_ms:.0f}ms | raw={raw_text[:200]!r}"
        )

        parsed = _parse_gemini_json(raw_text)
        approved = bool(parsed.get("approved", True))
        confidence_adjustment = float(parsed.get("confidence_adjustment", 0.0) or 0.0)
        confidence_adjustment = max(-0.10, min(0.10, confidence_adjustment))
        reasoning = str(parsed.get("reasoning", "")).strip() or "Tidak ada alasan dari Gemini"

        decision = GeminiDecision(
            approved=approved,
            confidence_adjustment=confidence_adjustment,
            reasoning=reasoning,
            raw_response=raw_text,
            source="gemini",
            latency_ms=latency_ms,
        )

        logger.info(
            f"🤖 [GEMINI_DECISION] {pair} {recommendation} | approved={approved} | "
            f"adj={confidence_adjustment:+.2f} | reason={reasoning}"
        )

        _AI_DECISION_CACHE[cache_key] = (time.time(), decision)
        return decision

    except Exception as e:
        latency_ms = (time.monotonic() - start) * 1000
        logger.warning(
            f"⚠️ [GEMINI_ERROR] {pair} {recommendation} | gagal panggil Gemini ({e}) | "
            f"fallback ke keputusan lokal (fail-open)"
        )
        return _fallback_decision(f"Gemini API error: {e}")


def audit_log_decision(pair: str, signal: dict, decision: GeminiDecision) -> dict:
    """Bentuk payload audit lengkap untuk disimpan/di-log terpisah jika diperlukan."""
    payload = {
        "timestamp": datetime.now().isoformat(),
        "pair": pair,
        "recommendation": signal.get("recommendation"),
        "ml_confidence": signal.get("ml_confidence"),
        "combined_strength": signal.get("combined_strength"),
        "decision": decision.to_dict(),
    }
    logger.info(f"📋 [AI_AUDIT] {json.dumps(payload, ensure_ascii=False)}")
    return payload
