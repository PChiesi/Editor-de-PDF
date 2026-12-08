"""Editor de PDF local: servidor HTTP em 127.0.0.1 + interface em index.html.

As edições ficam numa lista; a cada mudança o documento é reconstruído a partir
do original, então desfazer é só voltar a lista anterior.
"""
import json
import re
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pymupdf

HERE = Path(__file__).parent
WINFONTS = Path(r"C:\Windows\Fonts")
# ligaduras expandidas: "fi" vira dois caracteres editáveis, não "ﬁ"
TFLAGS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_LIGATURES
# família -> (normal, negrito, itálico, negrito itálico) em C:\Windows\Fonts
SYSFONTS = {
    "arial": ("arial", "arialbd", "ariali", "arialbi"),
    "helvetica": ("arial", "arialbd", "ariali", "arialbi"),
    "calibri": ("calibri", "calibrib", "calibrii", "calibriz"),
    "cambria": ("cambria.ttc", "cambriab", "cambriai", "cambriaz"),
    "timesnewroman": ("times", "timesbd", "timesi", "timesbi"),
    "times": ("times", "timesbd", "timesi", "timesbi"),
    "georgia": ("georgia", "georgiab", "georgiai", "georgiaz"),
    "verdana": ("verdana", "verdanab", "verdanai", "verdanaz"),
    "tahoma": ("tahoma", "tahomabd", "tahoma", "tahomabd"),
    "segoeui": ("segoeui", "segoeuib", "segoeuii", "segoeuiz"),
    "trebuchet": ("trebuc", "trebucbd", "trebucit", "trebucbi"),
    "courier": ("cour", "courbd", "couri", "courbi"),
}
BASE14 = {"sans": ("helv", "hebo", "heit", "hebi"), "serif": ("tiro", "tibo", "tiit", "tibi"),
          "mono": ("cour", "cobo", "coit", "cobi")}

# shortcut: estado único em memória, um documento por vez; serve para uso local de uma pessoa.
STATE = {"orig": None, "name": "", "edits": [], "doc": None, "dicts": {}}


# ---------- leitura do original ----------

def orig_doc():
    return pymupdf.open(stream=STATE["orig"], filetype="pdf")


def page_dict(doc, pno):
    if pno not in STATE["dicts"]:
        d = doc[pno].get_text("dict", flags=TFLAGS)
        for blk in d["blocks"]:
            for line in blk.get("lines", []):
                for sp in line["spans"]:
                    sp["text"] = sp["text"].replace("\xa0", " ")  # muitos PDFs gravam espaço como NBSP
        STATE["dicts"][pno] = d
    return STATE["dicts"][pno]


def horizontal(line):
    dx, dy = line["dir"]
    return abs(dy) < 0.01 and dx > 0


def find_span(doc, key):
    """key = 'p:b:l:s' -> (page, block, line, span)."""
    p, b, l, s = (int(x) for x in key.split(":"))
    blk = page_dict(doc, p)["blocks"][b]
    line = blk["lines"][l]
    return doc[p], blk, line, line["spans"][s]


def block_text(blk):
    """Texto corrido do bloco (quebra só onde o parágrafo termina) e alinhamento provável 0-3."""
    lines = [ln for ln in blk["lines"] if horizontal(ln) and "".join(s["text"] for s in ln["spans"]).strip()]
    if not lines:
        return "", 0
    x0, x1 = blk["bbox"][0], blk["bbox"][2]
    width = max(x1 - x0, 1)
    out = ""
    for i, ln in enumerate(lines):
        t = "".join(s["text"] for s in ln["spans"]).strip()
        short = ln["bbox"][2] < x1 - width * 0.15  # linha curta = fim de parágrafo
        if i == len(lines) - 1:
            out += t
        elif t.endswith("-") and not short:
            out += t[:-1]  # hifenização no fim da linha
        else:
            out += t + ("\n" if short else " ")
    lefts = [ln["bbox"][0] - x0 for ln in lines]
    rights = [x1 - ln["bbox"][2] for ln in lines]
    align = 0
    if len(lines) > 2 and all(r < 2 for r in rights[:-1]) and all(l < 2 for l in lefts):
        align = 3
    elif len(lines) > 1 and all(abs(l - r) < 3 for l, r in zip(lefts, rights)) and max(lefts) > 3:
        align = 1
    elif len(lines) > 1 and all(r < 2 for r in rights) and max(lefts) > 3:
        align = 2
    return out, align


