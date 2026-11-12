"""Normalización y comparación aproximada de nombres de empresas/estudios."""
import re
import unicodedata
from difflib import SequenceMatcher

_SUFIJOS = {
    "SA", "SRL", "SAS", "SAIC", "SAICYF", "SAICF", "SH", "SC", "SOCIEDAD", "ANONIMA", "DE", "RESPONSABILIDAD",
    "LIMITADA", "ESTUDIO", "LA", "EL", "LOS", "Y", "ARG", "ARGENTINA",
}


def sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def clave(texto) -> str:
    """Clave comparable: mayúsculas, sin acentos, sin puntuación ni sufijos societarios."""
    if texto is None:
        return ""
    texto = sin_acentos(str(texto)).upper().replace("\xa0", " ")
    texto = re.sub(r"\(.*?\)", " ", texto)
    texto = re.sub(r"[^A-Z0-9& ]", " ", texto.replace(".", ""))
    palabras = [p for p in texto.split() if p not in _SUFIJOS]
    return " ".join(palabras)


def similitud(a: str, b: str) -> float:
    ka, kb = clave(a), clave(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    if ka in kb or kb in ka:
        return 0.92
    ta, tb = set(ka.split()), set(kb.split())
    if len(ta) >= 2 and len(tb) >= 2 and (ta <= tb or tb <= ta):
        return 0.9  # mismas palabras en otro orden ("MAVER ALEJANDRO" / "ALEJANDRO DANIEL MAVER")
    return SequenceMatcher(None, ka, kb).ratio()


def mejor_coincidencia(nombre: str, candidatos, clave_fn=lambda c: c, minimo: float = 0.85):
    """Devuelve (candidato, puntaje) o (None, puntaje_max)."""
    mejor, puntaje = None, 0.0
    for candidato in candidatos:
        s = similitud(nombre, clave_fn(candidato))
        if s > puntaje:
            mejor, puntaje = candidato, s
    if puntaje >= minimo:
        return mejor, puntaje
    return None, puntaje
