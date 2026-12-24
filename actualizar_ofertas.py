# -*- coding: utf-8 -*-
"""
Radar Minero - actualizador de ofertas
--------------------------------------
Descarga ofertas VIGENTES de minería, contratistas mineras, hidrocarburos y
energía en Perú, con su fecha de publicación y su fecha de cierre real, y
escribe 'ofertas.js' al costado de radar_minero_1.html.

Fuentes:
  1. Computrabajo     - pasa páginas mientras traigan avisos del sector
  2. Bumeran          - el área Minería, Petróleo y Gas completa
  3. LinkedIn         - avisos de los últimos 30 días
  4. Portales oficiales - HiringRoom (Cerro Verde, Chinalco, Poderosa, Aenza...),
                        SuccessFactors (Buenaventura, Antamina), Southern y ENGIE,
                        con enlace directo al formulario donde se sube el CV
  5. Empleos Minería  - portal dedicado sólo al sector
  6. PeruTrabajos     - convocatorias del Estado con fecha de cierre
  7. El Paisano       - convocatorias del Estado y privadas

Además de lo del sector, trae trabajos remotos o híbridos del área que indica
perfil.json aunque la empresa sea de otro rubro (van en su propia pestaña).

Uso:   python actualizar_ofertas.py
       (o doble clic en "Actualizar ofertas.bat")
"""

import concurrent.futures as cf
import gzip
import html as htmlmod
import http.client
import itertools
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

import agente

# --- SSL: usa el almacén de certificados de Windows (necesario tras proxy corporativo)
try:
    import truststore
    CTX = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
except Exception:
    CTX = ssl.create_default_context()
    if os.name == "nt":     # Windows tras un proxy corporativo, sin truststore
        CTX.check_hostname = False
        CTX.verify_mode = ssl.CERT_NONE

CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
# Bumeran sólo entrega el listado ya renderizado a los rastreadores de buscadores
BOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"

BASE_CT = "https://pe.computrabajo.com"
BASE_BM = "https://www.bumeran.com.pe"
AQUI = os.path.dirname(os.path.abspath(__file__))

# ----------------------------------------------------------------- utilidades


# por qué falló cada portal; va a la bitácora para no confundir
# "no hay ofertas" con "no se pudo entrar"
ERRORES = {}


def anotar_error(fuente, e):
    if isinstance(e, urllib.error.HTTPError):
        motivo = f"HTTP {e.code}"
    else:
        motivo = str(getattr(e, "reason", None) or e or type(e).__name__)[:60]
    ERRORES.setdefault(fuente, []).append(motivo)


def get(url, timeout=35, ua=CHROME, intentos=3, datos=None, cabeceras=None):
    """Descarga con reintentos: un corte de un segundo o un "espera un momento"
    del portal (429/5xx) no debe dejar fuera toda una búsqueda."""
    for n in range(intentos):
        try:
            return _get(url, timeout, ua, datos, cabeceras)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or n == intentos - 1:
                raise
        except (OSError, EOFError, http.client.HTTPException):
            if n == intentos - 1:
                raise
        time.sleep(2 * (n + 1))


def _get(url, timeout, ua, datos=None, cabeceras=None):
    # pedir gzip es clave: el JSON de El Paisano pesa 6 MB sin comprimir
    # (baja en ~4 s comprimido; sin comprimir se pasaba del tiempo limite)
    req = urllib.request.Request(url, data=datos, headers={
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-PE,es;q=0.9",
        "Accept-Encoding": "gzip",
        **(cabeceras or {}),
    })
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data.decode("utf-8", "replace")


def limpiar(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = htmlmod.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def slug(s):
    s = s.lower()
    for a, b in zip("áéíóúüñ", "aeiouun"):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


HOY = date.today()

# las búsquedas también salen de perfil.json: antes sólo se buscaban palabras
# del sector y los cargos que te interesan aparecían de casualidad
PERFIL = agente.cargar_perfil() or {}
CARGOS = [c for c in PERFIL.get("cargos_que_busco", []) if str(c).strip()]
es_afin = agente.detector_afin(PERFIL)
# sin "practicante" ni "trainee" a secas: fuera del sector no dicen de qué área son
es_de_mi_area = agente.detector_afin(PERFIL, genericos=False)
# nombres cortos de tus áreas, para buscarlas en modalidad remota o híbrida
AREAS_FLEX = [a for a in agente.areas_del_perfil(PERFIL) if a != "campamento"]


def intercalar(listas):
    """Uno de cada búsqueda por turno: si hay que cortar, el corte se reparte
    entre todas y no se lleva enteras a las últimas."""
    return [x for fila in itertools.zip_longest(*listas) for x in fila if x is not None]


RE_LD = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)


def dias_hasta(iso):
    try:
        return (datetime.strptime(iso, "%Y-%m-%d").date() - HOY).days
    except Exception:
        return None


REL = [
    (r"(\d+)\s*minuto", 0), (r"(\d+)\s*hora", 0), (r"ayer", 1),
    (r"(\d+)\s*d[íi]a", 1), (r"(\d+)\s*semana", 7), (r"(\d+)\s*mes", 30),
    (r"(\d+)\s*año", 365),
]


def fecha_relativa(txt):
    """'Hace 3 días' -> '2026-07-27'. Devuelve None si no reconoce."""
    t = (txt or "").lower()
    if "más de" in t:
        return None         # "hace más de 15 días" no dice cuántos
    if "hoy" in t or "minuto" in t or "hora" in t:
        return HOY.isoformat()
    if "ayer" in t:
        return (HOY - timedelta(days=1)).isoformat()
    for pat, mult in REL:
        m = re.search(pat, t)
        if m and m.groups():
            return (HOY - timedelta(days=int(m.group(1)) * mult)).isoformat()
    return None


MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8,
         "set": 9, "sep": 9, "oct": 10, "nov": 11, "dic": 12}


def fecha_iso(txt):
    """'20 dic 2026', '29/12/2026' o '2026-12-29T…' -> '2026-12-29'."""
    t = (txt or "").strip().lower()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return m.group(0)
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.search(r"(\d{1,2})\s+(?:de\s+)?([a-z]{3})[a-z.]*\s+(?:de\s+)?(\d{4})", t)
    if m and m.group(2) in MESES:
        return f"{m.group(3)}-{MESES[m.group(2)]:02d}-{int(m.group(1)):02d}"
    return None


def guardar_descripcion(of, it):
    """El resumen corto va a la página; el texto completo sólo sirve para
    decidir si el aviso es del sector y no se guarda en ofertas.js."""
    desc = limpiar(it.get("description", ""))
    if desc:
        of["resumen"] = desc[:400]
        of["_texto"] = desc


# id -> aviso ya abierto en una corrida anterior y todavía vigente
CONOCIDAS = {}


def leer_detalles(ofertas, leer, tope, hilos):
    """Abre los avisos para conocer su fecha de cierre real.

    Los que ya se abrieron otro día se reutilizan, así el tope se gasta sólo en
    los nuevos y los portales reciben muchas menos visitas. Los que pasan del
    tope igual se muestran, con cierre estimado, y se abren en la próxima."""
    nuevos = []
    for of in ofertas:
        previo = CONOCIDAS.get(of["id"])
        if not previo:
            nuevos.append(of)
            continue
        for k in ("puesto", "empresa", "ubicacion", "publicado", "cierra",
                  "cierra_exacta", "resumen", "modalidad"):
            if previo.get(k):
                of[k] = previo[k]
        of["_sector"] = not (previo.get("externo") or previo.get("estatal"))
    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        list(ex.map(leer, nuevos[:tope]))
    return ofertas


def avisos_en_lista(html):
    """Los JobPosting que vienen dentro de un ItemList schema.org."""
    for blk in RE_LD.findall(html):
        try:
            d = json.loads(blk)
        except Exception:
            continue
        for it in (d.get("itemListElement") or []) if isinstance(d, dict) else []:
            it = it.get("item", it) if isinstance(it, dict) else {}
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                yield it


def job_posting(html):
    """Extrae el bloque schema.org JobPosting de una página, si existe."""
    for blk in RE_LD.findall(html):
        try:
            d = json.loads(blk)
        except Exception:
            continue
        items = d.get("@graph", [d]) if isinstance(d, dict) else (d if isinstance(d, list) else [])
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                return it
    return None


# ------------------------------------------------------- clasificación sector

# Los tokens cortos van con \b: sin él, 'epc' casa dentro de "recEPCionista",
# 'ares' dentro de "VARESina" y 'orica' dentro de "histORICA".
MINERAS = (r"southern|cerro verde|antamina|las bambas|\bmmg\b|buenaventura|poderosa|quellaveco|"
           r"anglo american|\bnexa\b|minsur|marcobre|mina justa|volcan|antapaccay|glencore|hudbay|"
           r"chinalco|yanacocha|gold fields|hochschild|shougang|consorcio minero|\bmarsa\b|alpayana|"
           r"compa[nñ]ia minera|minera |miner[íi]a |mining|\bares\b|raura|milpo|catalina huanca|"
           r"coimolache|santa luisa|el brocal|sierra metals|pan american|bateas|fidami|condestable|"
           r"veta dorada|lincuna|lumina copper|\bla arena\b|zijin|boroo|shouxin|kolpa|retamas|"
          r"titan del peru|sol de los andes")