def page_items(doc, pno):
    page = doc[pno]
    rot = page.rotation_matrix
    spans, blocks = [], []
    for bi, blk in enumerate(page_dict(doc, pno)["blocks"]):
        if blk["type"] != 0:
            continue
        for li, line in enumerate(blk["lines"]):
            if not horizontal(line):
                continue
            for si, sp in enumerate(line["spans"]):
                if not sp["text"].strip():
                    continue
                spans.append({"key": f"{pno}:{bi}:{li}:{si}", "text": sp["text"],
                              "bbox": list(pymupdf.Rect(sp["bbox"]) * rot),
                              "font": sp["font"], "size": round(sp["size"], 1)})
        text, align = block_text(blk)
        if text.strip():
            blocks.append({"key": f"{pno}:b{bi}", "text": text, "align": align,
                           "bbox": list(pymupdf.Rect(blk["bbox"]) * rot)})
    scanned = not spans and bool(page.get_images())
    return {"spans": spans, "blocks": blocks, "scanned": scanned}


# ---------- fontes ----------

def style_of(span):
    name = span["font"].lower()
    bold = bool(span["flags"] & 16) or "bold" in name or "black" in name or "heavy" in name
    italic = bool(span["flags"] & 2) or "italic" in name or "oblique" in name
    return bold, italic


def pick_font(doc, page, span, text):
    """Devolve (alias, buffer_ou_None, base14_ou_None, pymupdf.Font)."""
    need = {c for c in text if not c.isspace()}
    base = span["font"].split("+")[-1]
    # 1) a própria fonte embutida, se tiver todos os caracteres do texto novo
    for xref, ext, _t, basefont, *_ in page.get_fonts():
        if basefont.split("+")[-1] != base or ext in ("n/a", ""):
            continue
        try:
            buf = doc.extract_font(xref)[3]
            f = pymupdf.Font(fontbuffer=buf)
            if buf and all(f.has_glyph(ord(c)) for c in need):
                return f"E{xref}", buf, None, f
        except Exception:
            pass
        break
    bold, italic = style_of(span)
    idx = (1 if bold else 0) + (2 if italic else 0)  # posição na tupla de SYSFONTS
    # 2) mesma família instalada no Windows
    key = re.sub(r"[^a-z]", "", base.lower().replace("mt", "").replace("ps", ""))
    for fam, files in SYSFONTS.items():
        if key.startswith(fam) or fam in key:
            path = WINFONTS / (files[idx] if "." in files[idx] else files[idx] + ".ttf")
            if path.exists():
                buf = path.read_bytes()
                return f"S{fam}{idx}", buf, None, pymupdf.Font(fontbuffer=buf)
    # 3) genérica pelo estilo (serifada, monoespaçada ou sem serifa)
    kind = "mono" if span["flags"] & 8 else "serif" if span["flags"] & 4 else "sans"
    fam = {"mono": "courier", "serif": "times", "sans": "arial"}[kind]
    path = WINFONTS / (SYSFONTS[fam][idx] + ".ttf")
    if path.exists():
        buf = path.read_bytes()
        return f"S{fam}{idx}", buf, None, pymupdf.Font(fontbuffer=buf)
    b14 = BASE14[kind][idx]
    return b14, None, b14, pymupdf.Font(b14)


def simple_font(family, bold):
    files = SYSFONTS[{"serif": "times", "mono": "courier"}.get(family, "arial")]
    path = WINFONTS / (files[1 if bold else 0] + ".ttf")
    if path.exists():
        buf = path.read_bytes()
        return f"N{family}{int(bold)}", buf, None, pymupdf.Font(fontbuffer=buf)
    b14 = BASE14.get(family, BASE14["sans"])[1 if bold else 0]
    return b14, None, b14, pymupdf.Font(b14)


