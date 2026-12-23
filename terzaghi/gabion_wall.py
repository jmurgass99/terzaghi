# -*- coding: utf-8 -*-
"""
Muro de gaviones (gravedad) — diseno por estados limite ultimos (EN 1997-1).

Verifica un muro de gaviones escalonado (capas de ancho creciente hacia la base)
frente a tres comprobaciones externas ULS, con el terreno de cimentacion en
condicion drenada o no drenada y los factores parciales STR/GEO del Anexo A:

  ULS-1  Capacidad portante : V_d <= R_d (Anexo D con B' = B - 2e e inclinacion)
  ULS-2  Deslizamiento      : H_d <= R_d (6.5.3)
  ULS-3  Vuelco             : M_vuelco <= M_estabilizador

Hipotesis:
  - Trasdos DRENADO. No se calcula empuje de agua: con nivel freatico en el
    relleno este modulo no sirve. ``drained`` solo se refiere al terreno de apoyo.
  - El mismo ``GabionSoil`` es relleno y cimiento.
  - Ka de Rankine con el empuje inclinado delta = delta_ratio * phi_d.
  - El vuelco usa los factores del enfoque elegido y el peso favorable con 1,0.
    El estado limite EQU (Tabla A.1) no esta implementado.

Referencias: EN 1997-1 (Eurocodigo 7) 6.5 y Anexos A y D; geometria y pesos del
ejemplo de Mohammad Hanif "Design of Gabion Retaining Structure".
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Literal

from ._foundation.bearing_capacity import bearing_capacity_factors, inclination_factors

# Factores parciales EN 1997-1 Anexo A (STR/GEO) por enfoque de diseno:
#   DA1a = A1+M1+R1,  DA1b = A2+M2+R1,  DA2 = A1+M1+R2.
# El peso favorable lleva 1,0 en todos. gRb es gamma_R;v y gRh es gamma_R;h.
DESIGN_APPROACHES: Dict[str, Dict[str, float]] = {
    "DA1a": {"gG": 1.35, "gQ": 1.50, "gphi": 1.00, "gc": 1.00, "gcu": 1.00, "gRh": 1.00, "gRb": 1.00},
    "DA1b": {"gG": 1.00, "gQ": 1.30, "gphi": 1.25, "gc": 1.25, "gcu": 1.40, "gRh": 1.00, "gRb": 1.00},
    "DA2":  {"gG": 1.35, "gQ": 1.50, "gphi": 1.00, "gc": 1.00, "gcu": 1.00, "gRh": 1.10, "gRb": 1.40},
}


@dataclass(frozen=True)
class GabionLayer:
    width_m: float          # ancho de la capa (crece hacia la base)
    height_m: float = 1.0


@dataclass(frozen=True)
class GabionSoil:
    gamma_s: float = 19.0       # peso especifico del relleno retenido (kN/m3)
    phi_deg: float = 34.0       # angulo de friccion (drenado)
    c_kPa: float = 0.0          # cohesion efectiva
    cu_kPa: float = 100.0       # resistencia no drenada
    surcharge_kPa: float = 20.0  # sobrecarga en superficie


@dataclass
class GabionCheck:
    name: str
    E_d: float
    R_d: float
    FS: float
    ok: bool
    units: str = ""


def Ka_rankine(phi_deg: float) -> float:
    """Coeficiente de empuje activo de Rankine: (1-sin) / (1+sin).

    Equivale a tan^2(45 - phi/2). EC7 §9, relleno horizontal sin friccion muro.
    """
    s = math.sin(math.radians(phi_deg))
    return (1.0 - s) / (1.0 + s)


def Kp_rankine(phi_deg: float) -> float:
    """Coeficiente de empuje pasivo de Rankine: (1+sin) / (1-sin).

    Equivale a tan^2(45 + phi/2) y es el reciproco exacto de ``Ka_rankine``
    (Ka * Kp = 1). EC7 §9, relleno horizontal sin friccion muro.
    """
    s = math.sin(math.radians(phi_deg))
    return (1.0 + s) / (1.0 - s)


@dataclass
class GabionWall:
    layers: List[GabionLayer]
    soil: GabionSoil = field(default_factory=GabionSoil)
    gamma_gab: float = 23.0          # peso especifico del gavion relleno (kN/m3)
    design_approach: Literal["DA1a", "DA1b", "DA2"] = "DA1a"
    drained: bool = False            # cimiento: False = no drenado (cu); True = drenado (c', phi')
    delta_ratio: float = 1.0         # delta/phi_d en el trasdos rugoso de gavion
    toe_overburden_kPa: float = 0.0  # q' permanente en la puntera (0 = apoyado en superficie)

    # --- geometria ---
    @property
    def H(self) -> float:
        return sum(l.height_m for l in self.layers)

    @property
    def B(self) -> float:
        return max(l.width_m for l in self.layers)

    @property
    def gf(self) -> Dict[str, float]:
        return DESIGN_APPROACHES[self.design_approach]

    # --- acciones ---
    @property
    def phi_d(self) -> float:
        """phi' de diseno [rad]: tan(phi_d) = tan(phi_k) / gamma_phi."""
        return math.atan(math.tan(math.radians(self.soil.phi_deg)) / self.gf["gphi"])

    def _thrust_components(self, h: float, phi_deg: float) -> tuple[float, float]:
        """Empuje activo a la profundidad h: (terreno, sobrecarga), kN/m sin mayorar."""
        Ka = Ka_rankine(phi_deg)
        return 0.5 * Ka * self.soil.gamma_s * h ** 2, Ka * self.soil.surcharge_kPa * h

    def active_thrust(self) -> float:
        """Empuje activo total S_A (kN/m), caracteristico. Terreno + sobrecarga.

        Trasdos drenado: peso total gamma_s. Hasta la 1.2.0 el modo no drenado
        usaba gamma_s - gamma_w sin sumar el empuje del agua.
        """
        return sum(self._thrust_components(self.H, self.soil.phi_deg))

    def _design_thrust(self, h: float) -> tuple[float, float, float]:
        """(H_d, V_d, M_d) del empuje de diseno; M_d es el momento volcador de H_d.

        El terreno actua a h/3 y la sobrecarga, de ley rectangular, a h/2.
        """
        gf = self.gf
        P_soil, P_q = self._thrust_components(h, math.degrees(self.phi_d))
        P_soil, P_q = gf["gG"] * P_soil, gf["gQ"] * P_q
        delta = self.delta_ratio * self.phi_d
        return (
            (P_soil + P_q) * math.cos(delta),
            (P_soil + P_q) * math.sin(delta),
            (P_soil * h / 3.0 + P_q * h / 2.0) * math.cos(delta),
        )

    def _base_reaction(self, g_weight: float) -> tuple[float, float]:
        """(V_d, B') en la base con el peso del muro multiplicado por g_weight."""
        _, V_thrust, M_over = self._design_thrust(self.H)
        W, M_stab = self.weight_and_moment()
        V = g_weight * W + V_thrust
        e = abs(self.B / 2.0 - (g_weight * M_stab + V_thrust * self.B - M_over) / V)
        return V, max(self.B - 2.0 * e, 0.0)

    def weight_and_moment(self):
        """Peso total Gk (kN/m), momento estabilizador respecto a la puntera y
        brazo medio. Capas alineadas por el trasdos (lado del terreno); la
        puntera esta al frente, a distancia B."""
        W_total = 0.0
        M_stab = 0.0
        for l in self.layers:
            Wi = l.width_m * l.height_m * self.gamma_gab
            arm = self.B - l.width_m / 2.0   # brazo desde la puntera (trasdos alineado)
            W_total += Wi
            M_stab += Wi * arm
        return W_total, M_stab

    # --- ULS-1: capacidad portante ---
    def _bearing_resistance(self, V: float, H: float, Beff: float) -> float:
        """Resistencia caracteristica por metro (kN/m), EN 1997-1 Anexo D, zapata corrida."""
        if Beff <= 0.0:
            return 0.0
        gf, q = self.gf, self.toe_overburden_kPa
        if not self.drained:
            cu_d = self.soil.cu_kPa / gf["gcu"]
            if H > Beff * cu_d:
                return 0.0  # la base desliza antes: i_c no esta definido
            ic = 0.5 * (1.0 + math.sqrt(1.0 - H / (Beff * cu_d)))
            return ((math.pi + 2.0) * cu_d * ic + q) * Beff
        phi_d = math.degrees(self.phi_d)
        c_d = self.soil.c_kPa / gf["gc"]
        Nq, Nc, Ng = bearing_capacity_factors(phi_d)
        iq, ic, ig = inclination_factors(H, V, Beff, c_d, phi_d, m=2.0)
        qf = c_d * Nc * ic + q * Nq * iq + 0.5 * self.soil.gamma_s * Beff * Ng * ig
        return max(qf, 0.0) * Beff

    def bearing_check(self) -> GabionCheck:
        """Pesimo de tratar el peso del muro como favorable (1,0) o desfavorable (gG)."""
        gf = self.gf
        H = self._design_thrust(self.H)[0]
        worst: GabionCheck | None = None
        for g_weight in {1.0, gf["gG"]}:
            V, Beff = self._base_reaction(g_weight)
            R_d = self._bearing_resistance(V, H, Beff) / gf["gRb"]
            FS = R_d / V
            if worst is None or FS < worst.FS:
                worst = GabionCheck("ULS-1 Capacidad portante", V, R_d, FS, FS >= 1.0, "kN/m")
        assert worst is not None
        return worst

    # --- ULS-2: deslizamiento ---
    def sliding_check(self) -> GabionCheck:
        gf = self.gf
        H, _, _ = self._design_thrust(self.H)
        V, Beff = self._base_reaction(1.0)          # peso favorable
        if not self.drained:
            alpha = max(1.16 - self.soil.cu_kPa / 185.0, 0.3)   # factor de adhesion (Hanif)
            R_d = alpha * (self.soil.cu_kPa / gf["gcu"]) * Beff / gf["gRh"]
            # 6.5.3(12): el gavion es permeable y el agua o el aire llegan a la interfaz.
            R_d = min(R_d, 0.4 * V)
        else:
            # 6.5.3(10): la cohesion efectiva se desprecia.
            R_d = V * math.tan(self.phi_d) / gf["gRh"]
        FS = R_d / H if H else float("inf")
        return GabionCheck("ULS-2 Deslizamiento", H, R_d, FS, FS >= 1.0, "kN/m")

    # --- ULS-3: vuelco ---
    def overturning_check(self) -> GabionCheck:
        _, V_thrust, E_d = self._design_thrust(self.H)
        _, M_stab = self.weight_and_moment()
        # Estabilizador: peso favorable (1,0) + componente vertical del empuje (brazo = B).
        R_d = M_stab + V_thrust * self.B
        FS = R_d / E_d if E_d else float("inf")
        return GabionCheck("ULS-3 Vuelco", E_d, R_d, FS, FS >= 1.0, "kN*m/m")

    # --- ULS-6: estabilidad interna por capa (curso a curso) ---
    def internal_stability(self) -> List[GabionCheck]:
        """FS de deslizamiento de cada curso sobre el inferior (de arriba abajo).

        Para cada capa i, el empuje activo acumulado por encima desliza sobre la
        junta; la resistencia es el peso de las capas superiores por friccion del
        gavion. Sigue el metodo del ejemplo (ULS-6a)."""
        checks: List[GabionCheck] = []
        # Altura acumulada desde arriba hasta la base de cada capa.
        h_top = 0.0
        W_above = 0.0
        for i, lay in enumerate(self.layers):
            h_base = h_top + lay.height_m            # profundidad de la junta inferior
            W_above += lay.width_m * lay.height_m * self.gamma_gab
            # Empuje activo sobre el bloque por encima de esta junta.
            H = self._design_thrust(h_base)[0]
            R_d = W_above * math.tan(self.phi_d) / self.gf["gRh"]   # peso favorable
            FS = R_d / H if H else float("inf")
            checks.append(GabionCheck(f"ULS-6 Curso {i + 1} (deslizamiento)", H, R_d, FS, FS >= 1.0, "kN/m"))
            h_top = h_base
        return checks

    # --- ULS-4: estabilidad global (circular) ---
    def global_stability_undrained(self, r_m: float, La_m: float, W_kN: float, d_m: float) -> GabionCheck:
        """FS de estabilidad global, condicion no drenada (momento sobre circulo).

        F = M_R / M_A = (cu · La · r) / (W · d).  Parametros del circulo de falla
        critico (radio r, longitud de arco La, peso del bloque W, brazo d)."""
        cu = self.soil.cu_kPa / self.gf["gcu"]
        M_R = cu * La_m * r_m
        M_A = W_kN * d_m
        FS = M_R / M_A if M_A else float("inf")
        return GabionCheck("ULS-4 Estabilidad global", M_A, M_R, FS, FS >= 1.0, "kN*m/m")

    def verify_all(self) -> List[GabionCheck]:
        """Las tres verificaciones EXTERNAS (ULS-1/2/3)."""
        return [self.bearing_check(), self.sliding_check(), self.overturning_check()]

    def verify_full(self, global_circle: dict | None = None) -> List[GabionCheck]:
        """Externas + internas por capa (+ global si se dan datos del circulo)."""
        out = self.verify_all() + self.internal_stability()
        if global_circle:
            out.append(self.global_stability_undrained(**global_circle))
        return out


__all__ = [
    "GabionLayer", "GabionSoil", "GabionWall", "GabionCheck",
    "Ka_rankine", "Kp_rankine", "DESIGN_APPROACHES",
]