CONTRATISTAS = (r"stracon|\baesa\b|san mart[ií]n contratistas|\bjjc\b|cosapi|aenza|mota-engil|"
                r"ferrey|komatsu|\biesa\b|zicsa|sodexo|newrest|\bsgs\b|bureau veritas|\bransa\b|"
                r"unimaq|servosa|contratistas|contratista|\bepc\b|\btumi\b|robocon|opemin|opermin|"
                r"conymin|geodrill|redrilsa|explomin|master drilling|conmin|\bhlc\b|\bdsi\b|"
                r"\borica\b|famesa|\bexsa\b|enaex|confipetrol|techint|sacyr|resemin|\bhaug\b|"
                r"\bimco\b|serminas|epiroc|metso|rock drill|raise boring|tecsur|salfacorp|"
                r"aptim|giser corp|explosivos")

ENERGIA = (r"repsol|pluspetrol|petroper|petroperu|peru lng|\bsavia\b|\bgmp\b|c[áa]lidda|calidda|"
           r"engie|kallpa|orygen|statkraft|isa rep|luz del sur|celepsa|osinergmin|\benel\b|"
           r"petrolera|hidrocarburos|gas natural|refiner|energ[íi]a|termochilca|\bfenix\b|"
           r"lima gas|hunt oil|\bcnpc\b|frontera energy|olympic|distriluz|hidrandina|electroperu")

PRACTICAS = ("practicante|pr[áa]cticas|preprofesional|pre profesional|pre-profesional|"
             "trainee|graduate|graduados|becario|semillero|j[óo]venes profesionales|"
             "programa de talento|aprendiz|intern\\b|internship|"
             "profesional en entrenamiento")

# señales explícitas del sector (no "eléctrico" a secas: eso lo pide cualquier rubro)
SECTOR = (r"miner[íio]|\bmina\b|\bminas\b|planta concentradora|concentradora|geolog|"
          r"metalurg|perforaci[óo]n diamantina|voladura|volquete|campamento|socavon|"
          r"socav[óo]n|tajo abierto|subterr[áa]nea|relavera|chancado|petr[óo]le|"
          r"hidrocarbur|refiner[íi]a|gas natural|oil\s*&?\s*gas|planta de gas|lote petrolero|"
          r"generaci[óo]n el[ée]ctrica|hidroel[ée]ctrica|subestaci[óo]n|transmisi[óo]n el[ée]ctrica|"
          r"unidad minera|\bu\.?m\.?\b|14x14|14 x 14|20x10|10x10|7x7")
# 'ssoma' quedó fuera a propósito: lo pide cualquier rubro (avícolas, vidrio...)


def clasificar(titulo, empresa, extra=""):
    """Clasifica por título + empresa. La descripción NO decide categoría:
    mencionar 'bachiller' en el texto no convierte un aviso en práctica."""
    fuerte = titulo_y_empresa({"puesto": titulo, "empresa": empresa})
    cats = []
    if re.search(PRACTICAS, titulo.lower()):
        cats.append("practicas")
    if re.search(ENERGIA, fuerte):
        cats.append("energia")
    if re.search(MINERAS, fuerte):
        cats.append("minera")
    if re.search(CONTRATISTAS, fuerte):
        cats.append("contratista")
    if not cats:
        cats.append("sector")
    return cats


# Cada región con los lugares que la delatan cuando el aviso no la nombra.
# Se compara sin tildes y por palabra completa: antes "Huancavelica" caía en
# "Ica" (huancavel-ICA) y "Apurimac" sin tilde terminaba en "Otras".
REGIONES = {
    "Huancavelica": ["huancavelica", "lircay"],
    "Arequipa": ["arequipa", "chala", "caraveli", "caylloma", "mollendo", "orcopampa"],
    "Moquegua": ["moquegua", "ilo", "cuajone", "quellaveco", "torata"],
    "Tacna": ["tacna", "toquepala", "ilabaya"],
    "Cusco": ["cusco", "cuzco", "espinar", "chumbivilcas", "camisea", "quillabamba"],
    "Apurímac": ["apurimac", "cotabambas", "challhuahuacho", "abancay", "andahuaylas",
                 "chalhuanca", "las bambas"],
    "Puno": ["puno", "juliaca", "san rafael", "melgar"],
    "Áncash": ["ancash", "huaraz", "chimbote", "huarmey", "san marcos", "antamina"],
    "Cajamarca": ["cajamarca", "hualgayoc", "bambamarca", "tantahuatay"],
    "Junín": ["junin", "huancayo", "la oroya", "morococha", "tarma", "ticlio",
              "san cristobal", "toromocho", "yauli"],
    "La Libertad": ["la libertad", "trujillo", "pataz", "parcoy", "huamachuco", "pacasmayo"],
    "Ica": ["ica", "pisco", "chincha", "nasca", "nazca", "marcona"],
    "Piura": ["piura", "talara", "sechura", "paita", "sullana"],
    "Pasco": ["pasco", "chungar", "huayllay", "oxapampa"],
    "Ayacucho": ["ayacucho", "huamanga", "lucanas", "parinacochas"],
    "Callao": ["callao", "ventanilla"],
    "Loreto": ["loreto", "iquitos"],
    "Ucayali": ["ucayali", "pucallpa"],
    "Madre de Dios": ["madre de dios", "puerto maldonado"],
    "Huánuco": ["huanuco", "tingo maria"],
    "Lambayeque": ["lambayeque", "chiclayo"],
    "Amazonas": ["amazonas", "bagua", "chachapoyas"],
    "San Martín": ["san martin", "tarapoto", "moyobamba", "rioja"],
    "Tumbes": ["tumbes", "zorritos"],
    "Lima": ["lima", "san isidro", "miraflores", "surco", "santiago de surco", "san borja",
             "ate", "chorrillos", "lurin", "lurigancho", "san juan de lurigancho",
             "villa el salvador", "la molina", "san miguel", "magdalena", "jesus maria",
             "lince", "surquillo", "los olivos", "comas", "independencia", "puente piedra",
             "san martin de porres", "santa anita", "el agustino", "la victoria",
             "barranco", "pueblo libre", "rimac", "chilca", "canete", "huarochiri",
             "huacho", "huaral", "oyon", "cajamarquilla", "villa maria del triunfo",
             "san juan de miraflores", "pachacamac", "cieneguilla", "chaclacayo"],
}
_LUGARES = sorted(((lugar, reg) for reg, ls in REGIONES.items() for lugar in ls),
                  key=lambda x: -len(x[0]))
_NOMBRES = {agente.sin_tildes(r) for r in REGIONES} | {"cuzco"}

# LinkedIn y algunos portales cuelan plazas de otras filiales del grupo
OTRO_PAIS = re.compile(r"\b(?:ecuador|colombia|bolivia|argentina|mexico|brasil|brazil|"
                       r"santiago de chile|, chile|panama|espana|spain)\b")


def region_de(*textos):
    """Primera región reconocible, mirando cada texto en orden (ubicación
    primero, título después). Dentro de un texto manda el nombre de la región;
    si no aparece, el primer lugar conocido (distrito, ciudad o unidad)."""
    for txt in textos:
        t = " ".join(re.findall(r"[a-z0-9]+", agente.sin_tildes(txt)))
        hallados = []
        for lugar, reg in _LUGARES:
            m = re.search(rf"\b{lugar}\b", t)
            if m:
                hallados.append((lugar not in _NOMBRES, m.start(), reg))
                t = t[:m.start()] + "|" * len(lugar) + t[m.end():]
        if hallados:
            return min(hallados)[2]
    return ""


# ------------------------------------------------------------------ modalidad

# "Remoto" a secas engaña en este rubro: hay zonas remotas, equipos a control
# remoto y centrales híbridas. Sólo cuenta si habla de la forma de trabajar.
OTRA_COSA = re.compile(
    r"\b(?:control|mando|equipos?|scoop|sensor(?:es)?|sensoramiento|operacion(?:es)?|"
    r"operador(?:es)?|zonas?|lugar(?:es)?|acceso|monitoreo|soporte|asistencia|centro|unidad|"
    r"ubicacion|locacion|central|planta|sistema|energia|camion|vehiculo|motor|parque|"
    r"generacion|no|no es|no hay|no aplica|sin)\s+(?:de\s+|en\s+|trabajo\s+|modalidad\s+)?$")
FORMA_DE_TRABAJO = re.compile(
    r"modalidad|trabaj|jornada|esquema|formato|modelo|regimen|horario|puesto|posicion|"
    r"labor|100\s?%|totalmente|completamente|\bdias?\b")
HIBRIDO = r"\bhibrid[oa]\b|\bsemi-?\s?presencial\b|\bpresencial y remoto\b|\bremoto y presencial\b"
REMOTO = r"\bremot[oa]\b|\bremote\b"
REMOTO_CLARO = r"\bteletrabajo\b|\bhome\s?-?office\b|\bdesde (?:tu |su |la )?(?:casa|hogar|domicilio)\b"


