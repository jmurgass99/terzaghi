"""AGS4 / DIGGS Geotechnical Data Interchange & PLAXIS 2D/3D Remote Scripting — Terzaghi.

Implements digital geotechnical data standard ingestion and numerical modeling automation:
  1. **AGS4 (Association of Geotechnical and Geoenvironmental Specialists v4.x)**:
     - Parses ``.ags`` text files containing geotechnical ground investigation data:
       ``PROJ`` (Project), ``LOCA`` (Borehole coordinates and depth), ``GEOL`` (Stratigraphy,
       top/base depths, soil classification), and ``ISPT`` (SPT blow counts and depths).
  2. **PLAXIS 2D/3D Remote Scripting Generator**:
     - Automatically generates executable Python scripts compatible with Bentley PLAXIS
       Input Server (``s_i`` / ``g_i``) to create boreholes (``g_i.borehole(...)``), define
       soil stratigraphy, instantiate constitutive materials (Mohr-Coulomb / Hardening Soil),
       and configure calculation phases without manual UI entry.

All public dataclasses declare ``units`` explicitly and avoid unit-suffixed field names.
"""
from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Ags4Stratum:
    """Individual geological stratum in an AGS4 borehole (GEOL group)."""

    top_depth: float
    base_depth: float
    geology_code: str
    description: str
    soil_type: str = "sand"
    unit_weight: float = 19.0  # kN/m3
    cohesion: float = 5.0      # kPa
    friction_angle: float = 30.0  # deg
    elastic_modulus: float = 25000.0  # kPa
    units: str = "SI_m_kN_kPa_deg"


@dataclass(frozen=True)
class Ags4SptTest:
    """Standard Penetration Test record in an AGS4 borehole (ISPT group)."""

    depth: float
    n_value: int | None  # None: sin valor N numérico (vacío o rechazo); ver ``reported``
    blow_type: str = "SPT"
    reported: str = ""   # texto original del fichero (ISPT_REP o ISPT_NVAL)
    units: str = "SI_m"


@dataclass(frozen=True)
class Ags4Borehole:
    """Borehole record containing coordinates, stratigraphy, and SPT tests (LOCA group)."""

    hole_id: str
    x: float | None          # None: el fichero no trae el dato
    y: float | None
    elevation: float | None
    final_depth: float | None
    strata: list[Ags4Stratum] = field(default_factory=list)
    spt_tests: list[Ags4SptTest] = field(default_factory=list)
    units: str = "SI_m"


@dataclass(frozen=True)
class Ags4Project:
    """Complete geotechnical investigation project parsed from AGS4 data."""

    project_name: str
    project_number: str
    boreholes: list[Ags4Borehole] = field(default_factory=list)
    status: str = "CALCULADO"
    units: str = "SI_m_kN_kPa_deg"


def _num(row: dict[str, str], key: str) -> float | None:
    """Finite number in ``row[key]``, or None when missing or not numeric."""
    try:
        value = float(row.get(key, ""))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _depth(row: dict[str, str], key: str, group: str) -> float:
    value = _num(row, key)
    if value is None:
        raise ValueError(
            f"AGS4 {group}, sondeo '{row.get('LOCA_ID', '')}': {key} = {row.get(key)!r} no es "
            "una profundidad; no se inventa una."
        )
    return value


