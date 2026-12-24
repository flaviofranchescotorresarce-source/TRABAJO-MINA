# -*- coding: utf-8 -*-
"""
Radar Minero - el correo del día
--------------------------------
Escribe el resumen diario: qué cierra pronto, qué hay de nuevo en tu área, qué
pide cada aviso y un consejo para el CV. GitHub lo publica como comentario y
eso hace que te llegue por correo. Son reglas de texto, sin inteligencia
artificial ni cuentas externas.

Uso:   python correo.py ofertas_anteriores.js
"""

import concurrent.futures as cf
import os
import re
import sys

import actualizar_ofertas as radar
import destacadas

APP = "https://{}.github.io/{}/"
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "setiembre", "octubre", "noviembre", "diciembre"]
# puestos de alta dirección: no van en el correo, aunque sí en la app
ALTA_DIRECCION = re.compile(r"(?i)\b(?:sub)?gerent|\bsuperintendent|\bdirector")
NUMEROS = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6}

CONSEJOS = {
    "Excel": "No pongas sólo «Excel»: escribe para qué lo usas, por ejemplo «control de asistencia "
             "y reportes con tablas dinámicas». Si recién empiezas, practica primero tablas "
             "dinámicas y BUSCARV, que es lo que más se pide.",
    "Excel intermedio o avanzado": "Pon tu nivel real y una prueba: qué reporte o control armaste con "
             "tablas dinámicas, BUSCARV o gráficos. En la entrevista suelen pedir que lo demuestres.",
    "PLAME / T-Registro": "Son los sistemas de SUNAT para la planilla mensual y el registro de "
             "trabajadores. Si los usaste, escríbelos con esos nombres exactos: muchos filtros "
             "buscan la palabra. Si no, empieza por las guías gratuitas de la web de SUNAT.",
    "AFP Net": "Es el portal donde se declaran los aportes a las AFP. Si lo usaste, nómbralo junto a "
             "PLAME y T-Registro: los tres suelen pedirse juntos.",
    "Legislación laboral": "En vez de «conozco legislación laboral», cuenta qué hiciste: contratos, "
             "vacaciones, CTS, gratificaciones o liquidaciones. Para repasar, empieza por los D. Leg. "
             "728 (contratos y ceses) y 713 (vacaciones y descansos).",
    "Software de planillas (Buk, Ofisis, Adryan, Spring...)": "Nombra los que manejas. Si no conoces "
             "el que piden, menciona el más parecido que hayas usado: se aprende rápido viniendo de otro.",
    "SAP": "Indica el módulo, no sólo «SAP»: HCM es el de personal y MM el de compras y almacén. Si "
             "sólo lo consultabas, dilo así: también suma.",
    "Power BI": "Menciona un tablero que hayas hecho y para qué sirvió. Si no lo manejas, la versión de "
             "escritorio es gratuita: arma uno con datos de asistencia o consumos y ponlo como proyecto.",
    "Inglés": "Pon tu nivel real (básico, intermedio o avanzado) y, si tienes certificado, el año. "
             "Muchos avisos lo piden sólo como deseable: no dejes de postular por eso.",
    "Licencia de conducir": "Escribe la categoría y que está vigente, por ejemplo «A-I vigente». En "
             "campamento puede ser lo que te diferencie.",
    "Experiencia en minería o campamento": "Nombra la unidad minera, el régimen y a cuánta gente "
             "atendía tu área. Con «campamento» y el nombre de la operación, el filtro te encuentra.",
    "Régimen de campamento (14x7, 20x10...)": "Si lo aceptas, ponlo arriba, junto a tus datos: "
             "«Disponibilidad para régimen 14x7 o 20x10». Descarta la primera duda del reclutador.",
    "Bachiller o titulado": "Pon el grado y el año. Si está en trámite, escríbelo así («Bachiller en "
             "trámite»): es mejor que dejar el vacío.",
    "Técnico": "Escribe el nombre completo de la carrera, el instituto y si eres egresado o titulado.",
    "Seguridad y salud (SSOMA)": "Agrega tus inducciones y cursos de seguridad con su fecha. En mina "
             "valen casi tanto como la experiencia.",
}


