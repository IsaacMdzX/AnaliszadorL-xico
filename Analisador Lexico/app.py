from flask import Flask, render_template, request, send_file, redirect, url_for, flash
import re
import unicodedata
from datetime import datetime
import os
import io
from functools import lru_cache

app = Flask(__name__)
app.secret_key = "clave_segura"

# =============================
# === CARGA DEL DICCIONARIO ===
# =============================
def cargar_diccionario():
    ruta = os.path.join("static", "diccionario.txt")
    palabras = set()
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            for linea in f:
                palabra = linea.strip().lower()
                if palabra:
                    palabras.add(palabra)
        print(f"✅ Diccionario cargado con {len(palabras)} palabras.")
    except FileNotFoundError:
        print("⚠️ No se encontró el archivo de diccionario.")
    return palabras

DICCIONARIO = cargar_diccionario()

# Índice de n-gramas para búsqueda rápida de palabras similares
def construir_indice_ngramas(palabras, n=2):
    """Construye un índice de n-gramas para búsqueda eficiente."""
    indice = {}
    for palabra in palabras:
        palabra_pad = f"${palabra}$"
        for i in range(len(palabra_pad) - n + 1):
            ngrama = palabra_pad[i:i+n]
            if ngrama not in indice:
                indice[ngrama] = set()
            indice[ngrama].add(palabra)
    return indice

INDICE_NGRAMAS = construir_indice_ngramas(DICCIONARIO, n=2)

# ======================
# === TOKENIZACIÓN OPTIMIZADA ===
# ======================
# Combinar todos los patrones en un solo regex con grupos nombrados (MUCHO más eficiente)
TOKEN_PATTERN = re.compile(
    r'(?P<PALABRA>[A-Za-zÁÉÍÓÚáéíóúÑñüÜ]+(?:[-\'][A-Za-zÁÉÍÓÚáéíóúÑñüÜ]+)*)|'
    r'(?P<NUMERO>\d+(?:[.,]\d+)?)|'
    r'(?P<PUNTUACION>[.,;:!?¿¡()\"{}\[\]<>\/\\])|'
    r'(?P<ESPACIO>\s+)|'
    r'(?P<ERROR>[^A-Za-zÁÉÍÓÚáéíóúÑñüÜ0-9\s.,;:!?¿¡()\"\'\-{}[\]<>\/\\]+)'
)

def normalizar_texto(texto, quitar_acentos=False, to_lower=True):
    """Normaliza el texto según las opciones especificadas."""
    if to_lower:
        texto = texto.lower()
    if quitar_acentos:
        texto = unicodedata.normalize("NFD", texto)
        texto = "".join(ch for ch in texto if not unicodedata.combining(ch))
        texto = unicodedata.normalize("NFC", texto)
    return texto

def tokenizar(texto):
    """Tokeniza el texto usando un regex combinado (más eficiente)."""
    tokens = []
    errores = []
    texto_reparado_parts = []
    
    for match in TOKEN_PATTERN.finditer(texto):
        tipo = match.lastgroup
        lexema = match.group()
        
        if tipo == "ESPACIO":
            texto_reparado_parts.append(lexema)
        elif tipo == "ERROR":
            errores.append(lexema)
            texto_reparado_parts.append(" " * len(lexema))
        else:
            tokens.append((tipo, lexema))
            texto_reparado_parts.append(lexema)
    
    texto_reparado = "".join(texto_reparado_parts)
    return tokens, errores, texto_reparado

# ======================
# === AUTOCORRECCIÓN OPTIMIZADA ===
# ======================
def distancia_levenshtein(s1, s2):
    """Calcula la distancia de Levenshtein de forma eficiente."""
    if len(s1) < len(s2):
        return distancia_levenshtein(s2, s1)
    
    if len(s2) == 0:
        return len(s1)
    
    fila_anterior = range(len(s2) + 1)
    for i, c1 in enumerate(s1):
        fila_actual = [i + 1]
        for j, c2 in enumerate(s2):
            inserciones = fila_anterior[j + 1] + 1
            eliminaciones = fila_actual[j] + 1
            sustituciones = fila_anterior[j] + (c1 != c2)
            fila_actual.append(min(inserciones, eliminaciones, sustituciones))
        fila_anterior = fila_actual
    
    return fila_anterior[-1]