def parse_ags4_text(content: str) -> Ags4Project:
    """Parse an AGS4 formatted text buffer into a structured ``Ags4Project``.

    Missing data stays missing: coordinates, levels and N values that the file
    does not give are None. A stratum or test without a depth raises ValueError.
    """
    proj_name = "Geotechnical Site Investigation"
    proj_num = "GEO-001"
    boreholes_map: dict[str, dict[str, Any]] = {}
    geol_rows: list[dict[str, str]] = []
    ispt_rows: list[dict[str, str]] = []

    current_group: str | None = None
    headers: list[str] = []

    # csv y no split(","): las descripciones entre comillas llevan comas.
    lines = (line.strip() for line in content.lstrip("\ufeff").splitlines())
    for fields in csv.reader(line for line in lines if line):
        parts = [p.strip() for p in fields]
        record_type = parts[0].upper()

        if record_type == "GROUP":
            current_group = parts[1].upper() if len(parts) > 1 else None
            headers = []
        elif record_type == "HEADING":
            headers = [h.upper() for h in parts[1:]]
        elif record_type == "DATA":
            if not current_group or not headers:
                continue
            values = parts[1:]
            row = dict(zip(headers, values))

            if current_group == "PROJ":
                proj_name = row.get("PROJ_NAME") or proj_name
                proj_num = row.get("PROJ_ID") or proj_num
            elif current_group == "LOCA":
                hole_id = row.get("LOCA_ID", "BH1")
                boreholes_map[hole_id] = {
                    "id": hole_id,
                    "x": _num(row, "LOCA_NATE"),
                    "y": _num(row, "LOCA_NATN"),
                    "z": _num(row, "LOCA_GL"),
                    "fend": _num(row, "LOCA_FEND"),
                    "strata": [],
                    "spt": [],
                }
            elif current_group == "GEOL":
                geol_rows.append(row)
            elif current_group == "ISPT":
                ispt_rows.append(row)

    # Attach strata to boreholes
    for g in geol_rows:
        hid = g.get("LOCA_ID", "")
        if hid not in boreholes_map:
            boreholes_map[hid] = {"id": hid, "x": None, "y": None, "z": None, "fend": None, "strata": [], "spt": []}
        top = _depth(g, "GEOL_TOP", "GEOL")
        base = _depth(g, "GEOL_BASE", "GEOL")
        code = g.get("GEOL_LEG") or "SOIL"
        desc = g.get("GEOL_DESC", "Stratum")
        stype = "clay" if "CLAY" in f"{code} {desc}".upper() else "sand"

        if stype == "clay":
            gamma = 17.5
            c_kpa = 25.0
            phi_deg = 22.0
            e_kpa = 15000.0
        else:
            gamma = 19.5
            c_kpa = 1.0
            phi_deg = 33.0
            e_kpa = 35000.0


        boreholes_map[hid]["strata"].append(
            Ags4Stratum(
                top_depth=round(top, 3),
                base_depth=round(base, 3),
                geology_code=code,
                description=desc,
                soil_type=stype,
                unit_weight=gamma,
                cohesion=c_kpa,
                friction_angle=phi_deg,
                elastic_modulus=e_kpa,
            )
        )

    # Attach SPT tests
    for s in ispt_rows:
        hid = s.get("LOCA_ID", "")
        if hid in boreholes_map:
            n_num = _num(s, "ISPT_NVAL")
            boreholes_map[hid]["spt"].append(Ags4SptTest(
                depth=_depth(s, "ISPT_TOP", "ISPT"),
                n_value=int(n_num) if n_num is not None else None,
                reported=s.get("ISPT_REP") or s.get("ISPT_NVAL", ""),
            ))

    bh_list: list[Ags4Borehole] = []
    for d in boreholes_map.values():
        bh_list.append(
            Ags4Borehole(
                hole_id=d["id"],
                x=d["x"],
                y=d["y"],
                elevation=d["z"],
                final_depth=d["fend"],
                strata=d["strata"],
                spt_tests=d["spt"],
            )
        )

    return Ags4Project(
        project_name=proj_name,
        project_number=proj_num,
        boreholes=bh_list,
        status="CALCULADO",
    )