def menciona(patron, texto, en_titulo=False, claro=False):
    for m in re.finditer(patron, texto):
        antes = texto[max(0, m.start() - 45):m.start()]
        if not OTRA_COSA.search(antes) and (
                en_titulo or claro or FORMA_DE_TRABAJO.search(antes)):
            return True
    return False


def modalidad_de(of):
    """'Remoto', 'Híbrido' o '' (presencial, o el aviso no lo dice)."""
    titulo = agente.sin_tildes(of.get("puesto"))
    if agente.MANUAL.search(titulo):
        return ""           # "ayudante soldador, remoto" es un error del aviso
    texto = agente.sin_tildes(of.get("_texto") or of.get("resumen"))
    declarada = of.get("modalidad") or ""
    if menciona(HIBRIDO, titulo, en_titulo=True) or menciona(HIBRIDO, texto):
        return "Híbrido"
    if declarada in ("Presencial", "Híbrido"):
        return declarada if declarada == "Híbrido" else ""
    if declarada == "Remoto" or menciona(REMOTO, titulo, en_titulo=True) \
            or menciona(REMOTO, texto) or menciona(REMOTO_CLARO, f"{titulo} . {texto}", claro=True):
        # el portal dice "remoto" pero el título o el texto piden ir algunos días
        presencial = r"\bpresencial(?:es)?\b"
        va_unos_dias = menciona(presencial, titulo, en_titulo=True) or menciona(presencial, texto)
        return "Híbrido" if va_unos_dias else "Remoto"
    return ""


def externo_util(of):
    """Remoto o híbrido de tu área aunque la empresa no sea del sector. Va en su
    propia pestaña; se apaga con incluir_remotos_de_otros_rubros en perfil.json."""
    return bool(PERFIL.get("incluir_remotos_de_otros_rubros", True)
                and es_de_mi_area(of.get("puesto", ""))
                and not re.search(RUIDO, titulo_y_empresa(of))
                and modalidad_de(of))


# ------------------------------------------------------------- 1 COMPUTRABAJO

CONSULTAS_CT = [
    # sector
    "mineria", "minera", "mina", "unidad-minera", "contratista-minero",
    "campamento-minero", "planta-concentradora", "geologia", "metalurgia",
    "mantenimiento-mina", "operario-mina", "topografia-mina", "perforacion",
    # hidrocarburos y energía
    "hidrocarburos", "petroleo", "gas-natural", "refineria", "energia",
    "planta-de-gas", "generacion-electrica", "petrolero", "oil-and-gas",
    "lote-petrolero", "perforacion-petrolera", "gasoducto", "oleoducto",
    "grifo", "combustibles", "glp", "gnv", "central-termica", "hidroelectrica",
    "subestacion-electrica", "energias-renovables", "instrumentista",
    "operador-de-planta", "mantenimiento-electromecanico",
    # administrativo del sector
    "seguridad-y-salud-ocupacional-mineria", "medio-ambiente-mineria",
    "recursos-humanos-mineria", "administracion-mineria", "logistica-mineria",
    # programas de formación
    "practicante-mineria", "practicas-preprofesionales", "practicas-profesionales",
    "practicante-ingenieria", "practicante", "trainee", "programa-de-graduados",
]

RE_ART = re.compile(r"<article[^>]*class=\"box_offer[^\"]*\"[^>]*data-id='([^']+)'(.*?)</article>", re.S)
RE_TIT = re.compile(r"<h2[^>]*>\s*<a[^>]*href=\"([^\"#]+)[^\"]*\"[^>]*>(.*?)</a>", re.S)
RE_EMP = re.compile(r"<a class=\"fc_base t_ellipsis\"[^>]*>(.*?)</a>", re.S)
RE_UBI = re.compile(r"<p class=\"fs16 fc_base mt5\">\s*<span class=\"mr10\">(.*?)</span>", re.S)
RE_FEC = re.compile(r"<p class=\"fs13 fc_aux mt15\">(.*?)</p>", re.S)
RE_MOD = re.compile(r"<span class=\"icon i_home(_office)?[^\"]*\"></span>")
RE_SAL = re.compile(r"<span class=\"icon i_salary[^\"]*\"></span>\s*([^<]+)", re.S)


def ct_listado(consulta, pagina=1):
    url = f"{BASE_CT}/trabajo-de-{consulta}" + (f"?p={pagina}" if pagina > 1 else "")
    try:
        c = get(url)
    except Exception as e:
        anotar_error("Computrabajo", e)
        return []
    out = []
    for oid, cuerpo in RE_ART.findall(c):
        mt = RE_TIT.search(cuerpo)
        if not mt:
            continue
        href, titulo = mt.group(1), limpiar(mt.group(2))
        me, mu, mf = RE_EMP.search(cuerpo), RE_UBI.search(cuerpo), RE_FEC.search(cuerpo)
        ms, mm = RE_SAL.search(cuerpo), RE_MOD.search(cuerpo)
        out.append({
            "id": "ct" + oid,
            "puesto": titulo,
            "empresa": limpiar(me.group(1)) if me else "",
            "ubicacion": limpiar(mu.group(1)) if mu else "",
            "publicado": fecha_relativa(limpiar(mf.group(1)) if mf else ""),
            "sueldo": limpiar(ms.group(1)) if ms else "",
            "modalidad": ("Híbrido" if mm.group(1) else "Remoto") if mm else "",
            "url": BASE_CT + href,
            "postular": f"https://candidato.pe.computrabajo.com/candidate/apply/?oi={oid}",
            "fuente": "Computrabajo",
        })
    return out


def ct_detalle(of):
    """Abre el aviso para leer datePosted y validThrough (fecha de cierre real)."""
    try:
        c = get(of["url"], timeout=25)
    except Exception:
        return of
    it = job_posting(c)
    if not it:
        return of
    if it.get("datePosted"):
        of["publicado"] = str(it["datePosted"])[:10]
    if it.get("validThrough"):
        of["cierra"] = str(it["validThrough"])[:10]
        of["cierra_exacta"] = True
    loc = it.get("jobLocation") or {}
    addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
    reg = " ".join(str(addr.get(k, "")) for k in ("addressRegion", "addressLocality"))
    if reg.strip():
        of["ubicacion"] = limpiar(reg)
    guardar_descripcion(of, it)
    return of


def ct_busqueda(consulta, max_paginas=60):
    """Pasa páginas mientras traigan avisos útiles.

    Antes se leían siempre 2. "Minería" tiene más de 100 y en la 25 todavía 17
    de cada 20 avisos son del sector; "energía" en cambio se agota en la 4."""
    out, vistos, flojas = [], set(), 0
    for pag in range(1, max_paginas + 1):
        nuevos = [o for o in ct_listado(consulta, pag) if o["id"] not in vistos]
        if not nuevos:
            break
        vistos.update(o["id"] for o in nuevos)
        out += nuevos
        utiles = sum(1 for o in nuevos if relevante(o) or externo_util(o))
        flojas = flojas + 1 if utiles < 3 else 0
        if flojas == 2:
            break
        time.sleep(0.12)
    return out


def cosechar_computrabajo(max_detalles=900):
    """Lista todo, descarta lo que no sirve y recién ahí abre avisos.

    Antes se abrían los 700 primeros tal como salían: la mitad no era del
    sector y se botaba después, y el corte dejaba fuera a las últimas búsquedas
    (recursos humanos, administración y prácticas). El título, la empresa y la
    modalidad ya vienen en el listado, así que el descarte va antes del paso caro.
    """
    consultas = CONSULTAS_CT + [slug(c) + "-mineria" for c in CARGOS] \
        + [slug(c) for c in CARGOS] \
        + [slug(a) + modo for a in AREAS_FLEX for modo in ("-en-remoto", "-hibrido")]
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        listas = list(ex.map(ct_busqueda, dict.fromkeys(consultas)))

    vistos, seguros, flexibles, dudosos = set(), [], [], []
    for of in intercalar(listas):
        if of["id"] in vistos:
            continue
        vistos.add(of["id"])
        if relevante(of):
            seguros.append(of)
        elif externo_util(of):
            flexibles.append(of)
        elif merece_lectura(of):
            dudosos.append(of)      # sólo la descripción dirá si es del sector
    seguros.sort(key=lambda o: not es_afin(o["puesto"]))    # estable
    leer_detalles(seguros, ct_detalle, max_detalles, 8)
    leer_detalles(flexibles, ct_detalle, 250, 8)
    dudosos = dudosos[:300]
    leer_detalles(dudosos, ct_detalle, 300, 8)
    return seguros + flexibles + dudosos


# ----------------------------------------------------------------- 2 BUMERAN

# el área propia del sector: más de 1.800 avisos, se recorre completa
AREA_SECTOR_BM = "empleos-area-mineria-petroleo-y-gas.html"

AREAS_BM = [
    "empleos-area-produccion-y-manufactura.html",
    "empleos-area-ingenieria.html",
    "empleos-busqueda-mineria.html",
    "empleos-busqueda-practicante-mineria.html",
    "empleos-busqueda-hidrocarburos.html",
    "empleos-busqueda-energia.html",
    "empleos-busqueda-petroleo.html",
    "empleos-busqueda-gas-natural.html",
    "empleos-busqueda-refineria.html",
    "empleos-busqueda-planta-de-gas.html",
    "empleos-busqueda-electrica.html",
]