def buscar_candidatos_rapido(palabra, max_distancia=2):
    """Busca candidatos usando el índice de n-gramas (mucho más rápido)."""
    if not palabra:
        return []
    
    palabra_pad = f"${palabra}$"
    ngramas = set()
    for i in range(len(palabra_pad) - 1):
        ngramas.add(palabra_pad[i:i+2])
    
    candidatos = {}
    for ngrama in ngramas:
        if ngrama in INDICE_NGRAMAS:
            for palabra_dict in INDICE_NGRAMAS[ngrama]:
                candidatos[palabra_dict] = candidatos.get(palabra_dict, 0) + 1
    
    umbral_ngramas = max(1, len(ngramas) // 4)  # Cambiado de // 2 a // 4
    resultados = []
    
    for candidato, count in candidatos.items():
        if count >= umbral_ngramas:
            dist = distancia_levenshtein(palabra, candidato)
            if dist <= max_distancia:
                resultados.append((candidato, dist))
    
    resultados.sort(key=lambda x: x[1])
    return [palabra for palabra, _ in resultados[:5]]

@lru_cache(maxsize=1024)
def autocorregir_palabra(palabra):
    """Autocorrige una palabra usando caché para evitar recálculos."""
    if palabra and palabra[0].isupper():
        return palabra, True
    
    palabra_lower = palabra.lower()
    
    if palabra_lower in DICCIONARIO:
        return palabra, True
    
    candidatos = buscar_candidatos_rapido(palabra_lower, max_distancia=2)
    
    if candidatos:
        mejor_candidato = candidatos[0]
        distancia = distancia_levenshtein(palabra_lower, mejor_candidato)
        
        if distancia <= 2:
            max_len = max(len(palabra_lower), len(mejor_candidato))
            similitud = 1 - (distancia / max_len)
            
            if similitud >= 0.4:
                return mejor_candidato, True
    
    return palabra, True

def autocorregir_tokens(tokens):
    """Autocorrige los tokens de tipo PALABRA."""
    corregidos = []
    errores_lexicos = []
    
    for tipo, lexema in tokens:
        if tipo == "PALABRA":
            nuevo, _ = autocorregir_palabra(lexema)
            corregidos.append((tipo, lexema, nuevo))
        else:
            corregidos.append((tipo, lexema, lexema))
    
    return corregidos, errores_lexicos

def texto_corregido(tokens):
    """Construye el texto corregido a partir de los tokens."""
    partes = []
    for i, (tipo, _, corregido) in enumerate(tokens):
        if tipo == "PUNTUACION":
            if partes and partes[-1] == " ":
                partes.pop()
            partes.append(corregido)
        else:
            if i > 0:
                partes.append(" ")
            partes.append(corregido)
    
    return "".join(partes).strip()

def construir_tabla_simbolos(tokens):
    """Construye la tabla de símbolos con palabras únicas."""
    palabras = {corregido for tipo, _, corregido in tokens if tipo == "PALABRA"}
    return sorted(palabras)

# ======================
# === RUTAS FLASK ===
# ======================
@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")

@app.route("/analizar", methods=["POST"])
def analizar():
    texto = request.form.get("texto", "")
    quitar_acentos = request.form.get("quitar_acentos") == "on"
    normalizar_minus = request.form.get("minusculas") == "on"

    if not texto.strip():
        flash("Ingresa algún texto para analizar.", "warning")
        return redirect(url_for("index"))

    # Normalizar texto
    texto_norm = normalizar_texto(texto, quitar_acentos, normalizar_minus)
    
    # Tokenizar
    tokens, errores, texto_reparado = tokenizar(texto_norm)
    
    # Autocorregir
    tokens_corregidos, errores_lexicos = autocorregir_tokens(tokens)  # Recibir errores léxicos
    
    # Construir texto final
    texto_final = texto_corregido(tokens_corregidos)
    
    # Tabla de símbolos
    tabla = construir_tabla_simbolos(tokens_corregidos)

    # Generar resumen
    resumen = io.StringIO()
    resumen.write(f"Análisis Léxico y Autocorrección\nFecha: {datetime.now()}\n\n")
    resumen.write("TOKENS:\n")
    for t, o, c in tokens_corregidos:
        resumen.write(f"{t}\t{o}\t→\t{c}\n")
    if errores_lexicos:
        resumen.write("\nERRORES LÉXICOS:\n")
        for error in errores_lexicos:
            resumen.write(f"❌ {error['original']}")
            if error['sugerencia']:
                resumen.write(f" → Sugerencia: {error['sugerencia']}")
            resumen.write(f" ({error['razon']})\n")
    resumen.write("\nTEXTO FINAL CORREGIDO:\n")
    resumen.write(texto_final)

    return render_template("result.html",
                           original=texto,
                           texto_norm=texto_norm,
                           texto_reparado=texto_reparado,
                           tokens=tokens_corregidos,
                           errores=errores,
                           errores_lexicos=errores_lexicos,  # Pasar errores léxicos al template
                           tabla=tabla,
                           resumen=resumen.getvalue())

@app.route("/descargar", methods=["POST"])
def descargar():
    resumen = request.form.get("resumen", "")
    buf = io.BytesIO()
    buf.write(resumen.encode("utf-8"))
    buf.seek(0)
    return send_file(buf,
                     as_attachment=True,
                     download_name="resultado_analisis.txt",
                     mimetype="text/plain")

if __name__ == "__main__":
    app.run(debug=True, port=5050)