def md(texto):
    """Los avisos los escriben terceros: se muestran sin formato ni menciones."""
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    t = re.sub(r"([\\`*_{}\[\]<>|~#])", r"\\\1", t)
    return t.replace("@", "@\u200b").replace("://", ":\u200b//")


def cuando(o):
    if not o.get("cierra_exacta"):
        return "Sin fecha de cierre confirmada: postula pronto"
    d = radar.dias_hasta(o["cierra"])
    f = radar.HOY + radar.timedelta(days=d)
    if d <= 1:
        return "**Cierra hoy**" if d == 0 else "**Cierra mañana**"
    if d <= 6:
        return f"Cierra el {DIAS[f.weekday()]} {f.day}"
    texto = f"{f.day} de {MESES[f.month - 1]}"
    # a más de un mes suele ser el vencimiento del aviso, no el plazo de la empresa
    return f"Cierra el {texto}" if d <= 30 else f"Postula pronto: el aviso vence el {texto}"


def corto(nombre):
    """'Régimen de campamento (14x7...)' -> 'régimen de campamento'."""
    n = nombre.split(" (")[0]
    return n if n.split()[0] in ("Excel", "PLAME", "AFP", "SAP", "Power") else n[0].lower() + n[1:]


def lugar(o):
    t = md(o.get("ubicacion") or o.get("region"))
    return re.sub(r"^(.+?),?\s+\1$", r"\1", t)      # "Arequipa, Arequipa" -> "Arequipa"


def experiencia(texto):
    """'3 años' o '6 meses': la primera experiencia que pide el aviso."""
    ini = re.search(r"(?i)requisitos?|perfil|buscamos|formaci[oó]n", texto)
    texto = texto[ini.start():] if ini else texto
    n = r"(\d{1,2}|" + "|".join(NUMEROS) + r")\b\s*(?:\(\w+\)\s*)?(?:a\s+\w+\s+)?(años?|meses)"
    hallados = [m for m in (re.search(r"(?i)experiencia[^.;•]{0,60}?\b" + n, texto),
                            re.search(r"(?i)\b" + n + r"[^.;•]{0,40}experiencia", texto)) if m]
    if not hallados:
        return ""
    m = min(hallados, key=lambda x: x.start())
    cuanto = int(NUMEROS.get(m.group(1).lower(), 0) or m.group(1))
    if not 0 < cuanto <= 12:
        return ""
    unidad = "meses" if m.group(2).lower() == "meses" else "año" if cuanto == 1 else "años"
    return f"{cuanto} {unidad} de experiencia"


def piden(o):
    texto = o.get("_texto") or o.get("resumen") or ""
    lista = [n for n, p in destacadas.REQUISITOS.items() if re.search(p, texto, re.I)]
    if "Excel intermedio o avanzado" in lista:
        lista.remove("Excel")
    return ", ".join([x for x in [experiencia(texto)] if x] + [corto(n) for n in lista[:4]])


def encaja(o):
    motivos = o.get("motivos") or []
    cargo = next((m.split(": ", 1)[1] for m in motivos if m.startswith(("cargo: ", "misma area: "))), "")
    partes = [f"es de tu área ({cargo})"] if cargo else []
    if "region preferida" in motivos:
        partes.append(f"queda en {o['region']}")
    if o.get("modalidad") in ("Remoto", "Híbrido"):
        partes.append(f"es {o['modalidad'].lower()}")
    if o.get("oficial"):
        partes.append("se postula en el portal de la empresa")
    return " y ".join([", ".join(partes[:-1]), partes[-1]] if len(partes) > 1 else partes)