RE_BM = re.compile(r'<a tabindex="0" aria-labelledby="header-col-job-posting-(\d+)[^>]*?'
                   r'href="(/empleos/[^"]+)"(.*?)(?=<a tabindex="0" aria-labelledby="header-col|\Z)', re.S)


def bm_pagina(area, pag):
    """Cada tarjeta del listado ya trae todo menos la fecha de cierre."""
    c = get(f"{BASE_BM}/{area}" + (f"?page={pag}" if pag > 1 else ""), ua=BOT, timeout=30)
    out = []
    for jid, href, cuerpo in RE_BM.findall(c):
        titulo = re.search(r"<h2[^>]*>(.*?)</h2>", cuerpo, re.S)
        # h3 en orden: antigüedad, empresa, (calificación), lugar, modalidad
        datos = [limpiar(h) for h in re.findall(r"<h3[^>]*>(.*?)</h3>", cuerpo, re.S)]
        datos = [d for d in datos if not re.fullmatch(r"\d([.,]\d)?", d)] + [""] * 4
        if not titulo:
            continue
        of = {
            "id": "bm" + jid,
            "puesto": limpiar(titulo.group(1)),
            "empresa": datos[1],
            "ubicacion": datos[2],
            "publicado": fecha_relativa(datos[0]),
            "modalidad": datos[3] if datos[3] in ("Remoto", "Híbrido", "Presencial") else "",
            "url": BASE_BM + href, "postular": BASE_BM + href,
            "fuente": "Bumeran",
            # el propio aviso se inscribió en el área del sector
            "_area": area.startswith("empleos-area-mineria"),
        }
        # el párrafo más largo: los cortos son insignias ("Alta revisión de perfiles")
        desc = max(re.findall(r"<p [^>]*>(.*?)</p>", cuerpo, re.S), key=len, default="")
        if len(desc) > 60:
            guardar_descripcion(of, {"description": desc})
        out.append(of)
    return out


def bm_busqueda(area, paginas=3):
    out, vistos = [], set()
    for pag in range(1, paginas + 1):
        try:
            nuevos = [o for o in bm_pagina(area, pag) if o["id"] not in vistos]
        except Exception as e:
            anotar_error("Bumeran", e)
            break
        if not nuevos:
            break
        vistos.update(o["id"] for o in nuevos)
        out += nuevos
        time.sleep(0.2)
    return out


def bm_area_completa(max_paginas=150):
    """Recorre el área del sector entera, varias páginas a la vez."""
    out = []
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        for ini in range(1, max_paginas + 1, 8):
            bloque = []
            for t in [ex.submit(bm_pagina, AREA_SECTOR_BM, p) for p in range(ini, ini + 8)]:
                try:
                    bloque.append(t.result())
                except Exception as e:
                    anotar_error("Bumeran", e)
            out += [o for pagina in bloque for o in pagina]
            if not bloque or not bloque[-1]:
                break
    return out


def bm_detalle(of):
    try:
        c = get(of["url"], ua=BOT, timeout=25)
    except Exception:
        return of
    it = job_posting(c)
    if not it:
        return of
    if it.get("title"):
        of["puesto"] = limpiar(it["title"])
    if it.get("datePosted"):
        of["publicado"] = str(it["datePosted"])[:10]
    if it.get("validThrough"):
        of["cierra"] = str(it["validThrough"])[:10]
        of["cierra_exacta"] = True
    org = it.get("hiringOrganization") or {}
    if isinstance(org, dict) and org.get("name"):
        of["empresa"] = limpiar(org["name"])
    guardar_descripcion(of, it)
    return of


def cosechar_bumeran(max_detalles=600):
    areas = AREAS_BM + [f"empleos-busqueda-{slug(c)}-mineria.html" for c in CARGOS] \
        + [f"empleos-modalidad-{modo}-busqueda-{slug(a)}.html"
           for a in AREAS_FLEX for modo in ("hibrido", "remoto")]
    listas = [bm_area_completa()]
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        listas += list(ex.map(bm_busqueda, dict.fromkeys(areas)))
    unicos = {}
    for of in itertools.chain(*listas):
        unicos.setdefault(of["id"], of)     # el área completa va primero
    utiles = [o for o in unicos.values()
              if relevante(o) or externo_util(o) or merece_lectura(o)]
    utiles.sort(key=lambda o: not es_afin(o["puesto"]))     # estable
    return leer_detalles(utiles, bm_detalle, max_detalles, 6)


# ---------------------------------------------------------------- 3 LINKEDIN

CONSULTAS_LI = [
    # minería
    "minería", "practicante minería", "trainee minería", "contratista minero",
    "planta concentradora", "prácticas preprofesionales", "programa de graduados",
    # hidrocarburos y energía
    "hidrocarburos", "petróleo y gas", "oil and gas", "refinería", "gas natural",
    "energía", "generación eléctrica", "energías renovables", "instrumentista",
    "planta de gas", "practicante energía",
]

RE_LI = re.compile(r"<div class=\"base-card[^\"]*\"[^>]*data-entity-urn=\"urn:li:jobPosting:(\d+)\"(.*?)(?=<div class=\"base-card|\Z)", re.S)
RE_LI_URL = re.compile(r"class=\"base-card__full-link\"[^>]*href=\"([^\"?]+)", re.S)
RE_LI_TIT = re.compile(r"class=\"[^\"]*base-search-card__title\"[^>]*>(.*?)</h3>", re.S)
RE_LI_EMP = re.compile(r"class=\"[^\"]*base-search-card__subtitle\"[^>]*>(.*?)</h4>", re.S)
RE_LI_UBI = re.compile(r"class=\"job-search-card__location\"[^>]*>(.*?)</span>", re.S)
RE_LI_FEC = re.compile(r"datetime=\"(\d{4}-\d{2}-\d{2})\"", re.S)
GEOID_PERU = "102927786"


def _li_es_peru(ubic):
    if re.search(r"\bper[uú]\b", (ubic or "").lower()):
        return True
    return region_de(ubic) != ""


RE_LI_DESC = re.compile(r"class=\"[^\"]*show-more-less-html__markup[^\"]*\"[^>]*>(.*?)</div>", re.S)


def li_detalle(of):
    """Lee la descripción: el listado sólo trae título y empresa."""
    try:
        c = get("https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/" + of["id"][2:],
                timeout=25)
    except Exception as e:
        anotar_error("LinkedIn", e)
        return of
    m = RE_LI_DESC.search(c)
    if m:
        guardar_descripcion(of, {"description": m.group(1)})
    return of


def li_tarjeta(jid, cuerpo):
    mt, me = RE_LI_TIT.search(cuerpo), RE_LI_EMP.search(cuerpo)
    mu, mf = RE_LI_UBI.search(cuerpo), RE_LI_FEC.search(cuerpo)
    mur = RE_LI_URL.search(cuerpo)
    ubic = limpiar(mu.group(1)) if mu else ""
    if not mt or not _li_es_peru(ubic):
        return None
    enlace = mur.group(1) if mur else f"https://www.linkedin.com/jobs/view/{jid}"
    return {
        "id": "li" + jid,
        "puesto": limpiar(mt.group(1)),
        "empresa": limpiar(me.group(1)) if me else "",
        "ubicacion": ubic,
        "publicado": mf.group(1) if mf else None,
        "url": enlace, "postular": enlace,
        "fuente": "LinkedIn",
    }


def li_busqueda(consulta, tope, freno):
    """Una búsqueda, página por página, mientras traiga avisos útiles.

    'freno' lo comparten todas: cuenta fallos seguidos y, si llega a 3, el
    portal nos está limitando y se deja de insistir."""
    out, start, flojas = [], 0, 0
    while start < tope and flojas < 2 and freno["fallos"] < 3:
        u = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
             f"?keywords={urllib.parse.quote(consulta)}&location={urllib.parse.quote('Perú')}"
             f"&geoId={GEOID_PERU}&f_TPR=r2592000&start={start}")
        try:
            hallados = RE_LI.findall(get(u, timeout=25))
            freno["fallos"] = 0
        except Exception as e:
            anotar_error("LinkedIn", e)
            freno["fallos"] += 1
            break
        if not hallados:
            break
        # se avanza por lo que realmente llegó: entrega 10 por página y con el
        # salto fijo de 25 se perdían los 15 del medio
        start += len(hallados)
        pagina = [o for o in (li_tarjeta(*h) for h in hallados) if o]
        out += pagina
        utiles = sum(1 for o in pagina if relevante(o) or es_afin(o["puesto"]))
        flojas = flojas + 1 if utiles < 2 else 0
        time.sleep(0.25)
    return out


