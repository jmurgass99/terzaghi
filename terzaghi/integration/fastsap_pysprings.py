"""Bridge Terzaghi -> FastSAP: wire P-y curves to SAP nonlinear link springs.

Dado un perfil de suelo discretizado en nodos, genera curvas P-y y produce
los datos de spring no-lineales para SAP (link MultiLinearPlastic).

Solo crea las propiedades de link; dibujar los links y asignarlas queda fuera.
La secuencia de llamadas sigue la documentación de CSI (cPropLink), pero NO se
ha ejecutado contra SAP2000.
"""
from __future__ import annotations

import sys
import warnings
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class PySpringNode:
    z_m: float
    D_m: float
    su_kPa: float | None = None
    phi_deg: float | None = None
    gamma_kN_m3: float = 18.0
    k_pH_kN_m3: float = 25_000.0
    # Longitud de pilote que recoge el muelle: p [kN/m] -> F [kN]. Sin ella no se exporta.
    tributary_length_m: float | None = None


@dataclass(frozen=True)
class FastSAPPySpringsConfig:
    nodes: tuple[PySpringNode, ...]
    n_points_curve: int = 12
    epsilon_50: float = 0.01
    code: str | None = None     # DEPRECADO: las curvas son características, no cambia nada
    sand_model: Literal["legacy", "reese_1974"] = "reese_1974"
    link_dofs: tuple[int, ...] = (2,)   # 1..6 = U1, U2, U3, R1, R2, R3 (ejes locales del link)


def build_py_curve(
    node: PySpringNode,
    n: int = 12,
    epsilon_50: float = 0.01,
    sand_model: Literal["legacy", "reese_1974"] = "reese_1974",
) -> list[tuple[float, float]]:
    """Construye una curva P-y con n puntos (Matlock-clay o Reese-sand).

    Para suelos granulares (``su_kPa is None`` y ``phi_deg > 0``):
      - ``sand_model="legacy"``: DEPRECADO. Curva parabólica con Pu = 1.5·γ·z·(φ/30)·D, sin
        referencia conocida y muy por debajo de Reese en profundidad.
      - ``sand_model="reese_1974"`` (por defecto): delega en :func:`terzaghi.piles.py_curves.py_reese_sand`
        (Reese, Cox & Koop 1974).
    """
    pts: list[tuple[float, float]] = []
    if node.su_kPa is None and node.phi_deg is None:
        raise ValueError(
            f"PySpringNode z={node.z_m} m: sin su_kPa ni phi_deg; no se fabrica "
            "una resistencia (antes: arena de 30 grados)"
        )
    if node.su_kPa is None and not (node.phi_deg > 0.0):
        raise ValueError(
            f"PySpringNode z={node.z_m} m: phi_deg = {node.phi_deg} sin su_kPa. Un "
            "suelo sin friccion es cohesivo y le falta su; no es una arena de 30 grados"
        )
    if node.su_kPa is not None and not (node.su_kPa > 0.0):
        raise ValueError(
            f"PySpringNode z={node.z_m} m: su_kPa = {node.su_kPa} no define una "
            "curva de Matlock (hace falta su > 0)"
        )
    if node.su_kPa is not None:
        Pu = min(
            9 * node.su_kPa * node.D_m,
            (3 + node.gamma_kN_m3 * node.z_m / node.su_kPa + 0.5 * node.z_m / node.D_m) * node.su_kPa * node.D_m,
        )
        y50 = 2.5 * epsilon_50 * node.D_m
        for i in range(n):
            yi = (i / (n - 1)) * 8.0 * y50
            ratio = (yi / y50) ** (1.0 / 3.0) if yi > 0 else 0.0
            Pi = 0.5 * Pu * ratio
            pts.append((yi, min(Pi, Pu)))
    elif sand_model == "reese_1974":
        from ..piles.py_curves import py_reese_sand

        p_arr, y_arr = py_reese_sand(
            z_m=node.z_m,
            D_m=node.D_m,
            phi_deg=float(node.phi_deg),
            gamma_kN_m3=node.gamma_kN_m3,
            k_pH_kN_m3=node.k_pH_kN_m3,
            n_points=n,
        )
        pts = [(float(yi), float(pi)) for yi, pi in zip(y_arr, p_arr)]
    else:
        warnings.warn(
            'sand_model="legacy" es una fórmula sin referencia; usa "reese_1974".',
            DeprecationWarning, stacklevel=2,
        )
        Pu = 1.5 * node.gamma_kN_m3 * node.z_m * node.phi_deg / 30.0 * node.D_m
        for i in range(n):
            yi = (i / (n - 1)) * 0.05 * node.D_m
            Pi = Pu * (1 - (1 - yi / (0.05 * node.D_m + 1e-9)) ** 2) if yi > 0 else 0.0
            pts.append((yi, max(Pi, 0)))
    return pts


