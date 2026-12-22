# -*- coding: utf-8 -*-
"""
Radar Minero - puntaje por perfil
---------------------------------
Compara cada oferta con perfil.json y le pone una nota de 0 a 100, con los
motivos a la vista para que se pueda auditar y corregir.

Es codigo determinista: mismas ofertas y mismo perfil -> mismo resultado.
No consulta ningun modelo, no necesita clave de API y no cuesta nada.
"""

import json
import os
import re
import unicodedata

AQUI = os.path.dirname(os.path.abspath(__file__))
RUTA_PERFIL = os.path.join(AQUI, "perfil.json")


def sin_tildes(s):
    s = unicodedata.normalize("NFD", str(s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def cargar_perfil():
    try:
        with open(RUTA_PERFIL, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"  ! No se pudo leer perfil.json ({e}); se omite el puntaje")
        return None


# --- el mismo puesto con otros nombres
# Cada empresa titula a su manera: "Asistente de Nominas", "Analista de
# Remuneraciones" y "Asistente de Planillas" son el mismo trabajo. Un area se
# activa solo si perfil.json la menciona, en los cargos o en las palabras clave.
# Todo va sin tildes y en singular, porque asi se comparan los textos.
AREAS = {
    "recursos humanos": [
        "recurso humano", "rrhh", "rr hh", "gestion humana", "talento humano",
        "gestion del talento", "atraccion de talento", "adquisicion de talento",
        "capital humano", "gestion de persona", "gestor de persona"],
    "administracion de personal": [
        "administracion de personal", "administrador de personal",
        "coordinador de personal", "control de asistencia", "tareador", "tareo"],
    "planillas": [
        # con contexto: "sueldo 3600 y planilla" es un beneficio, no el puesto
        "de planilla", "personal y planilla", "laboral y planilla",
        "remuneracion y planilla", "contrato y planilla", "de nomina", "y nomina",
        "de remuneracion", "y remuneracion", "de compensacion"],
    "administracion": [
        "administrativo", "administrativa", "asistente de administracion",
        "auxiliar de administracion", "analista de administracion",
        "coordinador de administracion", "jefe de administracion",
        "supervisor de administracion", "practicante de administracion",
        "practicante profesional de administracion"],
    "relaciones laborales": [
        "relacion industrial", "relacion laboral"],
    "bienestar social": [
        "bienestar", "asistente social", "asistenta social", "trabajador social",
        "trabajadora social", "trabajador a social"],
    "seleccion de personal": [
        "seleccion de personal", "analista de seleccion", "asistente de seleccion",
        "reclutamiento", "reclutador", "reclutadora"],
    "campamento": [
        "supervisor de campamento", "administrador de campamento",
        "jefe de campamento", "asistente de campamento",
        "coordinador de campamento", "residente de campamento"],
    "servicios generales": [
        # hoteleria solo con mando: "auxiliar de hoteleria" es limpieza
        "servicio general", "facility", "facilitie", "supervisor de hoteleria",
        "supervisora de hoteleria", "administrador de hoteleria",
        "coordinador de hoteleria", "jefe de hoteleria"],
    "contratos": [
        "administrador de contrato", "administracion de contrato",
        "administradora de contrato"],
}

# "planilla completa" o "bono + sodexo" son beneficios del aviso, no el puesto
BENEFICIOS = re.compile(
    r"\b(?:en |ingreso a |ingresas a )?planilla (?:completa|general|directa|desde|"
    r"1er|primer|mas|\+)[^/|]*|\ben planilla\b|\bingreso a planilla\b|"
    r"(?:\+|\bbonos?|\btarjeta|\bvales?|\bcon)[ y+]*sodexo\b")


# puestos de labor manual: compartir el area no los vuelve administrativos
MANUAL = re.compile(r"\b(?:operario|operaria|ayudante|peon|maestro|operador)\b")


def raiz(s):
    """Texto comparable: sin tildes, sin signos y cada palabra en singular."""
    out = []
    for w in re.findall(r"[a-z0-9]+", sin_tildes(s)):
        if len(w) > 5 and w.endswith("es") and w[-3] in "lnrd":
            w = w[:-2]          # relaciones -> relacion, operadores -> operador
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]          # planillas -> planilla
        out.append(w)
    return " ".join(out)


def sin_beneficios(titulo):
    return BENEFICIOS.sub(" ", sin_tildes(titulo))


def contiene(frase, texto):
    """Palabras completas: 'medico' no debe saltar dentro de 'paramedico'."""
    return bool(frase) and f" {frase} " in f" {texto} "


def areas_del_perfil(perfil):
    """Areas de AREAS que el perfil menciona de alguna forma."""
    pide = [raiz(c) for c in perfil.get("cargos_que_busco", [])
            + perfil.get("palabras_clave_extra", [])]
    return {a: terminos for a, terminos in AREAS.items()
            if any(contiene(t, p) or p == raiz(a) for t in terminos for p in pide)}


def detector_afin(perfil, genericos=True):
    """Devuelve una funcion titulo -> bool: es uno de los cargos buscados, o de
    la misma area? La usa el descargador para no botar avisos que te sirven.
    Con genericos=False no bastan "practicante" o "trainee" sin decir de que."""
    cargos = [raiz(c) for c in perfil.get("cargos_que_busco", [])
              if genericos or not GENERICO.search(sin_tildes(c))]
    terminos = [t for ts in areas_del_perfil(perfil).values() for t in ts]

    def afin(titulo):
        t = raiz(sin_beneficios(titulo))
        return any(contiene(c, t) for c in cargos) or (
            not MANUAL.search(t) and any(contiene(x, t) for x in terminos))
    return afin


# cargos que por si solos no dicen de que area es el puesto
GENERICO = re.compile(r"practicante|practicas|trainee|becario|"
                      r"^asistente$|^auxiliar$|^analista$|^coordinador$")


def puntuar(ofertas, perfil):
    """Nota 0-100 por oferta + los motivos que la explican."""
    # se guarda (texto comparable, texto tal como lo escribio el usuario)
    cargos = [(raiz(c), sin_tildes(c)) for c in perfil.get("cargos_que_busco", [])]
    extras = [(raiz(c), sin_tildes(c)) for c in perfil.get("palabras_clave_extra", [])]
    fuera = [(raiz(c), sin_tildes(c)) for c in perfil.get("cargos_que_no_me_sirven", [])]
    areas = areas_del_perfil(perfil)
    regiones = [sin_tildes(r) for r in perfil.get("regiones_preferidas", [])]
    solo_con_cierre = bool(perfil.get("solo_con_fecha_de_cierre"))

    for o in ofertas:
        puesto = raiz(sin_beneficios(o.get("puesto", "")))
        texto = " ".join([puesto, raiz(o.get("empresa", "")),
                          raiz(sin_beneficios(o.get("resumen", "")))])
        n, motivos = 0, []

        # el cargo es lo que mas pesa
        aciertos = [c for k, c in cargos if contiene(k, puesto)]
        hits_extra = [c for k, c in extras if contiene(k, texto)]
        misma_area = [] if MANUAL.search(puesto) else [
            a for a, terminos in areas.items()
            if any(contiene(t, puesto) for t in terminos)]
        # "practicante profesional" o "trainee" no dicen de que es la practica:
        # sin una senal del area, valen la mitad que un cargo concreto
        concretos = [c for c in aciertos if not GENERICO.search(c)]
        if concretos:
            n += min(45, 30 + 5 * (len(concretos) - 1))
            motivos.append("cargo: " + concretos[0])
        elif misma_area:
            # mismo trabajo con otro titulo: casi tanto como el cargo exacto
            n += 26
            motivos.append("misma area: " + misma_area[0])
        elif aciertos:
            if hits_extra:
                n += 28
                motivos.append("practica del area: " + aciertos[0])
            else:
                n += 14
                motivos.append("cargo generico: " + aciertos[0])

        # palabras del rubro que domina el perfil
        if hits_extra:
            n += min(15, 6 * len(hits_extra))
            motivos.append("afin: " + ", ".join(hits_extra[:3]))

        # region preferida; lo remoto se hace desde cualquier parte
        if o.get("modalidad") == "Remoto":
            n += 10
            motivos.append("remoto")
        elif sin_tildes(o.get("region", "")) in regiones:
            n += 10
            motivos.append("region preferida")

        # portal oficial de la empresa: postulacion directa, mas confiable
        if o.get("oficial"):
            n += 8
            motivos.append("portal oficial")

        # fecha de cierre confirmada por el portal
        if o.get("cierra_exacta"):
            n += 4
            motivos.append("cierre confirmado")

        # urgencia: si cierra pronto conviene verla ya
        d = o.get("dias")
        if d is not None:
            if d <= 3:
                n += 12
                motivos.append("cierra en %d dia(s)" % d)
            elif d <= 7:
                n += 7
                motivos.append("cierra esta semana")
            elif d <= 15:
                n += 3
        elif solo_con_cierre:
            n -= 15
            motivos.append("sin fecha de cierre")

        # practicas: solo suman si el perfil las busca
        if "practicas" in (o.get("cats") or []):
            if any("practicante" in c or "trainee" in c for _, c in cargos):
                n += 6
                motivos.append("programa de formacion")

        # cargos que el perfil descarta explicitamente
        descarta = [c for k, c in fuera if contiene(k, puesto)]
        if descarta:
            n -= 40
            motivos.append("fuera de perfil: " + descarta[0])

        o["puntaje"] = max(0, min(100, n))
        o["motivos"] = motivos
    return ofertas


def aplicar(ofertas):
    """Devuelve (ofertas puntuadas, resumen para la bitacora)."""
    perfil = cargar_perfil()
    if not perfil:
        return ofertas, None
    ofertas = puntuar(ofertas, perfil)
    # el conteo mira solo el sector: el Estado y lo remoto de otros rubros van aparte
    sector = [o for o in ofertas if not o.get("estatal") and not o.get("externo")]
    encajan = sum(1 for o in sector if o.get("puntaje", 0) >= 25)
    return ofertas, "%d ofertas del sector puntuadas, %d encajan con tu perfil" % (
        len(sector), encajan)