def cosechar_linkedin(max_por_busqueda=100, max_detalles=150):
    """LinkedIn ignora el filtro de modalidad en su versión pública, así que lo
    remoto e híbrido se busca por palabra y se confirma leyendo el aviso."""
    busquedas = [(q, max_por_busqueda) for q in
                 CONSULTAS_LI + [f"{c} minería" for c in CARGOS]] \
        + [(f"{a} {modo}", 20) for a in AREAS_FLEX for modo in ("remoto", "híbrido")]
    freno = {"fallos": 0}
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        listas = list(ex.map(lambda b: li_busqueda(*b, freno), busquedas))
    unicos = {o["id"]: o for o in itertools.chain(*listas)}
    out = [o for o in unicos.values() if relevante(o) or merece_lectura(o)]
    # sólo se abren los de tu perfil y los dudosos: sin leerlos no se sabe si
    # son remotos ni si son del sector
    leer = [o for o in out if es_afin(o["puesto"]) or not relevante(o)]
    leer.sort(key=lambda o: not es_afin(o["puesto"]))
    if freno["fallos"] < 3:
        leer_detalles(leer, li_detalle, max_detalles, 3)
    return out


# ------------------------------------------------------- 4 PORTALES OFICIALES
# El enlace 'postular' abre directamente el formulario de la empresa donde se
# adjunta el CV. Casi todas usan HiringRoom, que tiene dos diseños: el clásico
# (/jobs) y uno nuevo (/portal/jobs). Cerro Verde se pasó al nuevo y por eso
# durante meses salió con cero avisos.

PORTALES_HR = {
    "southernperu":      "Southern Peru Copper",
    "cerroverde":        "Sociedad Minera Cerro Verde",
    "minerapoderosa":    "Compañía Minera Poderosa",
    "antapaccay":        "Glencore Antapaccay",
    "aenza":             "AENZA",
    "jjc":               "JJC Contratistas Generales",
    "tumi":              "Tumi Contratistas",
    "confipetrol":       "Confipetrol Andina",
    "ransa":             "Ransa",
    "repsol":            "Repsol Perú",
    "luzdelsur":         "Luz del Sur",
    "orygen":            "Orygen",
    "celepsa":           "Celepsa",
    "rep":               "ISA REP",
    "cementospacasmayo": "Cementos Pacasmayo",
    "unacem":            "UNACEM",
    "minerachinalco":    "Minera Chinalco Perú",
    "cmh":               "Consorcio Minero Horizonte",
    "panamericansilver": "Pan American Silver Perú",
    "laarena":           "La Arena",
    "luminacopper":      "Lumina Copper",
    "hvcontratistas":    "HV Contratistas (SalfaCorp)",
    "tecsur":            "Tecsur",
}

# empresas cuyo portal no abrió hoy: se conservan sus avisos de la vez anterior
PORTALES_CAIDOS = set()

RE_HR = re.compile(r'<a href="/jobs/get_vacancy/([0-9a-f]+)"(.*?)</a>', re.S)
RE_HR_TIT = re.compile(r'name__vacancy"?>\s*(.*?)\s*</h4>', re.S)
RE_HR_UBI = re.compile(r'hr-Location-pin[^>]*></i>\s*(.*?)\s*</span>', re.S)
RE_HR_MOD = re.compile(r'hr-Company[^>]*></i>\s*(.*?)\s*</span>', re.S)
RE_HR_EDAD = re.compile(r'Hace\s+\d+\s+\w+|\bHoy\b|\bAyer\b')


def hr_oferta(sub, empresa, vid, titulo, ubic, publicado, modalidad):
    ubic = re.sub(r",\s*Per[uú]\s*$", "", limpiar(ubic))
    # "Tacna, Tacna" -> "Tacna"
    partes = [p.strip() for p in ubic.split(",")]
    if len(partes) > 1 and partes[0] == partes[1]:
        ubic = partes[0]
    return {
        "id": "hr" + vid,
        "puesto": limpiar(titulo),
        "empresa": empresa,
        "ubicacion": ubic,
        "publicado": publicado,
        "modalidad": modalidad,
        "url": f"https://{sub}.hiringroom.com/jobs/get_vacancy/{vid}",
        "postular": f"https://hiringroom.com/jobs/get_vacancy/{vid}/candidates/new",
        "fuente": "Portal oficial",
        "oficial": True,
    }


def hr_tarjetas(html, sub, empresa):
    out = []
    for vid, cuerpo in RE_HR.findall(html):
        mt, mu = RE_HR_TIT.search(cuerpo), RE_HR_UBI.search(cuerpo)
        mm, me = RE_HR_MOD.search(cuerpo), RE_HR_EDAD.search(cuerpo)
        if mt:
            out.append(hr_oferta(sub, empresa, vid, mt.group(1), mu.group(1) if mu else "",
                                 fecha_relativa(me.group(0)) if me else None,
                                 limpiar(mm.group(1)) if mm else ""))
    return out


def hr_clasico(sub, empresa, html, max_paginas=15):
    """La primera página trae 20; el resto se pide igual que lo hace su botón
    "Siguiente". AENZA tenía 132 vacantes y sólo se veían las primeras 20."""
    out = hr_tarjetas(html, sub, empresa)
    pag, hay_mas = 2, 'dd_siguiente"' in html
    while hay_mas and pag <= max_paginas:
        try:
            d = json.loads(get(
                f"https://{sub}.hiringroom.com/jobs/getVacanciesForPortal/{pag}", timeout=25,
                datos=urllib.parse.urlencode({"typePortal": "external",
                                              "selectedPage": pag}).encode(),
                cabeceras={"X-Requested-With": "XMLHttpRequest"}))
        except Exception as e:      # se queda con las páginas que sí llegaron
            anotar_error("Portal oficial", e)
            PORTALES_CAIDOS.add(empresa)
            break
        nuevas = hr_tarjetas((d.get("data") or {}).get("htmlContent", ""), sub, empresa)
        out += nuevas
        hay_mas, pag = len(nuevas) == 20, pag + 1
    return out


def hr_nuevo(sub, empresa, html, max_paginas=15):
    """El diseño nuevo publica fechas exactas en un bloque schema.org."""
    out, vistos, pag = [], set(), 1
    while html and pag <= max_paginas:
        antes = len(vistos)
        for it in avisos_en_lista(html):
            m = re.search(r"get_vacancy/([0-9a-f]+)", str(it.get("url", "")))
            if not m or m.group(1) in vistos:
                continue
            vid = m.group(1)
            vistos.add(vid)
            tarjeta = re.search(rf'get_vacancy/{vid}" target(.*?)</a>', html, re.S)
            modo = re.search(r">(Presencial|H[ií]brido|Remoto)<", tarjeta.group(1)) if tarjeta else None
            lugar = (it.get("jobLocation") or {}).get("address", "")
            of = hr_oferta(sub, empresa, vid, it.get("title", ""),
                           lugar if isinstance(lugar, str) else "",
                           fecha_iso(it.get("datePosted")), modo.group(1) if modo else "")
            if fecha_iso(it.get("validThrough")):
                of["cierra"], of["cierra_exacta"] = fecha_iso(it["validThrough"]), True
            guardar_descripcion(of, it)
            out.append(of)
        if len(vistos) == antes:
            break
        pag += 1
        html = get(f"https://{sub}.hiringroom.com/portal/jobs?page={pag}", timeout=25)
    return out


def hr_portal(par):
    sub, empresa = par
    base = f"https://{sub}.hiringroom.com"
    try:
        try:
            html = get(base + "/jobs", timeout=22, intentos=2)
        except urllib.error.HTTPError:
            raise
        except Exception:
            html = ""       # el diseño nuevo redirige y a veces corta aquí
        if "vacancyDataContainer" in html:
            return hr_clasico(sub, empresa, html)
        return hr_nuevo(sub, empresa, get(base + "/portal/jobs", timeout=25))
    except Exception as e:
        anotar_error("Portal oficial", e)
        PORTALES_CAIDOS.add(empresa)
        return []


# SAP SuccessFactors: el listado es HTML simple con título, fecha y lugar
PORTALES_SF = {
    "trabajaconnosotros.buenaventura.pe": "Compañía de Minas Buenaventura",
    "mastalento.antamina.com":            "Compañía Minera Antamina",
}
RE_SF = re.compile(r'<tr class="data-row">(.*?)</tr>', re.S)


def sf_portal(par):
    host, empresa = par
    out, vistos, inicio = [], set(), 0
    try:
        while inicio < 500:
            antes = len(vistos)
            filas = RE_SF.findall(get(
                f"https://{host}/search/?q=&locale=es_ES&startrow={inicio}", timeout=25))
            for f in filas:
                m = re.search(r'href="(/job/[^"]+?/(\d+)/)"[^>]*>(.*?)</a>', f, re.S)
                if not m or m.group(2) in vistos:
                    continue
                vistos.add(m.group(2))
                fecha = re.search(r'class="jobDate[^"]*">(.*?)</span>', f, re.S)
                lugar = re.search(r'class="jobLocation">(.*?)</span>', f, re.S)
                ubic = limpiar(lugar.group(1)) if lugar else ""
                url = f"https://{host}{htmlmod.unescape(m.group(1))}"
                out.append({
                    "id": "sf" + m.group(2),
                    "puesto": limpiar(m.group(3)),
                    "empresa": empresa,
                    # "06 - CAJAMARCA, PE" -> "Cajamarca"
                    "ubicacion": re.sub(r"^\d+\s*-\s*|,\s*PE$", "", ubic).title(),
                    "publicado": fecha_iso(limpiar(fecha.group(1))) if fecha else None,
                    "url": url, "postular": url,
                    "fuente": "Portal oficial",
                    "oficial": True,
                })
            if len(vistos) == antes:
                break       # algunos repiten la primera página sin fin
            inicio += len(filas)
    except Exception as e:
        anotar_error("Portal oficial", e)
        PORTALES_CAIDOS.add(empresa)
    return out


