"""Correcciones de la auditoría del 2026-12-23.

Cada valor de referencia viene de fuera del paquete: tablas de EN 1997-1, una
solución cerrada, un cálculo aparte u otra librería. Todos los tests de este
fichero fallaban en el commit 8e0e856, salvo los dos llamados «control».
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from terzaghi.ags4_plaxis import generate_plaxis_python_script, parse_ags4_text
from terzaghi._foundation.bearing_capacity import inclination_factors as inclination_factors_ec7
from terzaghi.api.app import create_app
from terzaghi.bearing_inclination import inclination_factors
from terzaghi.excavation import ExcavationInput, check_excavation
from terzaghi.gazetas_springs import GazetasInput, evaluate_gazetas
from terzaghi.gabion_wall import DESIGN_APPROACHES, GabionLayer, GabionSoil, GabionWall
from terzaghi.integration.fastsap_pysprings import FastSAPPySpringsConfig, PySpringNode, build_py_curve, export_to_fastsap
from terzaghi.piles import py_reese_sand
from terzaghi.piles.dynamic_py import MonopileDynamicPyInput, calculate_monopile_dynamic_py
from terzaghi.piles.mokwa_duncan import MokwaDuncanInput, analyze
from terzaghi.site_response import SoilLayer1D, propagate_1d
from terzaghi.skempton_bjerrum import SkemptonBjerrumInput, skempton_bjerrum
from terzaghi.tunnels import TunnelWinklerInput, calculate_tunnel_confinement
from terzaghi.unsaturated import VanGenuchtenParams
from terzaghi.wave_propagation_1d import SoilLayer, propagate_sh_wave


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _wall(da: str, drained: bool = True, surcharge: float = 20.0, cu: float = 100.0) -> GabionWall:
    """Muro de 4 m, anchos 1,0/1,5/2,0/2,5 m, relleno φ' = 34°, γ = 19 kN/m³."""
    return GabionWall(
        [GabionLayer(b) for b in (1.0, 1.5, 2.0, 2.5)],
        GabionSoil(surcharge_kPa=surcharge, cu_kPa=cu), design_approach=da, drained=drained,
    )


class TestGaviones:
    def test_factores_parciales_anexo_A(self):
        # EN 1997-1 Tablas A.3 (A1, A2), A.4 (M1, M2) y A.5/A.13 (R1, R2).
        cols = ("gG", "gQ", "gphi", "gc", "gcu", "gRb", "gRh")
        esperado = {
            "DA1a": (1.35, 1.5, 1.0, 1.0, 1.0, 1.0, 1.0),    # A1 + M1 + R1
            "DA1b": (1.0, 1.3, 1.25, 1.25, 1.4, 1.0, 1.0),   # A2 + M2 + R1
            "DA2": (1.35, 1.5, 1.0, 1.0, 1.0, 1.4, 1.1),     # A1 + M1 + R2
        }
        for da, valores in esperado.items():
            assert tuple(DESIGN_APPROACHES[da][c] for c in cols) == valores

    @pytest.mark.parametrize("da, hundimiento, deslizamiento, vuelco", [
        ("DA1a", 2.6154, 1.8797, 3.1217), ("DA1b", 0.7927, 1.3742, 2.7624), ("DA2", 1.8682, 1.7088, 3.1217),
    ])
    def test_drenado_contra_calculo_aparte(self, da, hundimiento, deslizamiento, vuelco):
        # Calculado sin el paquete: Ka = tan²(45 − φd/2), δ = φd, brazos H/3 y H/2,
        # peso favorable 1,0, Anexo D con m = 2 y q' = 0 en la puntera.
        fs = [c.FS for c in _wall(da).verify_all()]
        assert fs == pytest.approx([hundimiento, deslizamiento, vuelco], rel=1e-3)

    def test_la_sobrecarga_del_trasdos_no_mejora_el_hundimiento(self):
        for da in DESIGN_APPROACHES:
            sin, con = (_wall(da, surcharge=q).bearing_check().FS for q in (0.0, 20.0))
            assert con < sin

    def test_empuje_sin_restar_agua_que_no_se_suma(self):
        # Ka(34°) = 0,28271; ½·Ka·19·4² + Ka·20·4 = 42,972 + 22,617 = 65,59 kN/m
        for drained in (True, False):
            assert _wall("DA1a", drained).active_thrust() == pytest.approx(65.59, abs=0.01)

    def test_deslizamiento_no_drenado_limitado_a_04_Vd(self):
        # 6.5.3(12): Rd <= 0,4·Vd. Muro de 5 cursos del ejemplo de Hanif, DA1-1:
        # Hd = (1,35·67,14 + 1,5·28,27)·cos 34° = 110,30; Vd = 230 + 133,05·sin 34° = 304,40
        # FS = 0,4·304,40/110,30 = 1,104
        wall = GabionWall([GabionLayer(b) for b in (1.0, 1.5, 2.0, 2.5, 3.0)], GabionSoil())
        chk = wall.sliding_check()
        assert chk.E_d == pytest.approx(110.30, abs=0.05)
        assert chk.FS == pytest.approx(1.104, abs=0.001)

    def test_control_base_que_desliza_no_tiene_capacidad_portante(self):
        # Hd > B'·cu;d: i_c deja de estar definido.
        assert not _wall("DA1b", drained=False, cu=10.0).bearing_check().ok


