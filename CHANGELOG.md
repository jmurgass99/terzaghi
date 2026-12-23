# Changelog

## Sin publicar

Correcciones de la auditoría del 2026-12-23. **Cambian resultados**: revisa los cálculos hechos con versiones anteriores.

- `gabion_wall`: γ_φ y γ_Q no se aplicaban y los factores de resistencia no eran los del Anexo A. Ahora DA1-a = A1+M1+R1, DA1-b = A2+M2+R1 y DA2 = A1+M1+R2. La sobrecarga del trasdós ya no cuenta como q' en la puntera, el empuje no resta un agua que no se sumaba, el hundimiento usa inclinación de la carga y B', y el deslizamiento no drenado se limita a 0,4·V_d. Los FS bajan mucho en algunos casos (drenado DA1-b: de 13,3 a 0,79 en un muro de 4 m).
- `piles.py_reese_sand` y la arena de `piles.dynamic_py`: ahora son Reese-Cox-Koop (cuña y flujo, tanh, A). La resistencia **sube** respecto a la versión anterior. Nuevos `reese_sand_ultimate` y `cyclic`.
- `tunnels`: con φ = 0 el radio plástico se quedaba en R₀ y el túnel salía estable. Los resultados que no existen (terreno que no se sostiene sin soporte) son `None`.
- `ags4_plaxis`: lectura con `csv` (comas entre comillas); los datos ausentes o ilegibles son `None` o `ValueError`, no 0; el guion compila con identificadores como `BH-01` y ya no apila los estratos de todos los sondeos.
- API `/bearing-capacity`: `method` es `chen_ec7` (Anexo D) por defecto; antes, Vesic (+11 % a φ = 30°, +37 % a φ = 20°).
- `site_response` y `wave_propagation_1d`: `use_impedance_recursion=True` por defecto.
- `excavation`: con agua sobre el fondo y sin `plug_thickness_m`, `FS_uplift=None`, `uplift_evaluated=False` e `is_safe=False`.
- `gazetas_springs` y `ssi_springs`: a la torsión `Krz` le faltaba el factor (J/(B/2)⁴)^0,2 (1,2 veces baja en zapata cuadrada, 2,5 con L/B = 4). `Kx` (paralela a L) y `Ky` estaban intercambiadas y su diferencia salía el doble de la debida. El amortiguamiento total cambia con ellas.
- `tunnels`: el desplazamiento en rama plástica usa la solución exacta sin dilatancia, con los términos 2(1 − ν) y (1 − 2ν). Puede subir o bajar; en un caso publicado por Rocscience pasa de 171 a 223 mm, el valor publicado.
- `integration.fastsap_pysprings`: la arena usa Reese por defecto (`sand_model="legacy"` queda deprecado). La exportación llamaba a `SetMultiLinearPlastic` con argumentos que no existen en la API de CSI, así que nunca pudo funcionar; ahora crea la propiedad y asigna los puntos con `SetMultiLinearPoints`, comprueba el código de retorno y exige `tributary_length_m`.
- `skempton_bjerrum`: μ se calcula con la solución elástica en vez de una tabla aproximada, que daba asientos hasta un 21 % bajos con 0 < A < 1. A > 1 ya no se recorta a 1.
- `bearing_inclination` con φ = 0: i_c omitía N_c y reducía de más. En la vía EC7, con H > A'·c_u quedaba i_c = 0,5; ahora es 0, porque la zapata desliza.
- `ags4_plaxis`: `generate_plaxis_python_script` acepta `nu`; sin él, el guion avisa de que falta.
- `code` no cambiaba ningún número en `piles.mokwa_duncan`, `skempton_bjerrum`, `unsaturated` ni `fastsap_pysprings`; queda deprecado con aviso.
- `__version__` coincide con `pyproject.toml` (1.2.0).

## 1.1.0 — 2026-11-01

Correcciones encontradas al ejecutar los casos de uso del README.

- `materials.mander_confined_concrete`: la resistencia confinada llevaba un «1,0 +» de más en la ec. 7 de Mander et al. (1988): K salía exactamente 1,0 por encima de la fuente (2,58 en vez de 1,58 para 1 % de cuantía y f'c = 30 MPa; f'cc = 77 MPa donde Mander da 47). El exponente de Popovics pasa de 5/(K − 1) a r = E_c/(E_c − E_sec) con E_c = 5000·√f'c: la rama descendente deja de ser casi vertical y el hormigón sin confinar ya no cae a cero tras el pico.
- `liquefaction.evaluate_liquefaction` (y el endpoint `/api/geo/liquefaction`): r_d omitía los senos de α(z) y β(z) (0,74 en vez de 0,96 a 5 m) y K_σ usaba √(σ'/100) en vez de ln(σ'/P_a) (0,89 en vez de 1,0 a 100 kPa). El FS salía un 13–29 % por encima del de `evaluate_bi2014`, del lado inseguro. Ahora ambas vías comparten las funciones de Boulanger & Idriss (2014).
- `terzaghi.liquefaction` exportaba `evaluate_spt_profile_liquefaction` en `__all__` sin importarla (ImportError). Se exportan también `evaluate_bi2014`, `BoulangerIdrissInput`, `BoulangerIdrissResult` y `ProfileLiquefactionResult`.
- Versión única: `pyproject.toml` decía 1.0.0, `__version__` 0.2.0 y la API 0.1.0; ahora 1.1.0 en los tres sitios.
- `piles.mokwa_duncan`: eliminada una asignación muerta de K_p (sin cambio numérico).
- Documentado, sin corregir: `memos.pile_group_lateral` usa f_m = 0,64 + 0,36·s/D saturado a 1 (no reduce nada para s/D ≥ 1); `excavation.check_excavation` calcula el FS de flotación con la profundidad de excavación en vez del espesor del tapón; `integration.fastsap_pysprings.build_py_curve` usa en arena una fórmula sin referencia (≈ la mitad de `py_reese_sand`); la corrección K_x − K_y de Gazetas se aplica con la longitud total (Gazetas usa la semilongitud; término del orden del 3 % de K).
- 30 casos de uso ejecutados en `examples/` (cimentación superficial EC7; pilotes; asientos, consolidación y correlaciones; empujes, muros y excavaciones; licuefacción, respuesta de sitio y SSI; túneles, durabilidad, Mander, AGS4 y API), con su salida en `examples/output/`; `tests/test_examples.py` los ejecuta en CI. README reescrito.

## 1.0.0

Versión publicada como repositorio independiente (origen: GeoJm del monorepo Structural JM).
