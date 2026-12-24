# -*- coding: utf-8 -*-
"""
Radar Minero - revisión antes de publicar
-----------------------------------------
Compara ofertas.js con el anterior y termina con error si algo no cuadra. Así,
el día que los portales fallan, la página publicada conserva lo que tenía.

Uso:   python revisar.py ofertas_anteriores.js
"""

import os
import re
import sys

import actualizar_ofertas as radar

CAMPOS = set("id puesto empresa ubicacion publicado url postular fuente cierra "
             "cierra_exacta dias cats region visto puntaje motivos resumen sueldo "
             "estatal modalidad externo oficial".split())


def problemas(ofertas, anteriores):
    mal = []
    hoy = radar.HOY.isoformat()
    if not any(o.get("visto") == hoy for o in ofertas):
        mal.append("no hay ninguna oferta vista hoy")
    if len(ofertas) < len(anteriores) / 2:
        mal.append(f"sólo hay {len(ofertas)} ofertas y antes había {len(anteriores)}")
    if any(set(o) - CAMPOS for o in ofertas):
        mal.append("hay campos desconocidos")
    if any(not re.match(r"https?://", str(o.get(k))) for o in ofertas for k in ("url", "postular")):
        mal.append("hay enlaces que no son páginas web")
    if any(re.search(r"<\s*(?:script|iframe|img|svg|object)|javascript:", str(o), re.I) for o in ofertas):
        mal.append("hay código incrustado en algún aviso")
    return mal


def avisar(tipo, texto):
    """En GitHub sale resaltado en el resumen de la corrida; en tu PC, normal."""
    print(f"::{tipo} title=Radar Minero::{texto}" if os.environ.get("GITHUB_ACTIONS") else texto)


def main():
    ofertas = radar.leer_anteriores()
    anteriores = radar.leer_anteriores(sys.argv[1]) if len(sys.argv) > 1 else []
    por_fuente = {n: sum(o["fuente"] == n for o in ofertas) for n, _ in radar.FUENTES}
    sector = [o for o in ofertas if not o.get("estatal") and not o.get("externo")]
    avisar("notice", f"{len(sector)} ofertas del sector, {sum(o['puntaje'] >= 25 for o in sector)} "
                     f"encajan con el perfil, {sum(bool(o.get('modalidad')) for o in ofertas)} remotas o "
                     f"híbridas. " + ", ".join(f"{n}: {c}" for n, c in por_fuente.items()))
    vacias = [n for n, c in por_fuente.items() if not c]
    if vacias:
        avisar("warning", "Sin ofertas de: " + ", ".join(vacias))
    mal = problemas(ofertas, anteriores)
    if mal:
        avisar("error", "No se publica: " + "; ".join(mal))
    return 1 if mal else 0


if __name__ == "__main__":
    sys.exit(main())