class TestArenaReese:
    # A·pu y p(5 mm) de openpile 1.0.3, openpile.utils.py_curves.api_sand, k = 25 MN/m³.
    @pytest.mark.parametrize("phi, z, D, gamma, p_ult, p_5mm", [
        (30.0, 1.0, 0.8, 10.0, 80.901, 73.860),
        (35.0, 3.0, 0.8, 10.0, 314.461, 261.429),
        (40.0, 6.0, 0.8, 10.0, 1687.442, 704.227),
        (35.0, 30.0, 0.8, 10.0, 11619.386, 3625.007),
    ])
    def test_estatica(self, phi, z, D, gamma, p_ult, p_5mm):
        p, y = py_reese_sand(z, D, phi, gamma_kN_m3=gamma, n_points=2000)
        assert p[-1] == pytest.approx(p_ult, rel=1e-3)
        assert np.interp(0.005, y, p) == pytest.approx(p_5mm, rel=1e-3)

    def test_ciclica(self):
        p, _ = py_reese_sand(1.0, 0.8, 35.0, gamma_kN_m3=10.0, cyclic=True)
        assert p[-1] == pytest.approx(51.352, rel=1e-3)

    def test_monopilote_usa_la_misma_resistencia(self):
        r = calculate_monopile_dynamic_py(MonopileDynamicPyInput(
            z_m=3.0, D_m=5.0, Vs_m_per_s=180.0, soil_type="sand", phi_deg=34.0, gamma_kN_m3=17.5,
        ))
        assert r.p_ult_static_kN_m == pytest.approx(3232.512, rel=1e-3)


class TestTunelSinFriccion:
    BASE = dict(R0_m=3.0, P0_kPa=400.0, E_soil_MPa=40.0, nu_soil=0.45)

    def test_radio_plastico_phi_cero(self):
        # Tresca: Rp = R0·exp[(P0 − c)/(2c)] = 3·exp(340/120) = 51,006 m
        r = calculate_tunnel_confinement(TunnelWinklerInput(**self.BASE, c_kPa=60.0, phi_deg=0.0))
        assert r.R_p_at_zero_pressure_m == pytest.approx(51.006, abs=0.001)
        assert r.equilibrium_status == "UNSTABLE_COLLAPSE"

    def test_phi_cero_es_el_limite_de_phi_pequeno(self):
        r0, r1 = (calculate_tunnel_confinement(TunnelWinklerInput(**self.BASE, c_kPa=150.0, phi_deg=f))
                  for f in (0.0, 0.001))
        assert r0.R_p_at_zero_pressure_m == pytest.approx(r1.R_p_at_zero_pressure_m, rel=1e-3)
        assert r0.max_convergence_unsupported_mm == pytest.approx(r1.max_convergence_unsupported_mm, rel=1e-3)

    @pytest.mark.parametrize("phi", [0.0, 30.0])
    def test_sin_cohesion_no_hay_equilibrio_sin_soporte(self, client, phi):
        r = client.post("/api/geo/tunnel-winkler", json={**self.BASE, "c_kPa": 0.0, "phi_deg": phi})
        assert r.status_code == 200
        assert r.json()["R_p_at_zero_pressure_m"] is None
        assert r.json()["max_convergence_unsupported_mm"] is None
        assert r.json()["equilibrium_status"] == "UNSTABLE_COLLAPSE"


    def test_desplazamiento_plastico_publicado(self):
        # Tutorial de RocSupport (Rocscience), caso de Almog et al. (2015), Duncan-Fama
        # con dilatancia 0 y sin soporte: Rp = 16,27 m, u = 222,69 mm, Pcr = 0,15 MPa.
        r = calculate_tunnel_confinement(TunnelWinklerInput(
            R0_m=5.75, P0_kPa=339.0, E_soil_MPa=68.0, nu_soil=0.22, c_kPa=10.0, phi_deg=32.0))
        assert r.R_p_at_zero_pressure_m == pytest.approx(16.27, abs=0.01)
        assert r.max_convergence_unsupported_mm == pytest.approx(222.69, abs=0.01)
        assert r.Pcr_kPa == pytest.approx(150.0, abs=5.0)


