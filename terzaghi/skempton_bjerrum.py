"""
Asentamiento por consolidación con corrección Skempton-Bjerrum (idea #12).

S_real = mu * S_oed, donde mu depende de A (parámetro de Skempton) y de H/B.
La tabla aproximada anterior daba mu hasta un 21 % por debajo de la solución
elástica con 0 < A < 1, del lado inseguro.

El resultado es característico: ninguna norma cambia el cálculo.
"""
import math
import warnings
from dataclasses import dataclass


@dataclass(frozen=True)
class SkemptonBjerrumInput:
    S_oedometer_mm: float
    A_pore: float             # parámetro Skempton A
    H_over_B: float           # espesor de arcilla / diámetro de la zapata circular
    code: str | None = None   # DEPRECADO: no cambia nada


@dataclass(frozen=True)
class SkemptonResult:
    mu: float
    settlement_corrected_mm: float
    code: str | None


def _mu(A: float, h_over_b: float) -> float:
    """μ = A + α·(1 − A), con α = ∫Δσ3 dz / ∫Δσ1 dz bajo el centro de una carga circular.

    Integrales cerradas de Boussinesq con ν = 0,5 (carga sin drenaje) y ζ = H/radio.
    A < 0 se trata como 0; A > 1 (arcilla sensible) da μ > 1.
    """
    zeta = 2.0 * h_over_b
    if zeta < 1e-4:
        alpha = 1.0
    else:
        r = math.hypot(1.0, zeta)
        # ζ − r escrito como −1/(ζ + r) para no perder cifras con ζ grande
        diff = -1.0 / (zeta + r)
        alpha = 0.5 * (2.0 * diff + 1.0 / r + 1.0) / (diff - 1.0 / r + 2.0)
    A = max(A, 0.0)
    return A + alpha * (1.0 - A)


def skempton_bjerrum(inp: SkemptonBjerrumInput) -> SkemptonResult:
    if inp.S_oedometer_mm < 0:
        raise ValueError("S_oedometer >= 0")
    if inp.code is not None:
        if inp.code.upper() not in ("EU", "EUROCODE", "USA", "ASCE", "NSR", "CO", "AS", "AU", "SG", "SS"):
            raise ValueError(f"Código desconocido: {inp.code}")
        warnings.warn("SkemptonBjerrumInput.code no tiene efecto.", DeprecationWarning, stacklevel=2)
    if inp.H_over_B < 0:
        raise ValueError("H_over_B >= 0")
    mu = _mu(inp.A_pore, inp.H_over_B)
    return SkemptonResult(mu=mu, settlement_corrected_mm=mu * inp.S_oedometer_mm,
                          code=inp.code)


def differential_settlement_ratio(s1_mm: float, s2_mm: float, span_m: float) -> float:
    """Distorsión angular delta/L (rad) entre dos puntos."""
    if span_m <= 0:
        raise ValueError("span_m > 0")
    return abs(s1_mm - s2_mm) / 1000.0 / span_m