def _net_array(values: list, kind: str) -> Any:
    """``System.Array`` si pythonnet está cargado: no convierte listas a T[] por sí solo."""
    if "clr" not in sys.modules:
        return values
    import System  # type: ignore

    return System.Array[getattr(System, kind)](values)


def _check(ret: Any, where: str) -> None:
    # pythonnet devuelve (ret, *salidas) cuando hay argumentos por referencia.
    code = ret[0] if isinstance(ret, (tuple, list)) else ret
    if code != 0:
        raise RuntimeError(f"{where} devolvió {code!r}")


def _define_link(
    prop_link: Any, name: str, curve: list[tuple[float, float]], length_m: float, dofs: tuple[int, ...]
) -> None:
    """Crea la propiedad y le asigna la curva simétrica F(D) en cada GDL.

    ``Ke`` solo actúa en los casos lineales; se toma la secante del primer tramo.
    """
    positive = [(y, p * length_m) for y, p in curve if y > 0.0]
    points = [(-y, -f) for y, f in reversed(positive)] + [(0.0, 0.0)] + positive
    active = [i + 1 in dofs for i in range(6)]
    ke = [positive[0][1] / positive[0][0] if a else 0.0 for a in active]
    _check(
        prop_link.SetMultiLinearPlastic(
            name, _net_array(active, "Boolean"), _net_array([False] * 6, "Boolean"),
            _net_array(active, "Boolean"), _net_array(ke, "Double"), _net_array([0.0] * 6, "Double"),
            0.0, 0.0,
        ),
        "SetMultiLinearPlastic",
    )
    for dof in dofs:
        _check(
            prop_link.SetMultiLinearPoints(
                name, dof, len(points), _net_array([f for _, f in points], "Double"),
                _net_array([y for y, _ in points], "Double"),
            ),
            "SetMultiLinearPoints",
        )


def export_to_fastsap(
    cfg: FastSAPPySpringsConfig,
    client: Any = None,
    dry_run: bool = False,
) -> dict:
    """Crea una propiedad de link multilineal por nodo. ``client`` es ``SapModel``, en kN y m."""
    if cfg.code is not None:
        if cfg.code not in {"EU", "AU", "SG", "US", "CO"}:
            raise ValueError(f"code invalido: {cfg.code}")
        warnings.warn(
            "FastSAPPySpringsConfig.code no tiene efecto: las curvas son características.",
            DeprecationWarning, stacklevel=2,
        )
    if not cfg.link_dofs or not set(cfg.link_dofs) <= set(range(1, 7)):
        raise ValueError(f"link_dofs = {cfg.link_dofs}: usa enteros de 1 (U1) a 6 (R3)")
    curves = {
        f"PY_z{n.z_m:.2f}": build_py_curve(
            n, cfg.n_points_curve, cfg.epsilon_50, sand_model=cfg.sand_model
        )
        for n in cfg.nodes
    }
    if len(curves) != len(cfg.nodes):
        raise ValueError("Hay nodos con la misma z (a 1 cm): sus propiedades se pisarían.")
    if dry_run or client is None:
        return {"curves": curves, "applied": len(curves), "dry_run": True}
    lengths = {f"PY_z{n.z_m:.2f}": n.tributary_length_m for n in cfg.nodes}
    missing = [name for name, length in lengths.items() if not length or length <= 0.0]
    if missing:
        raise ValueError(f"Falta tributary_length_m > 0 en {missing}: p va en kN/m y el link pide kN.")
    applied = 0
    failed: dict[str, str] = {}
    for name, pts in curves.items():
        try:
            _define_link(client.PropLink, name, pts, lengths[name], cfg.link_dofs)
            applied += 1
        except Exception as exc:
            failed[name] = str(exc)
    return {"curves": curves, "applied": applied, "failed": failed, "dry_run": False}


__all__ = ["PySpringNode", "FastSAPPySpringsConfig", "build_py_curve", "export_to_fastsap"]