def register(page, font):
    alias, buf, b14, _ = font
    if buf:
        page.insert_font(fontname=alias, fontbuffer=buf)
    return alias


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


# ---------- amostragem de cor (páginas escaneadas) ----------

def sample_colors(page, rect):
    pix = page.get_pixmap(clip=rect + (-2, -2, 2, 2), dpi=144, colorspace=pymupdf.csRGB, alpha=False)
    w, h, s = pix.width, pix.height, pix.samples
    px = [tuple(s[i:i + 3]) for i in range(0, len(s), 3)]
    if not px:
        return (1, 1, 1), (0, 0, 0)
    border = [px[i] for i in range(len(px)) if i < w or i >= (h - 1) * w or i % w in (0, w - 1)]
    bg = tuple(sorted(c[k] for c in border)[len(border) // 2] for k in range(3))
    dist = sorted(px, key=lambda c: -sum(abs(c[k] - bg[k]) for k in range(3)))
    ink = dist[:max(1, len(dist) // 10)]
    fg = tuple(sum(c[k] for c in ink) / len(ink) for k in range(3))
    return tuple(v / 255 for v in bg), tuple(v / 255 for v in fg)


# ---------- aplicar edições ----------

def fit_x(fontobj, text, size, x0, limit):
    """Largura do texto e fator de compressão horizontal para caber até `limit`."""
    width = fontobj.text_length(text, fontsize=size)
    avail = limit - x0
    if width <= avail or width == 0:
        return width, 1.0, False
    scale = max(avail / width, 0.75)
    return width * scale, scale, scale * width > avail + 0.5


def plan_span(doc, e, warns):
    page, blk, line, sp = find_span(doc, e["key"])
    text = e["text"]
    r = pymupdf.Rect(sp["bbox"])
    plan = {"page": page.number, "redact": [inset(r)], "fill": False, "writes": []}
    if not text:
        return plan
    font = pick_font(doc, page, sp, text)
    spans = line["spans"]
    i = spans.index(sp)
    nxt = next((s for s in spans[i + 1:] if s["text"].strip()), None)
    limit = nxt["bbox"][0] - 1 if nxt else page.rect.x1 - 28
    if e.get("align") in (1, 2):  # centro/fim: cresce para os dois lados ou para a esquerda
        limit = max(limit, r.x1)
    width, scale, over = fit_x(font[3], text, sp["size"], r.x0, limit if e.get("align", 0) == 0 else page.rect.x1)
    x = r.x0
    if e.get("align") == 1:
        x = r.x0 + (r.width - width) / 2
    elif e.get("align") == 2:
        x = r.x1 - width
    if scale < 1:
        warns.append(f"Pág. {page.number + 1}: “{text[:30]}” foi comprimido a {round(scale * 100)}% para caber.")
    if over:
        warns.append(f"Pág. {page.number + 1}: “{text[:30]}” ainda passa do espaço original. Encurte o texto ou use o modo Parágrafo.")
    plan["writes"].append({"kind": "line", "font": font, "point": (x, sp["origin"][1]), "text": text,
                           "size": sp["size"], "color": pymupdf.sRGB_to_pdf(sp["color"]), "scale": scale})
    return plan


def plan_block(doc, e, warns):
    p, b = e["key"].split(":b")
    page = doc[int(p)]
    blk = page_dict(doc, int(p))["blocks"][int(b)]
    lines = [ln for ln in blk["lines"] if horizontal(ln)]
    spans = [s for ln in lines for s in ln["spans"] if s["text"].strip()]
    plan = {"page": page.number, "redact": [inset(pymupdf.Rect(s["bbox"])) for s in spans],
            "fill": False, "writes": []}
    if not e["text"].strip() or not spans:
        return plan
    sp = max(spans, key=lambda s: len(s["text"]))  # estilo dominante do parágrafo
    font = pick_font(doc, page, sp, e["text"])
    lh = 1.2
    if len(lines) > 1:
        lh = max(1.0, (lines[1]["spans"][0]["origin"][1] - lines[0]["spans"][0]["origin"][1]) / sp["size"])
    rect = pymupdf.Rect(blk["bbox"])
    # pode descer até o próximo bloco abaixo (ou a margem) antes de precisar reduzir a fonte
    below = [o["bbox"][1] for o in page_dict(doc, page.number)["blocks"]
             if o is not blk and o["bbox"][1] >= rect.y1 - 1 and o["bbox"][0] < rect.x1 and o["bbox"][2] > rect.x0]
    bottom = min(below, default=page.rect.y1 - 28) - 2
    plan["writes"].append({"kind": "box", "font": font, "rect": rect, "bottom": max(bottom, rect.y1),
                           "first": lines[0]["spans"][0]["origin"][1], "text": e["text"], "size": sp["size"],
                           "color": pymupdf.sRGB_to_pdf(sp["color"]), "align": e.get("align", 0), "lh": lh,
                           "page": page.number + 1})
    return plan


def wrap(fontobj, text, size, width):
    """Quebra por palavras na largura real da fonte. Devolve [(palavras, é_fim_de_parágrafo)]."""
    out = []
    for para in text.split("\n"):
        words, cur = para.split(), []
        for w in words:
            if cur and fontobj.text_length(" ".join(cur + [w]), fontsize=size) > width:
                out.append((cur, False))
                cur = []
            cur.append(w)
        out.append((cur, True))
    return out


def layout_box(page, w, alias):
    rect, f = w["rect"], w["font"][3]
    asc = w["first"] - rect.y0  # distância do topo até a primeira linha base, como no original
    for factor in [1 - i * 0.04 for i in range(11)]:  # até 60% do tamanho
        size = w["size"] * factor
        step = w["lh"] * size
        rows = wrap(f, w["text"], size, rect.width)
        if w["first"] + (asc * (factor - 1)) + step * (len(rows) - 1) <= w["bottom"] or factor < 0.61:
            break
    y = rect.y0 + asc * factor
    for words, last in rows:
        if words:
            line = " ".join(words)
            lw = f.text_length(line, fontsize=size)
            if w["align"] == 3 and not last and len(words) > 1:  # justificado: espalha o espaço entre palavras
                gap = (rect.width - sum(f.text_length(x, fontsize=size) for x in words)) / (len(words) - 1)
                x = rect.x0
                for word in words:
                    page.insert_text((x, y), word, fontsize=size, fontname=alias, color=w["color"])
                    x += f.text_length(word, fontsize=size) + gap
            else:
                x = rect.x0 + {1: (rect.width - lw) / 2, 2: rect.width - lw}.get(w["align"], 0)
                page.insert_text((x, y), line, fontsize=size, fontname=alias, color=w["color"])
        y += step
    return factor, y - step


def plan_add(doc, e, warns):
    page = doc[e["page"]]
    pt = pymupdf.Point(e["x"], e["y"]) * page.derotation_matrix
    font = simple_font(e.get("family", "sans"), e.get("bold", False))
    size = float(e.get("size", 11))
    writes = [{"kind": "line", "font": font, "point": (pt.x, pt.y + i * size * 1.25), "text": t, "size": size,
               "color": hex_rgb(e.get("color", "#000000")), "scale": 1.0, "rotate": page.rotation}
              for i, t in enumerate(e["text"].split("\n")) if t]
    if page.rotation:  # linhas seguintes descem na direção da página exibida
        writes = [{**w, "point": tuple(pymupdf.Point(e["x"], e["y"] + i * size * 1.25) * page.derotation_matrix)}
                  for i, w in enumerate(writes)]
    return {"page": page.number, "redact": [], "fill": False, "writes": writes}


def plan_ocr(doc, e, warns):
    page = doc[e["page"]]
    r = pymupdf.Rect(e["rect"]) * page.derotation_matrix
    bg, fg = sample_colors(page, r)
    plan = {"page": page.number, "redact": [r], "fill": bg, "image": True, "writes": []}
    if not e["text"]:
        return plan
    h = e["base"] - e["rect"][1]
    size = max(4.0, h / 0.78)  # topo da linha lida até a base ≈ 0,78 do corpo da fonte (medido)
    font = simple_font("sans", False)
    disp_x0 = e["rect"][0]
    width, scale, over = fit_x(font[3], e["text"], size, disp_x0, e["rect"][2] + size * 2)
    if scale < 1:
        warns.append(f"Pág. {page.number + 1}: “{e['text'][:30]}” foi comprimido a {round(scale * 100)}% para caber.")
    pt = pymupdf.Point(disp_x0, e["base"]) * page.derotation_matrix
    plan["writes"].append({"kind": "line", "font": font, "point": (pt.x, pt.y), "text": e["text"], "size": size,
                           "color": fg, "scale": scale, "rotate": page.rotation})
    return plan


def inset(r):
    # encolhe na vertical para não apagar letras das linhas vizinhas
    dy = r.height * 0.2
    return pymupdf.Rect(r.x0 + 0.3, r.y0 + dy, r.x1 - 0.3, r.y1 - dy)


def write(page, w, warns):
    alias = register(page, w["font"])
    if w["kind"] == "line":
        pt = pymupdf.Point(w["point"])
        morph = (pt, pymupdf.Matrix(w["scale"], 1)) if w["scale"] < 1 else None
        page.insert_text(pt, w["text"], fontsize=w["size"], fontname=alias, color=w["color"],
                         morph=morph, rotate=w.get("rotate", 0))
        return
    factor, last_y = layout_box(page, w, alias)
    if last_y > w["bottom"]:
        warns.append(f"Pág. {w['page']}: o parágrafo novo passou do espaço disponível e encostou no texto de baixo. "
                     "Encurte o texto ou divida em dois.")
    elif factor < 1:
        warns.append(f"Pág. {w['page']}: a fonte do parágrafo foi reduzida a {round(factor * 100)}% para caber.")


PLANNERS = {"span": plan_span, "block": plan_block, "add": plan_add, "ocr": plan_ocr}


def rebuild(edits):
    doc = orig_doc()
    warns, plans = [], []
    for e in edits:  # planejar tudo antes de alterar (amostragem de cor usa a página intacta)
        plans.append(PLANNERS[e.get("kind", "span")](doc, e, warns))
    for pno in sorted({p["page"] for p in plans}):
        page = doc[pno]
        mine = [p for p in plans if p["page"] == pno]
        has_img = any(p.get("image") for p in mine)
        for p in mine:
            for r in p["redact"]:
                page.add_redact_annot(r, fill=p["fill"], cross_out=False)
        if any(p["redact"] for p in mine):
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_PIXELS if has_img else pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED if has_img else pymupdf.PDF_REDACT_LINE_ART_NONE)
        for p in mine:
            for w in p["writes"]:
                write(page, w, warns)
    STATE["doc"], STATE["edits"] = doc, edits
    return warns


def save_bytes(doc):
    copy = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    try:
        copy.subset_fonts()  # fontes do Windows entram inteiras; aqui ficam só os caracteres usados
    except Exception:
        pass
    return copy.tobytes(garbage=3, deflate=True)


def replace_all(find, repl, case, edits):
    flags = 0 if case else re.I
    pat = re.compile(re.escape(find), flags)
    edits = [dict(e) for e in edits]
    count = 0
    for e in edits:
        if e.get("text") and pat.search(e["text"]):
            count += len(pat.findall(e["text"]))
            e["text"] = pat.sub(lambda m: repl, e["text"])
    done = {e.get("key") for e in edits}
    blocked = {e["key"].replace(":b", ":") for e in edits if e.get("kind") == "block"}  # "p:bN" -> "p:N"
    doc = orig_doc()
    for pno in range(len(doc)):
        for sp in page_items(doc, pno)["spans"]:
            p, b, *_ = sp["key"].split(":")
            if sp["key"] in done or f"{p}:{b}" in blocked or not pat.search(sp["text"]):
                continue
            count += len(pat.findall(sp["text"]))
            edits.append({"kind": "span", "key": sp["key"], "text": pat.sub(lambda m: repl, sp["text"]),
                          "old": sp["text"], "page": pno})
    return edits, count


# ---------- rotas (as mesmas no servidor local e no navegador via Pyodide) ----------

def _json(obj, code=200):
    return code, "application/json", json.dumps(obj, ensure_ascii=False).encode()


def route(method, path, query, body, headers):
    """-> (status, content-type, bytes). `headers` é um dict com X-Name / X-Password."""
    body = body.to_bytes() if hasattr(body, "to_bytes") else bytes(body or b"")  # Uint8Array no Pyodide
    q = dict(query or {})
    hdr = lambda k: (headers or {}).get(k, "") or ""
    try:
        if path == "/ping":
            return 200, "text/plain", b"editor-pdf"
        if method == "POST" and path == "/open":
            data = body
            doc = pymupdf.open(stream=data, filetype="pdf")
            if doc.needs_pass:
                pw = hdr("X-Password")
                if not pw or not doc.authenticate(pw):
                    return _json({"needPassword": True, "wrong": bool(pw)})
                data = doc.tobytes()  # guarda já descriptografado
                doc = pymupdf.open(stream=data, filetype="pdf")
            if not doc.is_pdf or len(doc) == 0:
                return _json({"error": "O arquivo não é um PDF válido."}, 400)
            STATE.update(orig=data, name=hdr("X-Name") or "documento.pdf", edits=[], doc=doc, dicts={})
            signed = any(w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE
                         for pg in doc for w in (pg.widgets() or []))
            pages = [{"w": pg.rect.width, "h": pg.rect.height} for pg in doc]
            return _json({"pages": pages, "signed": signed, "hadPassword": bool(hdr("X-Password"))})
        if STATE["orig"] is None:
            return _json({"error": "Abra um PDF primeiro."}, 400)
        if path == "/render":
            doc = orig_doc() if q.get("orig") else STATE["doc"]
            z = float(q.get("zoom", 1.5))
            pix = doc[int(q["page"])].get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
            return 200, "image/png", pix.tobytes("png")
        if path == "/items":
            return _json(page_items(orig_doc(), int(q["page"])))
        if path == "/save":
            return 200, "application/pdf", save_bytes(STATE["doc"])
        req = json.loads(body or b"{}")
        if path == "/edits":
            return _json({"warnings": rebuild(req["edits"])})
        if path == "/replace":
            edits, count = replace_all(req["find"], req["repl"], req.get("case", False), req["edits"])
            return _json({"edits": edits, "count": count})
        return _json({"error": "Endereço desconhecido."}, 404)
    except Exception as ex:  # erro vira mensagem na tela, não derruba nada
        return _json({"error": f"{type(ex).__name__}: {ex}"}, 500)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self, method):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html", "/editor_pdf.py"):
            f = HERE / ("index.html" if u.path != "/editor_pdf.py" else "editor_pdf.py")
            return self.reply(200, "text/html; charset=utf-8" if f.suffix == ".html" else "text/plain; charset=utf-8",
                              f.read_bytes())
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))) if method == "POST" else b""
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        hdrs = {k: self.headers.get(k, "") for k in ("X-Name", "X-Password")}
        self.reply(*route(method, u.path, q, body, hdrs))

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")


def main():
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0
    srv = HTTPServer(("127.0.0.1", port), H)  # uma requisição por vez: o documento MuPDF não é thread-safe
    url = f"http://127.0.0.1:{srv.server_port}/"
    print(f"Editor de PDF aberto em {url}\nFeche esta janela para encerrar.")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    srv.serve_forever()


if __name__ == "__main__":
    main()