AGS = '''"GROUP","LOCA"
"HEADING","LOCA_ID","LOCA_NATE","LOCA_NATN","LOCA_GL","LOCA_FEND"
"DATA","BH-01","100","200","50","20"
"DATA","BH 01","130","200","49","20"

"GROUP","GEOL"
"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC","GEOL_LEG"
"DATA","BH-01","0","5","Firm, brown silty CLAY","201"
"DATA","BH-01","5","9","Dense, grey SAND","301"
"DATA","BH 01","0","4","Firm, brown silty CLAY","201"
"DATA","BH 01","4","9","Dense, grey SAND","301"

"GROUP","ISPT"
"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL"
"DATA","BH-01","3",""
"DATA","BH-01","6","50/75mm"
"DATA","BH-01","8","42"
'''


class TestAGS4:
    def test_comas_dentro_de_la_descripcion(self):
        st = parse_ags4_text(AGS).boreholes[0].strata[0]
        assert (st.description, st.geology_code) == ("Firm, brown silty CLAY", "201")

    def test_spt_sin_N_no_se_inventa(self):
        spt = parse_ags4_text(AGS).boreholes[0].spt_tests
        assert [(t.depth, t.n_value) for t in spt] == [(3.0, None), (6.0, None), (8.0, 42)]
        assert spt[1].reported == "50/75mm"

    def test_coordenada_ausente_no_es_cero(self):
        proj = parse_ags4_text(AGS.replace('"100","200","50"', '"","200","50"'))
        assert proj.boreholes[0].x is None
        with pytest.raises(ValueError, match="LOCA_NATE"):
            generate_plaxis_python_script(proj)

    def test_profundidad_ilegible_es_error(self):
        with pytest.raises(ValueError, match="GEOL_BASE"):
            parse_ags4_text(AGS.replace('"5","9"', '"5","?"'))

    @pytest.mark.parametrize("dim", ["2D", "3D"])
    def test_el_guion_compila_y_no_mezcla_sondeos(self, dim):
        script = generate_plaxis_python_script(parse_ags4_text(AGS), model_dim=dim)
        compile(script, "plaxis.py", "exec")
        assert "bh_BH_01 = " in script and "bh_BH_01_2 = " in script
        # Dos capas comunes a los dos sondeos; base de la primera: 50 − 5 y 49 − 4.
        assert script.count("g_i.soillayer(") == 2
        assert "Soillayers[0].Zones[0].Bottom.set(45.0)" in script
        assert "Soillayers[0].Zones[1].Bottom.set(45.0)" in script

    def test_nu_se_escribe_solo_si_se_da(self):
        proj = parse_ags4_text(AGS)
        assert "FALTA 'nu'" in generate_plaxis_python_script(proj)
        assert generate_plaxis_python_script(proj, nu=0.3).count("'nu', 0.3,") == 2

    def test_secuencias_distintas_piden_correlacion(self):
        otro = AGS.replace('"BH 01","4","9","Dense, grey SAND","301"', '"BH 01","4","9","Peat","501"')
        with pytest.raises(ValueError, match="correlaci"):
            generate_plaxis_python_script(parse_ags4_text(otro))


