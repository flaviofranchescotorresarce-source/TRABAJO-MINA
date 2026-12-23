# -*- coding: utf-8 -*-
"""
Radar Minero - lo mejor del día, para el correo
-----------------------------------------------
De las ofertas de tu área separa las que conviene ver hoy: las que cierran en 3
días o menos, las nuevas y las de mejor encaje. Abre cada aviso para leerlo
completo y cuenta qué requisitos se repiten más, que es justo lo que conviene
reforzar en el CV.

Uso:   python destacadas.py [ofertas_anteriores.js]
       (sin ese archivo no puede saber cuáles son nuevas)
"""

import concurrent.futures as cf
import re
import sys

import actualizar_ofertas as radar

LECTORES = {
    "Computrabajo": radar.ct_detalle,
    "Bumeran": radar.bm_detalle,
    "LinkedIn": radar.li_detalle,
    "Empleos Minería": radar.em_detalle,
}
POR_LEER = 40       # avisos que se abren para contar requisitos
LARGO = 800         # letras de cada aviso que se muestran

# lo que suelen pedir los puestos administrativos y de personal del sector
REQUISITOS = {
    "Excel": r"\bexcel\b",
    "Excel intermedio o avanzado": r"excel[^.;]{0,25}(?:intermedio|avanzado)|(?:intermedio|avanzado)[^.;]{0,25}excel",
    "PLAME / T-Registro": r"\bplame\b|t-?\s?registro",
    "AFP Net": r"afp\s?net",
    "Legislación laboral": r"(?:legislaci[oó]n|normativ\w+|leyes?)[^.;]{0,20}laboral",
    "Software de planillas (Buk, Ofisis, Adryan, Spring...)": r"\bbuk\b|ofisis|adryan|\bspring\b|meta\s?4|starsoft|\bconcar\b|software de (?:planilla|n[oó]mina)",
    "SAP": r"\bsap\b",
    "Power BI": r"power\s?bi",
    "Inglés": r"\bingl[eé]s\b",
    "Licencia de conducir": r"brevete|licencia de conducir",
    "Experiencia en minería o campamento": r"(?:experiencia|exp\.?)[^.;]{0,70}(?:miner|unidad minera|campamento)",
    "Régimen de campamento (14x7, 20x10...)": r"\b(?:10|14|15|20|21|28)\s?x\s?(?:5|6|7|8|10|14)\b|r[eé]gimen at[ií]pico",
    "Bachiller o titulado": r"bachiller|titulad[oa]|t[ií]tulo profesional",
    "Técnico": r"\bt[eé]cnic[oa]s?\b[^.;]{0,30}(?:administraci|contabilidad|recursos|egresad|titulad|completo)",
    "Seguridad y salud (SSOMA)": r"ssoma|seguridad y salud",
}


def de_mi_area(o):
    motivos = o.get("motivos") or []
    return not o.get("estatal") \
        and any(m.startswith(("cargo: ", "misma area: ")) for m in motivos) \
        and not any(m.startswith("fuera de perfil") for m in motivos)


def separar(ofertas, anteriores):
    """(las que cierran ya, las nuevas, las de mejor encaje), sin repetir."""
    vigente = lambda o: not o.get("cierra") or radar.dias_hasta(o["cierra"]) >= 0
    mias = sorted((o for o in ofertas if de_mi_area(o) and vigente(o)),
                  key=lambda o: -o.get("puntaje", 0))
    ids = {o["id"] for o in anteriores}

    def urgente(o):
        d = radar.dias_hasta(o["cierra"]) if o.get("cierra_exacta") else None
        return d is not None and d <= 3

    cierran = [o for o in mias if urgente(o)]
    nuevas = [o for o in mias if ids and o["id"] not in ids and not urgente(o)]
    resto = [o for o in mias if o["id"] in ids and not urgente(o)] if ids else \
        [o for o in mias if not urgente(o)]
    return cierran, nuevas, resto


def leer_completo(o):
    lector = LECTORES.get(o.get("fuente"))
    if lector:
        lector(o)
    return o


def parte_util(texto):
    """Salta la presentación de la empresa y va a lo que piden."""
    m = re.search(r"(?i)\b(?:requisitos?|perfil|qu[eé] buscamos|formaci[oó]n acad[eé]mica|funciones)\b", texto)
    ini = m.start() if m and len(texto) > LARGO else 0
    return texto[ini:ini + LARGO]


def contar_requisitos(textos):
    cuenta = {n: sum(bool(re.search(p, t, re.I)) for t in textos) for n, p in REQUISITOS.items()}
    return sorted(((n, c) for n, c in cuenta.items() if c), key=lambda x: -x[1])


def mostrar(titulo, ofertas, maximo):
    print(f"\n== {titulo}: {len(ofertas)}" + (f" (van {maximo})" if len(ofertas) > maximo else ""))
    for o in ofertas[:maximo]:
        datos = [o["puesto"], o.get("empresa") or "empresa no indicada",
                 o.get("ubicacion") or o.get("region"), o.get("modalidad"), o.get("sueldo"),
                 f"cierra {o['cierra']}" if o.get("cierra_exacta") else "sin cierre confirmado",
                 f"encaje {o.get('puntaje')}"]
        print("\n* " + " | ".join(str(d) for d in datos if d))
        print("  " + o["url"])
        print("  " + parte_util(o.get("_texto") or o.get("resumen") or "(sin descripción)"))


def main():
    ofertas = radar.leer_anteriores()
    anteriores = radar.leer_anteriores(sys.argv[1]) if len(sys.argv) > 1 else []
    cierran, nuevas, resto = separar(ofertas, anteriores)

    lista = (cierran[:6] + nuevas[:14] + resto)[:POR_LEER]
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(leer_completo, lista))
    textos = [o["_texto"] for o in lista if o.get("_texto")]

    print("PERFIL:", radar.PERFIL.get("resumen", ""))
    print("BUSCA:", ", ".join(radar.CARGOS))
    print(f"\nLO QUE MÁS PIDEN ({len(textos)} avisos de su área leídos completos):")
    conteo = contar_requisitos(textos)
    for nombre, n in conteo:
        print(f"  {n:3} de {len(textos)}  {nombre}")
    # uno distinto cada día, entre los que pide al menos 1 de cada 10 avisos
    frecuentes = [nombre for nombre, n in conteo if n * 10 >= len(textos)]
    if frecuentes:
        print("REQUISITO DEL DÍA:", frecuentes[radar.HOY.toordinal() % len(frecuentes)])
    mostrar("CIERRAN EN 3 DÍAS O MENOS", cierran, 6)
    mostrar("NUEVAS DESDE LA ÚLTIMA VEZ", nuevas, 8)
    mostrar("SIGUEN ABIERTAS Y ENCAJAN BIEN", resto, 6)
    return 0


if __name__ == "__main__":
    sys.exit(main())
