"""Mete al portafolio (portafolio.js + img/p + img/pf + vid/pf) lo nuevo de Instagram.

Entrada: la carpeta que deja ig_exportar.py (repo eldelasfotoschimbitas/ig-a-pagina):
  export/posts.json y export/media/<id>_<n>.jpg|mp4

Uso (desde la raíz de este repo):
  python tools/ig_portafolio.py export            # agrega y guarda
  python tools/ig_portafolio.py export --seco     # solo muestra lo que haría
  python tools/ig_portafolio.py export --cat 1789...=xv   # forzar categoría de una publicación

- No repite: compara cada foto con las que ya están (huella dHash) y anota en tools/ig_portafolio.json
  los ids de Instagram ya revisados.
- Categoría por el texto de la publicación (palabras clave); los reels van a "videos".
- Lo nuevo sale primero en su categoría y repartido al inicio de "Todas".
- Sube el número de versión de portafolio.js en index.html para que los celulares no muestren lo viejo.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import unicodedata

from PIL import Image, ImageOps

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PJS = os.path.join(RAIZ, "portafolio.js")
ESTADO = os.path.join(RAIZ, "tools", "ig_portafolio.json")
INDEX = os.path.join(RAIZ, "index.html")

PREFIJO = {"xv": "XV", "bodas": "B", "videos": "V", "sesiones": "S", "retrato": "R", "grados": "G",
           "familia": "F", "eventos": "E", "deportes": "D", "paisaje": "P", "comida": "C", "fechas": "H"}

# en orden de prioridad: la primera que coincida gana
CLAVES = [
    ("xv", r"\bxv\b|quince|15 ?anos|\bmis 15\b|pre-?15|quinceanera"),
    ("bodas", r"\bboda|novi[oa]s?\b|matrimonio|preboda|wedding|pedida|compromiso|\bcivil\b|aniversario|pareja"),
    ("grados", r"\bgrado|gradua|\bprom\b|prom ?20\d\d|bachiller|egresad|toga|birrete"),
    ("familia", r"familia|maternidad|embaraz|\bbebe|\bbaby|newborn|recien nacid|mama\b"),
    ("deportes", r"carrera|running|maraton|\bultimate\b|futbol|deport|ciclis|\btrail\b|\b\d+ ?k\b|atleta|torneo"),
    ("fechas", r"halloween|navidad|navidena|christmas"),
    ("eventos", r"evento|feria|concierto|cumpleanos|fiesta|empresa|corporativ|\bmisa\b|comunion|bautizo|congreso"),
    ("comida", r"comida|restaurante|\bmenu\b|gastronom|producto|\bmarca\b"),
    ("paisaje", r"paisaje|amanecer|atardecer|naturaleza"),
    ("retrato", r"estudio|retrato|portrait"),
]


def plano(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def categoria(post):
    if post.get("media_product_type") == "REELS" or post.get("media_type") == "VIDEO":
        return "videos"
    t = plano(post.get("caption"))
    for cat, rx in CLAVES:
        if re.search(rx, t):
            return cat
    return "sesiones"


def dhash(im, n=16):
    g = ImageOps.exif_transpose(im).convert("L").resize((n + 1, n), Image.LANCZOS)
    px = g.tobytes()
    bits = 0
    for y in range(n):
        for x in range(n):
            bits = (bits << 1) | (px[y * (n + 1) + x] > px[y * (n + 1) + x + 1])
    return bits


def distancia(a, b):
    return bin(a ^ b).count("1")


def es_collage_o_album(im):
    """Láminas que el portafolio no usa: collages (varias fotos pegadas: una línea recta que cruza
    toda la imagen) y "álbum" (foto pequeña con borde claro liso en los 4 lados: polaroid, save the
    date...). Probado con 100 fotos reales: atrapa 98, se equivoca en 1 de 100 buenas."""
    import numpy as np
    g = ImageOps.exif_transpose(im).convert("L")
    g.thumbnail((400, 400))
    g = np.asarray(g).astype(float)
    H, W = g.shape
    margenes = []
    for lado in range(4):
        n, lim = 0, (H if lado < 2 else W) // 3
        for k in range(lim):
            linea = (g[k], g[H - 1 - k], g[:, k], g[:, W - 1 - k])[lado]
            if linea.std() < 7 and linea.mean() > 150: n += 1
            else: break
        margenes.append(n / (H if lado < 2 else W))
    fuerza, lineas = 0.0, 0
    for a in (g, g.T):
        salto = (np.abs(np.diff(a, axis=1)) > 18).mean(axis=0)  # % de filas con salto, por columna
        n = a.shape[1]
        s = np.zeros(n - 1)
        for x in range(int(n * .12), int(n * .88)):
            vecinas = np.r_[salto[max(0, x - 8):x - 2], salto[x + 3:x + 9]]
            s[x] = salto[x] - np.median(vecinas)
        fuerza = max(fuerza, s.max())
        fuertes = np.where(s > 0.35)[0]
        if len(fuertes):
            lineas += 1 + int((np.diff(fuertes) > 3).sum())
    album = min(margenes) >= 0.03 and fuerza > 0.5
    collage = fuerza >= 0.4 and 1 <= lineas <= 4  # muchas líneas = escalera, reja… (foto normal)
    return album or collage


def leer_pjs():
    s = open(PJS, encoding="utf-8").read()
    m = re.search(r"window\.PORTA = (\[.*?\]);", s, re.S)
    return s, json.loads(m.group(1)), m


def guardar_pjs(s, porta, m):
    nuevo = s[:m.start(1)] + json.dumps(porta, ensure_ascii=False, separators=(",", ":")) + s[m.end(1):]
    open(PJS, "w", encoding="utf-8", newline="\n").write(nuevo)


def webp(im, ruta, alto=None, lado=None, calidad=80):
    im = ImageOps.exif_transpose(im).convert("RGB")
    if alto:
        im = im.resize((round(im.width * alto / im.height), alto), Image.LANCZOS)
    elif lado and max(im.size) > lado:
        f = lado / max(im.size)
        im = im.resize((round(im.width * f), round(im.height * f)), Image.LANCZOS)
    im.save(ruta, "WEBP", quality=calidad, method=6)
    return im.size


def clip(mp4, salida):
    """6 s sin audio, 360x640 (igual que los otros reels)."""
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-t", "6", "-i", mp4, "-an",
                        "-vf", "scale=360:640:force_original_aspect_ratio=increase,crop=360:640",
                        "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", salida], capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(salida)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("export")
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--cat", action="append", default=[], help="id=categoria")
    ap.add_argument("--saltar", action="append", default=[], help="id de publicación a no agregar")
    ap.add_argument("--umbral", type=int, default=28, help="bits de diferencia para decir 'ya está'")
    ap.add_argument("--marcar-todo", action="store_true",
                    help="dar por revisadas TODAS las publicaciones de posts.json (primera vez)")
    ap.add_argument("--manual", action="append", default=[],
                    help="codigo=2,4,7 : en esa publicación quitar SOLO esas láminas (0 = la primera)")
    a = ap.parse_args()
    forzar = dict(x.split("=", 1) for x in a.cat)
    manual = {c: {int(i) for i in v.split(",") if i != ""} for c, v in (x.split("=", 1) for x in a.manual)}

    datos = json.load(open(os.path.join(a.export, "posts.json"), encoding="utf-8"))
    estado = json.load(open(ESTADO, encoding="utf-8")) if os.path.exists(ESTADO) else {"vistos": [], "agregados": {}}
    vistos = set(estado["vistos"])
    s, porta, m = leer_pjs()
    reels_ya = {p["v"] for p in porta if p.get("v")}

    # huellas de lo que ya está en el portafolio
    cache_h = os.path.join(RAIZ, "tools", ".huellas.json")
    huellas = json.load(open(cache_h)) if os.path.exists(cache_h) else {}
    for p in porta:
        if p["f"] not in huellas and os.path.exists(f"{RAIZ}/img/p/{p['f']}.webp"):
            huellas[p["f"]] = dhash(Image.open(f"{RAIZ}/img/p/{p['f']}.webp"))
    json.dump(huellas, open(cache_h, "w"))

    sig = {c: max([int(re.sub(r"\D", "", p["f"]) or 0) for p in porta if p["c"] == c] or [0]) + 1 for c in PREFIJO}
    nuevos_por_post = []
    media = os.path.join(a.export, "media")
    candidatas = [p for p in datos["posts"] if p["id"] in set(datos["candidatas"]) and p["id"] not in vistos]
    candidatas.sort(key=lambda p: p["timestamp"], reverse=True)

    for post in candidatas:
        pid = post["id"]
        cat = forzar.get(pid) or categoria(post)
        corto = re.search(r"/(?:p|reel|tv)/([^/]+)/", post["permalink"])
        corto = corto.group(1) if corto else None
        texto = (post.get("caption") or "").replace("\n", " ")[:70]
        if pid in a.saltar:
            print(f"SALTADA  {post['timestamp'][:10]} {post['permalink']}")
            vistos.add(pid); continue
        items = []
        if cat == "videos":
            if corto in reels_ya:
                print(f"YA ESTÁ  reel {corto}"); vistos.add(pid); continue
            jpg = os.path.join(media, f"{pid}_0.jpg"); mp4 = os.path.join(media, f"{pid}_0.mp4")
            if not os.path.exists(jpg):
                print(f"SIN FOTO reel {corto}: se deja para después"); continue
            items.append(("reel", jpg, mp4 if os.path.exists(mp4) else None))
        else:
            for nombre in post.get("archivos", []):
                if nombre.endswith(".jpg") and not os.path.exists(os.path.join(media, nombre[:-4] + ".mp4")):
                    items.append(("foto", os.path.join(media, nombre), None))
        agregar, repetidas, fuera = [], 0, 0
        hs_post = []
        a_mano = manual.get(corto)
        for k, (tipo, jpg, mp4) in enumerate(items):
            im = Image.open(jpg)
            h = dhash(im)
            if tipo == "foto":
                if any(distancia(h, x) <= a.umbral for x in huellas.values()) or any(distancia(h, x) <= 12 for x in hs_post):
                    repetidas += 1; continue
                # la primera foto de cada publicación va siempre
                quitar = (k in a_mano) if a_mano is not None else (k > 0 and es_collage_o_album(im))
                if quitar:
                    fuera += 1; continue
            hs_post.append(h)
            agregar.append((tipo, jpg, mp4, h))
        print(f"{'NUEVA ' if agregar else 'YA ESTÁ'} {post['timestamp'][:10]} {cat:9} +{len(agregar)} (repetidas {repetidas}, collage/álbum {fuera}) {post['permalink']}  {texto}")
        vistos.add(pid)
        if not agregar or a.seco:
            continue
        codigos = []
        for tipo, jpg, mp4, h in agregar:
            cod = f"{PREFIJO[cat]}{sig[cat]}"; sig[cat] += 1
            im = Image.open(jpg)
            if tipo == "reel":
                w, hh = webp(im, f"{RAIZ}/img/p/{cod}.webp", alto=640)
                webp(im, f"{RAIZ}/img/pf/{cod}.webp", lado=1400)
                e = {"f": cod, "c": cat, "v": corto, "w": w, "h": hh}
                if mp4 and clip(mp4, f"{RAIZ}/vid/pf/{cod}.mp4"):
                    e["pv"] = 1
            else:
                w, hh = webp(im, f"{RAIZ}/img/p/{cod}.webp", alto=640)
                webp(im, f"{RAIZ}/img/pf/{cod}.webp", lado=1400)
                e = {"f": cod, "c": cat, "w": w, "h": hh}
            huellas[cod] = h
            codigos.append(e)
        estado["agregados"][pid] = [e["f"] for e in codigos]
        nuevos_por_post.append((cat, codigos))

    if a.marcar_todo:
        vistos |= {p["id"] for p in datos["posts"]}
    total = sum(len(c) for _, c in nuevos_por_post)
    if a.seco or not total:
        print(f"\n{total} fotos nuevas" + (" (simulación)" if a.seco else ""))
        if not a.seco:
            estado["vistos"] = sorted(vistos); json.dump(estado, open(ESTADO, "w", encoding="utf-8"), indent=1)
        return

    # orden dentro de la categoría: lo más nuevo primero (o más bajo que cualquiera)
    for cat in PREFIJO:
        mios = [e for c, cods in nuevos_por_post if c == cat for e in cods]
        if not mios:
            continue
        minimo = min([p["o"] for p in porta if p["c"] == cat] or [1])
        for k, e in enumerate(reversed(mios)):
            e["o"] = minimo - 1 - k
    # "Todas": una foto nueva cada 3, alternando publicaciones, al inicio
    colas = [list(c) for _, c in nuevos_por_post]
    nuevos = []
    while any(colas):
        for q in colas:
            if q:
                nuevos.append(q.pop(0))
    final, i = [], 0
    for e in nuevos:
        final.append(e)
        final.extend(porta[i:i + 2]); i += 2
    final.extend(porta[i:])
    guardar_pjs(s, final, m)
    json.dump(huellas, open(cache_h, "w"))
    estado["vistos"] = sorted(vistos)
    json.dump(estado, open(ESTADO, "w", encoding="utf-8"), indent=1)

    # versión de portafolio.js en index.html
    html = open(INDEX, encoding="utf-8").read()
    html2 = re.sub(r"portafolio\.js\?v=(\d+)", lambda x: f"portafolio.js?v={int(x.group(1)) + 1}", html, count=1)
    open(INDEX, "w", encoding="utf-8", newline="").write(html2)
    print(f"\n{total} fotos nuevas agregadas: " + ", ".join(e["f"] for e in nuevos))


if __name__ == "__main__":
    main()