def ficha(i, o):
    donde = ", ".join(x for x in (md(o.get("empresa")), lugar(o)) if x)
    lineas = [f"**{i}. [{md(o['puesto'])}]({o['url']})**", donde,
              " · ".join(x for x in (cuando(o), md(o.get("sueldo"))) if x), f"Encaja: {encaja(o)}."]
    if piden(o):
        lineas.append(f"Piden: {piden(o)}.")
    return "\n".join(lineas)


def prioridad(o):
    motivos = o.get("motivos") or []
    cerca = "region preferida" in motivos or "remoto" in motivos
    return bool(o.get("externo")), not cerca, -o.get("puntaje", 0)


def elegir(ofertas, anteriores):
    """[(título, ofertas)] en el orden en que conviene leerlas."""
    grupos = destacadas.separar(ofertas, anteriores)
    cierran, nuevas, resto = (sorted((o for o in g if not ALTA_DIRECCION.search(o["puesto"])),
                                     key=prioridad) for g in grupos)
    del_sector = [o for o in nuevas if not o.get("externo")]
    otras = [o for o in nuevas if o.get("externo")]
    primero = sorted(cierran[:4], key=lambda o: o["cierra"])    # lo que vence antes, arriba
    secciones = [("Postula primero", primero), ("Nuevas para ti", del_sector[:6]),
                 ("Remotas o híbridas en otros rubros", otras[:3])]
    if len(del_sector) < 3:
        secciones.append(("Siguen abiertas y te calzan", resto[:4]))
    return [(t, g) for t, g in secciones if g], len(cierran), len(nuevas), resto


def redactar(ofertas, anteriores):
    secciones, urgentes, nuevas, resto = elegir(ofertas, anteriores)
    elegidas = [o for _, g in secciones for o in g]
    leer = (elegidas + [o for o in resto if o not in elegidas])[:destacadas.POR_LEER]
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(destacadas.leer_completo, leer))

    plural = lambda n, uno, varios: f"{n} {uno if n == 1 else varios}"
    partes = [f"{plural(urgentes, 'oferta', 'ofertas')} de tu área "
              f"{'cierra' if urgentes == 1 else 'cierran'} en 3 días o menos" if urgentes else "",
              f"hay {plural(nuevas, 'nueva', 'nuevas')}" if nuevas else ""]
    titular = " y ".join(p for p in partes if p) or "Hoy no hay ofertas nuevas de tu área"
    out, i = [f"**{titular[0].upper()}{titular[1:]}.**"], 0
    for titulo, grupo in secciones:
        out.append(f"### {titulo}")
        for o in grupo:
            i += 1
            out.append(ficha(i, o))

    textos = [o["_texto"] for o in leer if o.get("_texto")]
    conteo = destacadas.contar_requisitos(textos)
    if len(textos) >= 10 and conteo:
        out.append("### Para potenciar tu CV")
        vistos = [(n, c) for n, c in conteo if n != "Excel" or "Excel intermedio o avanzado" not in dict(conteo)]
        out.append(f"En {len(textos)} avisos de tu área leídos hoy piden, sobre todo: "
                   + ", ".join(f"{corto(n)} ({c})" for n, c in vistos[:6]) + ".")
        frecuentes = [n for n, c in conteo if c * 10 >= len(textos)]
        hoy = frecuentes[radar.HOY.toordinal() % len(frecuentes)]
        out.append(f"**Consejo de hoy, {hoy.split(' (')[0]}:** {CONSEJOS[hoy]}")

    dueno, _, repo = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
    app = f"[Ver todas en la app]({APP.format(dueno, repo)}) · " if repo else ""
    out.append(f"---\n{app}Para no recibir más este correo, pon `\"correo_diario\": false` en "
               f"`perfil.json`." + (f" Para @{dueno}" if dueno else ""))
    return "\n\n".join(out)


def main():
    if not radar.PERFIL.get("correo_diario", True):
        return 0
    anteriores = radar.leer_anteriores(sys.argv[1]) if len(sys.argv) > 1 else []
    print(redactar(radar.leer_anteriores(), anteriores))
    return 0


if __name__ == "__main__":
    sys.exit(main())