def southern_capper():
    """Sistema propio de convocatorias de Southern (Toquepala, Cuajone, Ilo). Su
    portal en HiringRoom quedó abandonado: lo último que tiene es de hace 3 años."""
    base = "https://capper.southernperu.com.pe/capper/"
    try:
        d = json.loads(get(base + "ListadoOfertas.aspx/GetListOfertas", timeout=25,
                           datos=json.dumps({"tipo": 19}).encode(),
                           cabeceras={"Content-Type": "application/json; charset=utf-8",
                                      "X-Requested-With": "XMLHttpRequest"}))["d"]
    except Exception as e:
        anotar_error("Portal oficial", e)
        PORTALES_CAIDOS.add("Southern Peru Copper")
        return []
    lista = d.get("lstOfertas") or []       # {} cuando no hay convocatorias
    out = []
    for o in (lista.values() if isinstance(lista, dict) else lista):
        of = {
            "id": f"sp{o.get('IdOfertaLaboral')}",
            "puesto": limpiar(o.get("TituloOferta")),
            "empresa": "Southern Peru Copper",
            "ubicacion": "",
            "publicado": None,
            "url": base + "ListadoOfertas.aspx?tipo=1",
            "postular": f"{base}Postulante/PostularOferta.aspx?idOferta={o.get('IdOfertaLaboral')}",
            "fuente": "Portal oficial",
            "oficial": True,
        }
        if fecha_iso(str(o.get("FechaFin") or "")):
            of["cierra"], of["cierra_exacta"] = fecha_iso(str(o["FechaFin"])), True
        guardar_descripcion(of, {"description": o.get("Resumen") or ""})
        out.append(of)
    return out


RE_ENGIE = re.compile(r'href="(https://jobs\.engie\.com/job/([^/"]+)/(\d+)-[^"]*)"')


def hr_engie():
    """ENGIE Perú no usa HiringRoom: publica sus vacantes en /talento con
    enlace directo a jobs.engie.com, que es donde se sube el CV."""
    try:
        # su servidor da error 520 si el programa se presenta como Chrome
        c = get("https://engie-energia.pe/talento", timeout=25, ua="RadarMinero/1.0")
    except Exception as e:
        anotar_error("Portal oficial", e)
        PORTALES_CAIDOS.add("ENGIE Energía Perú")
        return []
    out, vistos = [], set()
    for url, slug, jid in RE_ENGIE.findall(c):
        if jid in vistos:
            continue
        vistos.add(jid)
        titulo = limpiar(urllib.parse.unquote(slug).replace("-", " "))
        out.append({
            "id": "eng" + jid,
            "puesto": titulo,
            "empresa": "ENGIE Energía Perú",
            "ubicacion": "Lima",
            "publicado": None,
            "url": url,
            "postular": url,
            "fuente": "Portal oficial",
            "oficial": True,
        })
    return out


def cosechar_oficiales():
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        tareas = [ex.submit(hr_portal, par) for par in PORTALES_HR.items()]
        tareas += [ex.submit(sf_portal, par) for par in PORTALES_SF.items()]
        tareas += [ex.submit(southern_capper), ex.submit(hr_engie)]
        return [o for t in tareas for o in t.result()]


# --------------------------------------------------------- 5 EMPLEOS MINERÍA
# Portal peruano dedicado sólo al sector. Lista lo que sigue abierto (unos 800
# avisos) y cada aviso publica su plazo real, que suele ser de 5 a 14 días.

BASE_EM = "https://www.empleosmineria.pe"
RE_EM = re.compile(r'<a href="(' + re.escape(BASE_EM) + r'/oferta-[^"]*?-(\d+))"[^>]*>(.*?)</a>', re.S)


def em_pagina(pag):
    c = get(f"{BASE_EM}/trabajos?page={pag}&sort=1-id", timeout=30)
    out = []
    for t in re.split(r'(?=<h2 class="text-xl)', c)[1:]:
        m = RE_EM.search(t)
        if not m:
            continue
        emp = re.search(r'<p class="hidden md:block[^"]*">(.*?)</p>', t, re.S)
        req = re.search(r'<p class="relative text-slate-400[^"]*">(.*?)</p>', t, re.S)
        lug = re.search(r'/trabajos-en-([a-z-]+)-\d+"[^>]*>(.*?)</a>', t, re.S)
        pub = re.search(r"Publicado:\s*([^<]+)", t)
        ubic = limpiar(lug.group(2)) if lug else ""
        if lug and not region_de(ubic):
            ubic = f"{ubic}, {lug.group(1).replace('-', ' ').title()}"
        out.append({
            "id": "em" + m.group(2),
            "puesto": limpiar(m.group(3)),
            "empresa": limpiar(emp.group(1)) if emp else "",
            "ubicacion": ubic,
            "publicado": fecha_relativa(pub.group(1)) if pub else None,
            "resumen": limpiar(req.group(1))[:400] if req else "",
            "url": m.group(1), "postular": m.group(1),
            "fuente": "Empleos Minería",
            "_sector": True,
        })
    return out, max([int(x) for x in re.findall(r"\?page=(\d+)", c)] or [1])


def em_detalle(of):
    try:
        c = get(of["url"], timeout=25)
    except Exception:
        return of
    it = job_posting(c) or {}
    of["publicado"] = fecha_iso(it.get("datePosted")) or of["publicado"]
    if fecha_iso(it.get("validThrough")):
        of["cierra"], of["cierra_exacta"] = fecha_iso(it["validThrough"]), True
    modo = re.search(r">\s*Modalidad\s*</p>\s*<p[^>]*>\s*([^<]+?)\s*<", c)
    if modo:
        of["modalidad"] = modo.group(1)
    texto = limpiar(re.sub(r"<(script|style).*?</\1>", " ", c, flags=re.S))
    ini = max(texto.find("Puesto(s)"), texto.find("Requisitos"))
    if ini >= 0:
        of["_texto"] = texto[ini:].split("Recomendaciones para postular")[0]
    return of


def cosechar_empleosmineria(max_detalles=600):
    try:
        out, ultima = em_pagina(1)
    except Exception as e:
        anotar_error("Empleos Minería", e)
        return []
    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        for t in [ex.submit(em_pagina, p) for p in range(2, min(ultima, 80) + 1)]:
            try:
                out += t.result()[0]
            except Exception as e:
                anotar_error("Empleos Minería", e)
    out = list({o["id"]: o for o in reversed(out)}.values())    # sin repetidos
    out.sort(key=lambda o: not es_afin(o["puesto"]))
    return leer_detalles(out, em_detalle, max_detalles, 5)


# ------------------------------------------------------------- 6 PERUTRABAJOS
# Convocatorias del Estado (CAS, 728, prácticas) y algunas privadas, todas con
# su fecha de cierre a la vista en el listado.

BASE_PT = "https://www.perutrabajos.com"
PAGINAS_PT = [      # (página, ¿es convocatoria pública?)
    ("convocatorias-cas-procesos-concursos-vigentes.php", True),
    ("oportunidades-en-empresas-estatales-98.html", True),
    ("practicas-preprofesionales-y-profesionales.php", False),
    ("oportunidades-en-SECTOR-PRIVADO-2.html", False),
    ("ofertas-para-INGENIERIA-DE-MINAS-111.html", False),
]


def pt_pagina(pagina, publica, pag=1):
    c = get(f"{BASE_PT}/{pagina}" + (f"?page={pag}&sort=1-id" if pag > 1 else ""), timeout=30)
    out = []
    for art in re.findall(r'<article class="post">(.*?)</article>', c, re.S):
        m = re.search(r'href="([^"]+-(\d+)\.html)"', art)
        titulo = re.search(r"<p>(.*?)</p>", art, re.S)
        if not m or not titulo:
            continue
        datos = {}
        for icono, valor in re.findall(r'<i class="icon-(\w+)"></i>\s*<strong>(.*?)</strong>', art, re.S):
            datos[icono] = limpiar(valor)       # el lugar es el último icon-location
        cierre = fecha_iso(datos.get("calendario"))
        sueldo = datos.get("moneda", "")
        of = {
            "id": "pt" + m.group(2),
            "puesto": limpiar(titulo.group(1)),
            "empresa": datos.get("business", ""),
            "ubicacion": datos.get("location", ""),
            "publicado": None,
            "sueldo": "S/ " + sueldo if re.fullmatch(r"\d[\d.,]*", sueldo) else "",
            "resumen": datos.get("school", "")[:400],
            "url": m.group(1), "postular": m.group(1),
            "fuente": "PeruTrabajos",
            "_publica": publica,
        }
        if cierre:
            of["cierra"], of["cierra_exacta"] = cierre, True
        out.append(of)
    return out, max([int(x) for x in re.findall(r"\?page=(\d+)", c)] or [1])