class TestApiPortante:
    def test_por_defecto_es_la_formula_del_anexo_D(self, client):
        # B = L = 3 m, D = 0, c = 0, φ = 30°, γ = 18. Nq = 18,401;
        # Nγ = 2(Nq − 1)tanφ = 20,093; sγ = 0,7 → q = ½·18·3·20,093·0,7 = 379,76 kPa
        r = client.post("/api/geo/bearing-capacity", json={"B_m": 3, "L_m": 3, "D_f_m": 0, "phi_deg": 30})
        assert r.json()["q_ult_kPa"] == pytest.approx(379.76, abs=0.01)

    @pytest.mark.filterwarnings("ignore::DeprecationWarning")
    def test_control_la_via_deprecada_no_cambia(self, client):
        # Vesic heredado: ½·18·3·2(18,401 + 1)·tan30°·0,9 = 544,38 kPa
        r = client.post("/api/geo/bearing-capacity", json={
            "B_m": 3, "L_m": 3, "D_f_m": 0, "phi_deg": 30, "use_ec7_canonical": False})
        assert r.json()["q_ult_kPa"] == pytest.approx(544.38, abs=0.01)


def _pico_matriz_de_transferencia(capas: list[tuple[float, float]], f: np.ndarray) -> float:
    """Frecuencia del máximo de |H| con matrices de transferencia (u, τ), ρ = 1900, ξ = 5 %."""
    amp = []
    for w in 2 * np.pi * f:
        v = np.array([1.0, 0.0], complex)
        for h, vs in capas:
            vc = vs * (1 + 0.05j)
            Gk, kh = 1900.0 * vc * w, w / vc * h
            v = np.array([[np.cos(kh), np.sin(kh) / Gk], [-Gk * np.sin(kh), np.cos(kh)]]) @ v
        amp.append(abs(1 / (v[0] + v[1] / (1j * 2500.0 * 1500.0 * w))))
    return float(f[int(np.argmax(amp))])


def test_sitio_dos_capas_pico_por_defecto():
    capas = [(10.0, 150.0), (20.0, 300.0)]
    n, dt = 4096, 0.01
    ref = _pico_matriz_de_transferencia(capas, np.fft.rfftfreq(n, dt)[1:])
    assert ref == pytest.approx(2.27, abs=0.02)
    a = np.random.default_rng(1).normal(size=n)
    assert propagate_1d(a, dt, [SoilLayer1D(h, v) for h, v in capas]).peak_freq_Hz == pytest.approx(ref)
    r = propagate_sh_wave(a, dt, [SoilLayer(h, v) for h, v in capas])
    assert r.peak_amplification_freq_Hz == pytest.approx(ref)


def _zapata_rigida_cerruti(L: float, B: float, nu: float, n: int) -> np.ndarray:
    """Rigideces/G (carga paralela a L, a B, torsión) por colocación con la solución de Cerruti.

    Celdas cuadradas de lado B/n con tensión uniforme, sin acoplar con la vertical.
    """
    a = B / n
    m = round(L / a)
    X, Y = (v.ravel() for v in np.meshgrid((np.arange(m) + 0.5) * a - L / 2, (np.arange(n) + 0.5) * a - B / 2))
    N = X.size
    g, w = np.polynomial.legendre.leggauss(4)
    Axx, Ayy, Axy = np.zeros((3, N, N))
    for gi, wi in zip(g * a / 2, w / 2):
        for gj, wj in zip(g * a / 2, w / 2):
            dx, dy = X[:, None] - X - gi, Y[:, None] - Y - gj
            r = np.hypot(dx, dy)
            Axx += wi * wj * ((1 - nu) / r + nu * dx**2 / r**3)
            Ayy += wi * wj * ((1 - nu) / r + nu * dy**2 / r**3)
            Axy += wi * wj * nu * dx * dy / r**3
    # Celda propia: media de 1/r = 4·ln(1 + √2)/a, y la mitad para x²/r³.
    d = np.arange(N)
    Axx[d, d] = Ayy[d, d] = 4 * math.log(1 + math.sqrt(2)) / a * (1 - nu / 2)
    Axy[d, d] = 0.0
    uno, cero = np.ones(N), np.zeros(N)
    giros = np.array([np.r_[uno, cero], np.r_[cero, uno], np.r_[-Y, X]]).T
    F = np.linalg.solve(np.block([[Axx, Axy], [Axy, Ayy]]) / (2 * math.pi), giros)
    return np.array([F[:N, 0].sum(), F[N:, 1].sum(), (X * F[N:, 2] - Y * F[:N, 2]).sum()])


