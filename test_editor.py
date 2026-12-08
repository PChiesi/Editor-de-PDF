"""Autoteste do motor: python test_editor.py (sem servidor, sem navegador)."""
import pymupdf

import editor_pdf as E


def make_text_pdf():
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_font(fontname="AR", fontfile=r"C:\Windows\Fonts\arial.ttf")
    pg.insert_font(fontname="TB", fontfile=r"C:\Windows\Fonts\timesbd.ttf")
    pg.draw_rect(pymupdf.Rect(60, 95, 400, 125), color=(0, 0, 0), width=0.8)  # borda de tabela
    pg.insert_text((72, 115), "Valor segurado: R$ 1.000,00", fontname="AR", fontsize=12, color=(0.1, 0.2, 0.6))
    pg.insert_text((72, 160), "Cláusula de vigência", fontname="TB", fontsize=14)
    pg.insert_textbox(pymupdf.Rect(72, 180, 400, 260), "Este parágrafo descreve as condições gerais do seguro "
                      "e será reescrito por inteiro no teste.", fontname="AR", fontsize=11)
    pg2 = doc.new_page()
    pg2.set_rotation(90)
    pg2.insert_text((72, 100), "Pagina girada", fontname="helv", fontsize=12)
    doc.subset_fonts()
    return doc.tobytes(garbage=3)


def make_scan_pdf():
    src = pymupdf.open()
    pg = src.new_page()
    pg.draw_rect(pg.rect, color=None, fill=(0.95, 0.93, 0.85))  # papel amarelado
    pg.insert_text((72, 120), "Numero do contrato 12345", fontname="helv", fontsize=16, color=(0.15, 0.15, 0.15))
    png = pg.get_pixmap(dpi=150).tobytes("png")
    doc = pymupdf.open()
    doc.new_page().insert_image(doc[0].rect, stream=png)
    return doc.tobytes()


def load(data):
    E.STATE.update(orig=data, edits=[], dicts={}, doc=E.orig_doc())


def main():
    load(make_text_pdf())
    it = E.page_items(E.orig_doc(), 0)
    byt = {s["text"]: s for s in it["spans"]}
    valor = byt["Valor segurado: R$ 1.000,00"]
    titulo = byt["Cláusula de vigência"]
    par = next(b for b in it["blocks"] if b["text"].startswith("Este parágrafo"))
    assert not it["scanned"]

    warns = E.rebuild([
        {"kind": "span", "key": valor["key"], "text": "Valor segurado: R$ 2.500.000,00"},
        {"kind": "span", "key": titulo["key"], "text": "Cláusula de vigência e renovação", "align": 0},
        {"kind": "block", "key": par["key"], "text": "Texto novo, mais longo que o original, para conferir a "
                                                     "quebra de linha automática e a redução de fonte quando "
                                                     "precisar. " * 2},
        {"kind": "add", "page": 0, "x": 72, "y": 320, "text": "Linha nova\nSegunda linha", "size": 10},
        {"kind": "add", "page": 1, "x": 72, "y": 72, "text": "Texto em pagina girada", "size": 12},
    ])
    doc = E.STATE["doc"]
    t0 = doc[0].get_text().replace("\xa0", " ")
    assert "1.000,00" not in t0, "valor antigo continua no PDF"
    assert "R$ 2.500.000,00" in t0 and "renovação" in t0 and "Segunda linha" in t0
    assert "condições gerais" not in t0 and "automática" in t0
    assert len(doc[0].get_drawings()) >= 1, "borda da tabela foi apagada"
    fonts = {f[3].split("+")[-1] for f in doc[0].get_fonts()}
    print("fontes na página 1:", fonts)
    print("avisos:", warns)
    # texto adicionado em página girada deve sair na horizontal na tela
    lines = [l for b in doc[1].get_text("dict")["blocks"] for l in b.get("lines", [])
             if "girada" in "".join(s["text"] for s in l["spans"]) and "Texto" in "".join(s["text"] for s in l["spans"])]
    assert lines, "texto na página girada não foi escrito"
    d = pymupdf.Point(lines[0]["dir"]) * doc[1].rotation_matrix - pymupdf.Point(0, 0) * doc[1].rotation_matrix
    print("direção na tela (página girada):", round(d.x, 2), round(d.y, 2))
    assert abs(d.y) < 0.01 and d.x > 0, "texto novo saiu torto na página girada"

    open("saida-teste.pdf", "wb").write(E.save_bytes(doc))
    # substituir em todo o documento, respeitando edição já feita
    edits, n = E.replace_all("segurado", "garantido", False, E.STATE["edits"])
    assert n == 1 and "garantido" in edits[0]["text"], (n, edits[0])
    # apagar trecho
    E.rebuild([{"kind": "span", "key": titulo["key"], "text": ""}])
    assert "Cláusula" not in E.STATE["doc"][0].get_text()

    # escaneado
    load(make_scan_pdf())
    it = E.page_items(E.orig_doc(), 0)
    assert it["scanned"] and not it["spans"]
    rect = [70, 104, 300, 125]
    E.rebuild([{"kind": "ocr", "page": 0, "rect": rect, "base": 120, "text": "Numero do contrato 99999"}])
    pg = E.STATE["doc"][0]
    assert "99999" in pg.get_text()
    bg, fg = E.sample_colors(E.orig_doc()[0], pymupdf.Rect(rect))
    print("fundo amostrado:", [round(c, 2) for c in bg], "tinta:", [round(c, 2) for c in fg])
    assert bg[2] < 0.9 and bg[0] > 0.9, "não pegou a cor do papel"
    open("saida-teste-scan.pdf", "wb").write(E.save_bytes(E.STATE["doc"]))
    print("OK")


if __name__ == "__main__":
    main()

