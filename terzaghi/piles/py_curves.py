"""
Curvas P-y para pilotes sometidos a carga lateral.

- Matlock (1970) — arcilla blanda saturada
- Reese, Cox & Koop (1974) — arena: resistencia última de cuña y de flujo
  profundo, con la curva tanh de API RP 2A / RP 2GEO

Cada función retorna ``(p_kN_per_m, y_m)`` para usarse como spring no
lineal en SAP/ETABS vía OAPI.
"""
from __future__ import annotations

from math import cos, pi, radians, sin, tan

import numpy as np


def py_matlock_soft_clay(z_m: float, D_m: float, su_kPa: float,
                          gamma_kN_m3: float = 17.0,
                          eps_50: float = 0.02,
                          n_points: int = 50
                          ) -> tuple[np.ndarray, np.ndarray]:
    """Curva P-y de Matlock 1970 (arcilla blanda).

    ``p_ult = min(3 + γ'·z/su + J·z/D, 9) · su · D`` con J=0.5.
    ``y_50 = 2.5·ε_50·D``.
    Tramo cúbico ``p/p_ult = 0.5·(y/y_50)^(1/3)`` hasta ``y=8·y_50`` y luego
    constante ``p = p_ult``.

    Args:
        z_m: profundidad bajo la superficie [m].
        D_m: diámetro del pilote [m].
        su_kPa: resistencia al corte no drenada [kPa].
        gamma_kN_m3: peso específico efectivo del suelo.
        eps_50: deformación al 50% de la resistencia (Matlock 0.02 default).
    """
    J = 0.5
    factor = 3.0 + gamma_kN_m3 * z_m / max(su_kPa, 1e-9) + J * z_m / D_m
    factor = min(factor, 9.0)
    p_ult = factor * su_kPa * D_m  # kN/m

    y_50 = 2.5 * eps_50 * D_m
    y_max = 16.0 * y_50

    y = np.linspace(0.0, y_max, n_points)
    p = np.where(y < 8.0 * y_50,
                 0.5 * p_ult * np.cbrt(y / y_50),
                 p_ult)
    p = np.minimum(p, p_ult)
    return p, y


def reese_sand_ultimate(z_m: float, D_m: float, phi_deg: float,
                        gamma_kN_m3: float) -> float:
    """Resistencia última teórica p_u [kN/m] en arena, Reese, Cox & Koop (1974).

    Menor de la cuña superficial y el flujo profundo, con K0 = 0,4, α = φ/2 y
    β = 45° + φ/2. Equivale a ``min(C1·z + C2·D, C3·D)·γ'·z`` de API RP 2GEO.
    """
    phi = radians(phi_deg)
    alpha = phi / 2.0
    beta = pi / 4.0 + phi / 2.0
    K0 = 0.4
    Ka = tan(pi / 4.0 - phi / 2.0) ** 2
    C1 = (
        K0 * tan(phi) * sin(beta) / (tan(beta - phi) * cos(alpha))
        + tan(beta) ** 2 * tan(alpha) / tan(beta - phi)
        + K0 * tan(beta) * (tan(phi) * sin(beta) - tan(alpha))
    )
    C2 = tan(beta) / tan(beta - phi) - Ka
    C3 = Ka * (tan(beta) ** 8 - 1.0) + K0 * tan(phi) * tan(beta) ** 4
    return min(C1 * z_m + C2 * D_m, C3 * D_m) * gamma_kN_m3 * z_m


def py_reese_sand(z_m: float, D_m: float, phi_deg: float,
                   gamma_kN_m3: float = 18.0,
                   k_pH_kN_m3: float = 25_000.0,
                   n_points: int = 50,
                   cyclic: bool = False,
                   ) -> tuple[np.ndarray, np.ndarray]:
    """Curva P-y de arena: ``p = A·p_u·tanh(k·z·y / (A·p_u))`` (API RP 2A / 2GEO).

    ``p_u`` es la resistencia teórica de Reese, Cox & Koop (1974), ver
    :func:`reese_sand_ultimate`. ``A = max(3 − 0,8·z/D, 0,9)`` en carga estática
    y 0,9 en cíclica. El último punto está al 99,9 % de ``A·p_u``.

    Hasta la 1.2.0 se usaba ``min(Kp² − Ka, Kp)·γ·z·D``, que no es de Reese y
    daba entre 2 y 9 veces menos resistencia.

    Args:
        z_m, D_m: profundidad y diámetro del pilote [m].
        phi_deg: ángulo de fricción interna [°].
        gamma_kN_m3: peso específico efectivo.
        k_pH_kN_m3: módulo inicial k [kN/m³]; depende de la densidad y del
            nivel freático, el valor por defecto no sirve para cualquier arena.
        cyclic: usa el factor A cíclico.
    """
    A = 0.9 if cyclic else max(3.0 - 0.8 * z_m / D_m, 0.9)
    p_ult = max(A * reese_sand_ultimate(z_m, D_m, phi_deg, gamma_kN_m3), 1e-6)
    k_init = k_pH_kN_m3 * max(z_m, 1e-3)
    y = np.linspace(0.0, 4.0 * p_ult / k_init, n_points)
    p = p_ult * np.tanh(k_init * y / p_ult)
    return p, y


__all__ = ["py_matlock_soft_clay", "py_reese_sand", "reese_sand_ultimate"]