@pytest.mark.parametrize("ratio", [1.0, 2.0, 4.0])
def test_gazetas_contra_solucion_numerica(ratio):
    L, B, nu = 2.0 * ratio, 2.0, 0.35
    ref = 2 * _zapata_rigida_cerruti(L, B, nu, 12) - _zapata_rigida_cerruti(L, B, nu, 6)
    # Control: torsión de un disco rígido = 16/3·G·r³; el cuadrado queda entre inscrito y circunscrito.
    if ratio == 1.0:
        assert 16 / 3 < ref[2] < 16 / 3 * 2**1.5
    r = evaluate_gazetas(GazetasInput(L_m=L, B_m=B, Vs_m_per_s=1000.0, rho_soil_kg_m3=1.0, nu_soil=nu))
    k = np.array([r.Kx_kN_per_m, r.Ky_kN_per_m, r.Krz_kNm_per_rad]) / (r.G_soil_MPa * 1000)
    assert k == pytest.approx(ref, rel=0.12)
    if ratio > 1:
        assert ref[0] < ref[1] and k[0] < k[1]


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
class TestCargaInclinadaSinDrenaje:
    @pytest.mark.parametrize("h", [0.25, 0.5, 0.75, 1.0])
    def test_solucion_exacta_de_green(self, h):
        # Green (1954), zapata en faja con adherencia: q/cu = 1 + π − asen(h) + √(1 − h²).
        exacta = (1 + math.pi - math.asin(h) + math.sqrt(1 - h * h)) / (2 + math.pi)
        A, cu = 4.0, 50.0
        ic, iq, ig = inclination_factors(1000.0, h * A * cu, cu, 0.0, 2.0, 2.0)
        assert ic == pytest.approx(exacta, rel=0.03)
        assert (iq, ig) == (1.0, 1.0)

    def test_si_desliza_no_queda_media_capacidad(self):
        assert inclination_factors_ec7(H=201.0, V=1000.0, A_eff=4.0, c_d=50.0, phi_deg=0.0)[1] == 0.0


@pytest.mark.parametrize("h_b", [0.25, 0.5, 1.0, 2.0, 4.0])
def test_skempton_bjerrum_contra_integracion_de_boussinesq(h_b):
    # Carga puntual con ν = 0,5: σ_R = 3P·cosθ/(2πR²), sin otras tensiones. Se integra en
    # el disco de radio 1 y en profundidad; Δσ3 es la media horizontal en el eje.
    n = 1500
    z = (np.arange(n) + 0.5) * 2 * h_b / n
    # Con r = z·tanθ: dA/R² = 2π·tanθ dθ, así que basta una suma en θ de 0 a atan(1/z).
    ang = np.arctan(1.0 / z)[:, None] * (np.arange(n) + 0.5) / n
    d = np.arctan(1.0 / z) / n
    s1 = (3 * np.cos(ang) ** 2 * np.sin(ang)).sum(axis=1) * d
    s3 = (1.5 * np.sin(ang) ** 3).sum(axis=1) * d
    alfa = s3.sum() / s1.sum()
    for A in (0.0, 0.5):
        mu = skempton_bjerrum(SkemptonBjerrumInput(100.0, A, h_b)).mu
        assert mu == pytest.approx(A + alfa * (1 - A), rel=2e-3)


def test_excavacion_con_agua_y_sin_tapon_no_se_da_por_segura():
    base = dict(depth_m=6.0, width_m=10.0, length_m=20.0, su_kPa=60.0, water_table_depth_m=2.0)
    r = check_excavation(ExcavationInput(**base))
    assert r.FS_uplift is None and not r.uplift_evaluated and not r.is_safe
    # Con tapón de 2 m: 18·2/(9,81·(8 − 2)) = 0,612
    assert check_excavation(ExcavationInput(**base, plug_thickness_m=2.0)).FS_uplift == pytest.approx(0.612, abs=0.001)


