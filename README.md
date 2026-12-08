# Editor de PDF

Edita o texto de um PDF direto na página: troca palavras e números, reescreve parágrafos, adiciona texto novo, substitui um termo no documento inteiro e corrige PDFs escaneados.

**Usar online:** https://pchiesi.github.io/Editor-de-PDF/

O texto antigo é apagado do arquivo, e não só coberto por um retângulo branco. Ele some também da busca e do copiar e colar.

## Como funciona

- **Trecho:** clique numa palavra ou número e digite o texto novo. A fonte, o tamanho e a cor são mantidos sempre que possível.
- **Parágrafo:** reescreve um bloco inteiro, com o mesmo espaçamento entre linhas e o mesmo alinhamento (inclusive justificado).
- **Novo texto:** escreve em qualquer ponto da página.
- **Localizar e substituir:** troca um termo em todas as páginas de uma vez.
- **PDF escaneado:** reconhece o texto da imagem e reescreve a linha com a cor do papel e da tinta da própria página.
- PDF com senha, aviso de assinatura digital, desfazer e lista de alterações.

O botão **Manual** dentro do editor explica cada passo.

## Privacidade

Na versão online, o PDF é processado no próprio navegador, com Python rodando em WebAssembly ([Pyodide](https://pyodide.org)). O arquivo não é enviado a nenhum servidor. A internet só é usada para baixar o editor na primeira visita e o leitor de texto de páginas escaneadas.

## Rodar no computador (Windows)

Com Python e PyMuPDF instalados (`pip install pymupdf`), dê dois cliques em `Abrir Editor de PDF.bat`. Nesse modo o editor usa as fontes instaladas no Windows quando precisa trocar a fonte de um trecho; online, usa Helvetica, Times ou Courier.

## Arquivos

- `index.html`: a interface.
- `editor_pdf.py`: o motor de edição (o mesmo arquivo roda no servidor local e no navegador).
- `test_editor.py`: autoteste do motor (`python test_editor.py`).

## Licenças

O código deste repositório está sob a licença MIT. O editor usa o [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (AGPL-3.0) e o [Tesseract.js](https://github.com/naptha/tesseract.js) (Apache-2.0), carregados de CDN.