def cosechar_perutrabajos():
    unicos = {}
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        for pagina, publica in PAGINAS_PT:
            try:
                ofertas, ultima = pt_pagina(pagina, publica)
            except Exception as e:
                anotar_error("PeruTrabajos", e)
                continue
            for t in [ex.submit(pt_pagina, pagina, publica, p)
                      for p in range(2, min(ultima, 40) + 1)]:
                try:
                    ofertas += t.result()[0]
                except Exception as e:
                    anotar_error("PeruTrabajos", e)
            for of in ofertas:
                unicos.setdefault(of["id"], of)     # las públicas van primero
    return list(unicos.values())


# -------------------------------------------------------------- 7 EL PAISANO
# Agregador de convocatorias. Su buscador se alimenta de un único JSON con miles
# de avisos. En octubre lo mudó de sitio sin avisar y el anterior quedó
# congelado, así que la dirección se lee de su propia página.

PAGINA_EP = "https://elpaisano.pe/el-paisano-trabajos/"
URL_EP = "https://elpaisano.pe/wp-content/uploads/epc/convocatorias.json"


def url_elpaisano():
    try:
        m = re.search(r'https:[^"\'\s<>]+?\.json(?:\?v=\d+)?',
                      get(PAGINA_EP, timeout=30).replace("\\/", "/"))
        return m.group(0) if m else URL_EP
    except Exception:
        return URL_EP


def cosechar_elpaisano():
    try:
        data = json.loads(get(url_elpaisano(), timeout=60))
    except Exception as e:
        anotar_error("El Paisano", e)
        return []
    out = []
    for it in data if isinstance(data, list) else []:
        puesto = limpiar(it.get("p", "")) if isinstance(it, dict) else ""
        if len(puesto) < 3:
            continue
        # primer enlace util: es la pagina donde realmente se postula
        enlace = next((e[1] for e in it.get("e") or []
                       if len(e) > 1 and str(e[1]).startswith("http")), PAGINA_EP)
        of = {
            "id": f"ep{it.get('id')}",
            "puesto": puesto,
            "empresa": limpiar(it.get("i", "")),
            "ubicacion": limpiar(it.get("r", "")),
            "publicado": fecha_iso(it.get("c")),
            "sueldo": f"S/ {it['s']}" if it.get("s") else "",
            "resumen": limpiar(it.get("q", ""))[:400],
            "url": enlace, "postular": enlace,
            "fuente": "El Paisano",
        }
        if fecha_iso(it.get("f")):
            of["cierra"], of["cierra_exacta"] = fecha_iso(it["f"]), True
        out.append(of)
    if not out:
        anotar_error("El Paisano", "cambió el formato de sus datos")
    return out


# ---------------------------------------------------------------- normalizar

RUIDO = ("call center|teleoperador|vendedor de tienda|delivery|motorizado|"
         "ventas de seguros|asesor comercial de creditos|cajero de banco|"
         "antivirus|celular|recuperar fotos|leptospirosis|remates vehiculares")

# entidades cuyas convocatorias no son del sector aunque el texto mencione
# "energía" o "ambiente" (plazas docentes, CAS administrativos, salud)
INSTITUCIONAL = (r"universidad|instituto de educaci|municipalidad|poder judicial|"
                 r"ministerio p[úu]blico|fiscal[íi]a|red de salud|diresa|essalud|"
                 r"hospital|agrobanco|sunarp|reniec|caja de pensiones|"
                 r"gobierno regional|ugel|colegio |c[áa]tedra|plaza docente")

# Entidades del Estado. Sus convocatorias no son del sector minero-energético,
# pero se guardan aparte en su propia categoría ("estado"), sin mezclarse.
ESTADO = (r"ministerio|municipalidad|gobierno regional|universidad|poder judicial|"
          r"fiscal[íi]a|sunat|sunarp|sunedu|reniec|\bonpe\b|\bjne\b|\binei\b|indecopi|"
          r"\bosce\b|servir|essalud|diresa|red de salud|hospital|\bugel\b|"
          r"programa nacional|instituto nacional|superintendencia|contralor[íi]a|"
          r"defensor[íi]a|congreso|pronied|qali warma|pensi[óo]n 65|foncodes|devida|"
          r"sencico|cofopri|agrobanco|banco de la naci[óo]n|caja de pensiones|"
          r"ej[ée]rcito|marina de guerra|polic[íi]a|autoridad nacional|sedapal|"
          r"beneficencia|instituto de educaci|direcci[óo]n regional|unidad ejecutora|"
          r"proyecto especial|mancomunidad|centro de salud|micro red|servicio nacional|"
          r"colegio nacional|senasa|senamhi|ingemmet|osinergmin|minem|midagri|minedu|"
          r"gobierno|osiptel|ositran|sutran|inabif|migraciones|\bonp\b|\boefa\b|corte superior|"
          r"tribunal|caja municipal|intendencia nacional|instituto de salud|proinversi[óo]n|"
          r"minsa|produce|mincetur|midis|essalud|\bsis\b|\bpnp\b")


def es_estado(of):
    """Convocatoria pública que vale la pena guardar aunque no sea del sector."""
    if re.search(RUIDO, titulo_y_empresa(of)):
        return False
    return bool(of.get("_publica") or
                re.search(ESTADO, (of.get("empresa", "") or "").lower()))

# líneas de negocio ajenas al sector dentro de grupos diversificados
# (AENZA tiene inmobiliaria "Viva", UNACEM y Pacasmayo tienen retail, etc.)
FUERA_SECTOR = (r"inmobiliari|viva negocio|restitucion|retail|tienda|cobranza|"
                r"agencia bancaria|progresol|casa & ideas")


# "+ bono + sodexo" en un título son vales de comida, no la empresa Sodexo
VALES = r"(?:\+|\bbonos?|\btarjeta|\bvales?)[ y+]*sodexo\b"


def titulo_y_empresa(of):
    puesto = re.sub(VALES, " ", of.get("puesto", "").lower())
    return f"{puesto} {(of.get('empresa') or '').lower()}"


def vetado(of):
    """Ruido o entidad pública: no es del sector diga lo que diga el texto."""
    return bool(re.search(RUIDO, titulo_y_empresa(of))
                or re.search(RUIDO, (of.get("resumen") or "").lower()[:120])
                or re.search(INSTITUCIONAL, (of.get("empresa") or "").lower()))


def merece_lectura(of):
    """El título no dice el sector pero el puesto interesa (tu perfil o una
    práctica): vale la pena leer la descripción antes de botarlo."""
    return not vetado(of) and bool(
        re.search(PRACTICAS, of.get("puesto", "").lower()) or es_afin(of.get("puesto", "")))


def relevante(of):
    if of.get("oficial"):
        # viene del portal de una empresa del sector: se acepta salvo que sea
        # de una línea de negocio ajena (inmobiliaria, retail, cobranzas)
        return not re.search(FUERA_SECTOR, f"{of.get('puesto','')} {of.get('empresa','')}".lower())
    if vetado(of):
        return False
    if of.get("_sector") or of.get("_area"):
        # portal o área exclusiva del sector, o ya se aceptó al leerlo otro día
        return True
    fuerte = titulo_y_empresa(of)
    if re.search(SECTOR, fuerte) or re.search(MINERAS, fuerte) \
            or re.search(CONTRATISTAS, fuerte) or re.search(ENERGIA, fuerte):
        return True
    if merece_lectura(of):
        # al inicio del aviso basta una mención; más abajo se piden dos, porque
        # muchas empresas nombran "minería" una vez en su lista de clientes
        resumen = (of.get("resumen") or "").lower()
        return bool(re.search(SECTOR, resumen)) or \
            len(re.findall(SECTOR, (of.get("_texto") or "").lower())) >= 2
    return False


FORMA_LEGAL = {"s", "a", "c", "r", "l", "sa", "sac", "saa", "srl", "eirl", "peru", "del",
               "de", "compania", "cia", "sociedad", "anonima", "cerrada", "oficial"}


def clave_empresa(nombre):
    """'MINERA VOLCAN' y 'Volcan Compañía Minera S.A.A.' son la misma."""
    todas = re.findall(r"[a-z0-9]+", agente.sin_tildes(nombre))
    return " ".join(sorted(set(todas) - FORMA_LEGAL)) or " ".join(todas)


# un aviso oficial sin plazo que lleva meses publicado está abandonado, no vigente
MAX_DIAS_OFICIAL = 120