def test_mokwa_duncan_avisa_de_que_la_norma_no_cambia_nada():
    datos = dict(n_rows=3, n_cols=3, D_m=0.5, s_m=1.5, L_pile_m=15.0, H_emb_m=3.0)
    with pytest.warns(DeprecationWarning, match="no tiene efecto"):
        analyze(MokwaDuncanInput(**datos, code="US"))
    assert analyze(MokwaDuncanInput(**datos)).code is None


class _PropLinkCSI:
    """Doble con las firmas documentadas por CSI (cPropLink, ayuda de la API de ETABS 2016)."""

    def __init__(self, ret: int = 0) -> None:
        self.ret, self.props, self.points = ret, {}, {}

    def SetMultiLinearPlastic(self, Name, DOF, Fixed, NonLinear, Ke, Ce, DJ2, DJ3, Notes="", GUID=""):
        assert all(len(v) == 6 for v in (DOF, Fixed, NonLinear, Ke, Ce))
        self.props[Name] = (DOF, Fixed, NonLinear, Ke)
        return (self.ret, DOF, Fixed, NonLinear, Ke, Ce)

    def SetMultiLinearPoints(self, Name, DOF, NumberPoints, F, D, MyType=1, A1=0, A2=0, B1=0, B2=0, Eta=0):
        activos, fijos, no_lineales, _ = self.props[Name]
        assert activos[DOF - 1] and no_lineales[DOF - 1] and not fijos[DOF - 1]
        assert NumberPoints == len(F) == len(D)
        self.points[Name] = (F, D)
        return (self.ret, F, D)


class _SapModel:
    def __init__(self, ret: int = 0) -> None:
        self.PropLink = _PropLinkCSI(ret)


class TestExportacionSAP:
    ARENA = dict(z_m=3.0, D_m=0.8, phi_deg=35.0, gamma_kN_m3=10.0)

    def test_arena_por_defecto_es_reese(self):
        # openpile 1.0.3: A·pu = 314,461 kN/m
        assert build_py_curve(PySpringNode(**self.ARENA))[-1][1] == pytest.approx(314.461, rel=1e-3)

    def test_llamadas_con_la_firma_de_CSI(self):
        sap = _SapModel()
        cfg = FastSAPPySpringsConfig((PySpringNode(**self.ARENA, tributary_length_m=0.5),))
        assert export_to_fastsap(cfg, client=sap)["failed"] == {}
        F, D = sap.PropLink.points["PY_z3.00"]
        # Fuerza = p·longitud tributaria = 314,461·0,5; curva impar y creciente que pasa por el origen.
        assert max(F) == pytest.approx(157.23, rel=1e-3)
        assert list(F) == [-f for f in reversed(F)] and list(D) == [-d for d in reversed(D)]
        assert 0.0 in D and list(D) == sorted(set(D))

    def test_un_retorno_distinto_de_cero_es_un_fallo(self):
        cfg = FastSAPPySpringsConfig((PySpringNode(**self.ARENA, tributary_length_m=0.5),))
        r = export_to_fastsap(cfg, client=_SapModel(ret=1))
        assert r["applied"] == 0 and list(r["failed"]) == ["PY_z3.00"]

    def test_sin_longitud_tributaria_no_se_exporta(self):
        with pytest.raises(ValueError, match="tributary_length_m"):
            export_to_fastsap(FastSAPPySpringsConfig((PySpringNode(**self.ARENA),)), client=_SapModel())


@pytest.mark.parametrize("llamada", [
    lambda: skempton_bjerrum(SkemptonBjerrumInput(100.0, 0.5, 1.0, code="EU")),
    lambda: VanGenuchtenParams(code="EU"),
    lambda: export_to_fastsap(FastSAPPySpringsConfig((), code="EU")),
])
def test_code_sin_efecto_avisa(llamada):
    with pytest.warns(DeprecationWarning, match="no tiene efecto"):
        llamada()


def test_version_unica():
    import terzaghi

    toml = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{terzaghi.__version__}"' in toml