def _identifiers(names: list[str], prefix: str) -> dict[str, str]:
    """Map each distinct name to a distinct valid Python identifier."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for name in dict.fromkeys(names):
        base = prefix + re.sub(r"[^0-9A-Za-z_]", "_", name)
        ident, n = base, 2
        while ident in used:
            ident, n = f"{base}_{n}", n + 1
        used.add(ident)
        out[name] = ident
    return out


def generate_plaxis_python_script(
    project: Ags4Project,
    model_dim: str = "2D",
    host: str = "localhost",
    port: int = 10000,
    nu: float | None = None,
) -> str:
    """Generate a PLAXIS Remote Scripting Python script for the ground model.

    PLAXIS soil layers are global: every borehole crosses the same ordered list
    and only the levels change. If the boreholes do not share their sequence of
    geology codes, correlating them is an engineering decision and this raises
    ValueError. ``nu`` (Poisson, same for every layer) is written only if given:
    AGS4 does not report it. Command syntax follows published PLAXIS 2D examples; the script
    has NOT been run against a PLAXIS server.
    """
    is_2d = model_dim.upper() == "2D"
    holes = [bh for bh in project.boreholes if bh.strata]
    if not holes:
        raise ValueError("El proyecto no tiene ningún sondeo con estratos.")
    for bh in holes:
        needed = {"LOCA_NATE": bh.x, "LOCA_GL": bh.elevation}
        if not is_2d:
            needed["LOCA_NATN"] = bh.y
        missing = [k for k, v in needed.items() if v is None]
        if missing:
            raise ValueError(f"Sondeo '{bh.hole_id}': falta {', '.join(missing)}.")
        for upper, lower in zip(bh.strata, bh.strata[1:]):
            if abs(upper.base_depth - lower.top_depth) > 1e-3:
                raise ValueError(f"Sondeo '{bh.hole_id}': estratos con hueco o solape a {upper.base_depth} m.")
    sequence = [st.geology_code for st in holes[0].strata]
    for bh in holes[1:]:
        if [st.geology_code for st in bh.strata] != sequence:
            raise ValueError(
                f"Los sondeos '{holes[0].hole_id}' y '{bh.hole_id}' tienen secuencias de estratos "
                "distintas; correlaciónalas antes de generar el modelo."
            )

    materials = _identifiers(sequence, "mat_Mat_")
    hole_ids = _identifiers([bh.hole_id for bh in holes], "bh_")
    lines = [
        '"""PLAXIS Python Remote Scripting automation script generated by Terzaghi."""',
        "from __future__ import annotations",
        "import os",
        "import sys",
        "try:",
        "    from plxscripting.easy import new_server",
        "except ImportError:",
        "    print('PLAXIS scripting module not installed.')",
        "    sys.exit(1)",
        "",
        f"# Connect to PLAXIS {model_dim} Input Server",
        f"s_i, g_i = new_server(host={host!r}, port={port}, password=os.environ.get('PLAXIS_PASSWORD', ''))",
        "s_i.new()",
        f"# Project: {project.project_name} ({project.project_number})",
        "",
        "# 1. Define Mohr-Coulomb soil materials",
        "# Valores por defecto según tipo de suelo, NO del ensayo: sustituir antes de calcular.",
    ]
    if nu is None:
        lines.append("# FALTA 'nu' (Poisson): AGS4 no lo da; PLAXIS usará su valor por defecto.")
    defined: set[str] = set()
    for st in holes[0].strata:
        if st.geology_code in defined:
            continue
        defined.add(st.geology_code)
        var = materials[st.geology_code]
        lines += [
            f"# {st.geology_code}: {st.description}",
            f"{var} = g_i.soilmat()",
            f"{var}.setproperties(",
            f"    'Identification', {var.removeprefix('mat_')!r}, 'SoilModel', 2,  # 2 = Mohr-Coulomb",
            f"    'gammaUnsat', {st.unit_weight}, 'gammaSat', {st.unit_weight + 1.5},",
            f"    'Eref', {st.elastic_modulus}, 'cref', {st.cohesion}, 'phi', {st.friction_angle},",
            *([f"    'nu', {nu},"] if nu is not None else []),
            ")",
            "",
        ]

    lines.append("# 2. Boreholes, then the soil layers they share, then their levels")
    for bh in holes:
        coords = f"{bh.x}" if is_2d else f"{bh.x}, {bh.y}"
        lines.append(f"{hole_ids[bh.hole_id]} = g_i.borehole({coords})  # {bh.hole_id}, GL={bh.elevation}")
    lines += ["g_i.soillayer(0)" for _ in sequence]
    for b, bh in enumerate(holes):
        assert bh.elevation is not None  # comprobado arriba
        lines.append(f"g_i.Soillayers[0].Zones[{b}].Top.set({round(bh.elevation - bh.strata[0].top_depth, 3)})")
        for i, st in enumerate(bh.strata):
            lines.append(f"g_i.Soillayers[{i}].Zones[{b}].Bottom.set({round(bh.elevation - st.base_depth, 3)})")
    for i, code in enumerate(sequence):
        lines.append(f"g_i.Soils[{i}].setmaterial({materials[code]})")

    lines += [
        "",
        "# 3. Mesh generation and Initial Conditions",
        "g_i.gotomesh()",
        "g_i.mesh()",
        "g_i.gotostages()",
        "g_i.calculate()",
        "print('PLAXIS model generation and calculation completed.')",
    ]
    return "\n".join(lines)


__all__ = [
    "Ags4Borehole",
    "Ags4Project",
    "Ags4SptTest",
    "Ags4Stratum",
    "generate_plaxis_python_script",
    "parse_ags4_text",
]