def normalizar(lista):
    fin, vistos = [], {}
    # si un aviso está en varios portales gana el oficial de la empresa y,
    # después, el que trae fecha de cierre confirmada
    lista = sorted(lista, key=lambda o: (not o.get("oficial"), not o.get("cierra_exacta"),
                                         bool(o.get("_previa"))))
    for of in lista:
        if not of.get("puesto"):
            continue
        if OTRO_PAIS.search(agente.sin_tildes(of.get("ubicacion"))):
            continue
        publico, externo = bool(of.get("estatal")), bool(of.get("externo"))
        modalidad = modalidad_de(of)
        if not of.pop("_previa", False) and not relevante(of):
            # no es del sector: sólo se guarda si es convocatoria del Estado o si
            # es remoto o híbrido de tu área, y va etiquetado aparte para no
            # mezclarse con lo minero-energético
            if of.get("fuente") in ("El Paisano", "PeruTrabajos") and es_estado(of):
                publico = True
            elif externo_util(of):
                externo = True
            else:
                continue

        pub = of.get("publicado")
        cierre = of.get("cierra")
        exacta = bool(of.get("cierra_exacta"))
        if not cierre and pub and not of.get("oficial"):
            # sin dato del portal: los avisos suelen mantenerse ~30 días
            try:
                cierre = (datetime.strptime(pub, "%Y-%m-%d").date() + timedelta(days=30)).isoformat()
            except Exception:
                cierre = None
        d = dias_hasta(cierre) if cierre else None
        if d is not None and d < 0:
            continue  # ya venció
        if d is None and pub and dias_hasta(pub) < -MAX_DIAS_OFICIAL:
            continue

        # el mismo puesto en dos regiones son dos vacantes distintas; sólo es
        # repetido si la región coincide o alguno de los dos no la indica
        region = region_de(of.get("ubicacion", ""), of["puesto"]) or "Otras"
        clave = (slug(of["puesto"])[:90], clave_empresa(of.get("empresa", "")))
        # (lo remoto se publica una vez por ciudad, pero es una sola vacante)
        zona = "Otras" if modalidad == "Remoto" else region
        previas = vistos.setdefault(clave, set())
        if zona in previas or (previas and (zona == "Otras" or "Otras" in previas)):
            continue
        previas.add(zona)

        of["publicado"] = pub
        of["cierra"] = cierre
        of["cierra_exacta"] = exacta
        of["dias"] = d
        if publico:
            of["cats"] = ["estado"]
            of["estatal"] = True
        elif externo:
            of["cats"] = []
            of["externo"] = True
        else:
            of["cats"] = clasificar(of["puesto"], of.get("empresa", ""), of.get("resumen", ""))
            if of.get("oficial"):
                of["cats"].append("oficial")
        of.pop("modalidad", None)
        if modalidad:
            of["modalidad"] = modalidad
            of["cats"].append("remoto")
        of["region"] = region
        of.setdefault("visto", HOY.isoformat())
        fin.append({k: v for k, v in of.items() if not k.startswith("_")})

    fin.sort(key=lambda o: (o["dias"] if o["dias"] is not None else 999, o["puesto"]))
    return fin


# --------------------------------------------------------------------- salida

FUENTES = [
    ("Computrabajo",    cosechar_computrabajo),
    ("Bumeran",         cosechar_bumeran),
    ("LinkedIn",        cosechar_linkedin),
    ("Portal oficial",  cosechar_oficiales),
    ("Empleos Minería", cosechar_empleosmineria),
    ("PeruTrabajos",    cosechar_perutrabajos),
    ("El Paisano",      cosechar_elpaisano),
]


def registrar(linea):
    """Deja constancia en bitacora.txt: la tarea programada corre sin ventana."""
    try:
        with open(os.path.join(AQUI, "bitacora.txt"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M}  {linea}\n")
    except Exception:
        pass


DIAS_RESPALDO = 7       # un aviso que no se ve hace más de esto ya no es confiable
DIAS_SIN_NOVEDAD = 10   # un portal sin nada nuevo en este tiempo quedó congelado


def leer_anteriores(ruta=None):
    """Lo que se descargó la vez pasada."""
    try:
        with open(ruta or os.path.join(AQUI, "ofertas.js"), encoding="utf-8") as f:
            texto = f.read()
        previo = json.loads(texto[texto.index("{"):texto.rindex("}") + 1])
    except Exception:
        return []
    ofertas = previo.get("ofertas", [])
    for o in ofertas:
        o.setdefault("visto", str(previo.get("actualizado", ""))[:10])
    return ofertas


def detalle_errores():
    """' | errores: LinkedIn 12 (HTTP 429)' o nada si todo respondió."""
    if not ERRORES:
        return ""
    return " | errores: " + ", ".join(
        f"{f} {len(ms)} ({max(set(ms), key=ms.count)})" for f, ms in ERRORES.items())


def main():
    print("Radar Minero - actualizando ofertas...\n")
    anteriores = leer_anteriores()
    CONOCIDAS.update((o["id"], o) for o in anteriores
                     if (o.get("cierra") or "") >= HOY.isoformat()
                     and (o.get("cierra_exacta")
                          or (o.get("fuente") == "LinkedIn" and o.get("resumen"))))

    # cada portal va por su lado: el total tarda lo que tarde el más lento
    todo, resumen, notas = [], [], {}
    with cf.ThreadPoolExecutor(max_workers=len(FUENTES)) as ex:
        tareas = [(nombre, ex.submit(fn)) for nombre, fn in FUENTES]
        for nombre, tarea in tareas:
            try:
                r = tarea.result()
            except Exception as e:
                r = []
                anotar_error(nombre, e)
            todo += r
            resumen.append((nombre, len(r)))
            print(f"  {nombre:16} {len(r):5} avisos")
            ultimo = max((o.get("publicado") or "" for o in r), default="")
            if not r:
                notas[nombre] = "no respondió"
            elif ultimo and dias_hasta(ultimo) < -DIAS_SIN_NOVEDAD:
                notas[nombre] = f"no publica nada nuevo desde el {ultimo}"

    # un portal caído no borra sus ofertas vigentes: se conservan las de los
    # últimos días. Si cayeron todos no se toca nada (ver más abajo).
    respaldo = []
    if todo:
        corte = (HOY - timedelta(days=DIAS_RESPALDO)).isoformat()
        cojos = {n for n, c in resumen if not c or
                 (n != "Portal oficial" and len(ERRORES.get(n, [])) >= 5)}
        for o in anteriores:
            if o["visto"] >= corte and (o.get("fuente") in cojos or
                                        (o.get("oficial") and o.get("empresa") in PORTALES_CAIDOS)):
                o["_previa"] = True
                respaldo.append(o)
        if respaldo:
            print(f"\n  Se conservan {len(respaldo)} ofertas recientes de portales con fallas")

    ofertas = normalizar(todo + respaldo)

    # puntaje por perfil: reglas deterministas, sin IA y sin coste
    nota_agente = None
    if ofertas:
        try:
            ofertas, nota_agente = agente.aplicar(ofertas)
            if nota_agente:
                print(f"\n  Perfil: {nota_agente}")
        except Exception as e:
            print(f"\n  ! El puntaje fallo ({str(e)[:70]}); las ofertas se guardan igual")

    if not ofertas:
        print("\nNo se obtuvo ninguna oferta. Revisa tu conexion o el proxy de la empresa.")
        print("El archivo ofertas.js anterior se conserva.")
        registrar("FALLO - ninguna oferta descargada; se conserva ofertas.js anterior"
                  + detalle_errores())
        return 1

    payload = {
        "actualizado": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": len(ofertas),
        "fuentes": [{"nombre": n, "n": sum(1 for o in ofertas if o["fuente"] == n),
                     "nota": notas.get(n, "")} for n, _ in FUENTES],
        "agente": nota_agente,
        "ofertas": ofertas,
    }
    destino = os.path.join(AQUI, "ofertas.js")
    # se escribe aparte y se reemplaza al final: un corte a mitad de camino no
    # deja la página sin datos
    # algunos avisos vienen cortados a media letra o a medio emoji: basta uno para
    # que otros programas rechacen el archivo entero, o para que no se pueda escribir
    texto = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    texto = texto.encode("utf-8", "ignore").decode("utf-8").replace("\ufffd", "")
    with open(destino + ".tmp", "w", encoding="utf-8") as f:
        f.write(f"window.OFERTAS = {texto};\n")
    os.replace(destino + ".tmp", destino)

    con_cierre = sum(1 for o in ofertas if o.get("cierra_exacta"))
    oficiales = sum(1 for o in ofertas if o.get("oficial"))
    estatales = sum(1 for o in ofertas if o.get("estatal"))
    externos = sum(1 for o in ofertas if o.get("externo"))
    flexibles = sum(1 for o in ofertas if o.get("modalidad"))
    sector = len(ofertas) - estatales - externos
    print(f"\n  Tras filtrar y quitar repetidos: {sector} ofertas del sector")
    print(f"  + {estatales} convocatorias del Estado (categoria aparte)")
    print(f"  + {externos} remotas o hibridas de tu area en otros rubros (categoria aparte)")
    print(f"  {flexibles} remotas o hibridas en total")
    print(f"  {con_cierre} con fecha de cierre confirmada por el portal")
    print(f"  {oficiales} en portales oficiales de las empresas")
    if ERRORES:
        print("  Fallas:" + detalle_errores().replace(" | errores:", ""))
    print(f"\nGuardado en {destino}")
    print("Abre radar_minero_1.html y pulsa F5.")
    registrar(f"OK - {sector} del sector + {estatales} del Estado + {externos} remotas de otros rubros "
              f"({con_cierre} con cierre confirmado, {oficiales} de portales oficiales) | "
              + ", ".join(f"{n}:{c}" for n, c in resumen)
              + (f" | respaldo:{len(respaldo)}" if respaldo else "") + detalle_errores())
    return 0


if __name__ == "__main__":
    sys.exit(main())
