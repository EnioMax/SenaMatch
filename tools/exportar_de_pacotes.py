"""Reconstrói a carga do D1 a partir dos pacotes ZIP do catálogo (R2), sem precisar do segredo.

Serve quando o catálogo oficial já existe nos pacotes (conferidos por SHA-256 em docs/PACOTES_R2.md) e o segredo, o código
ou as âncoras não podem ser reproduzidos agora. Lê os CSV (Lote;Jogo;D1..D6, largura fixa), valida a numeração contínua,
as regras v5 e 5 jogos por lote, e grava o MESMO formato do exportador: `lotes_carga_NNN.sql` (com `catalogo_meta` no fim do
último arquivo), `lotes_carga_manifesto.json` e o manifesto público `catalogo_manifesto.json`.

O ID do catálogo vem do nome dos pacotes (ou de --id-catalogo). Como o segredo não é conhecido, o manifesto público fica
com `ancoras_sha256` nulo: o app confere ID, totais e a amostra de lotes, e a checagem das âncoras é dispensada.

Uso (a partir da raiz do repositório), com os ZIPs baixados do R2 em `pacotes/`:
    for i in 01 02 03 04 05; do npx wrangler r2 object get senamatch-pacotes/senamatch_593775_F00C-3C48_pacote${i}de5.zip \
        --file pacotes/senamatch_593775_F00C-3C48_pacote${i}de5.zip --remote; done
    streamlit/.venv/bin/python tools/exportar_de_pacotes.py --pacotes pacotes
"""

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "streamlit"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import exportar_lotes_d1 as export

import manifesto as mf
import nucleo as n

LARGURA_LINHA = n.BYTES_PREFIXO_CSV + 3 * n.COLUNAS_POR_BLOCO  # 'LLLLLLL;J;' + 6 x 'DD;' (o último ';' vira '\n')
NOME_PACOTE = re.compile(r"senamatch_(?P<codigo>[^_]+)_(?P<id>[0-9A-F]{4}-[0-9A-F]{4})_pacote(?P<n>\d+)de(?P<total>\d+)\.zip")
LINHA_TABELA = re.compile(r"\|\s*`(?P<nome>[^`]+\.zip)`\s*\|[^|]*\|\s*`(?P<sha>[0-9a-f]{64})`\s*\|")


class CatalogoDePacotes:
    """Interface mínima de `Catalogo` sobre os jogos lidos dos pacotes: `jogos` tem shape (lotes, 5, 6)."""

    def __init__(self, jogos: np.ndarray, jogos_descartados: int):
        self.jogos = jogos
        self.total_lotes = len(jogos)
        self.total_jogos = self.total_lotes * n.JOGOS_POR_LOTE
        self.jogos_descartados = jogos_descartados
        self.total_aprovados = self.total_jogos + jogos_descartados

    def gerar_lotes(self, numeros):
        numeros = np.asarray(numeros, dtype=np.int64)
        if len(numeros) and (numeros.min() < 0 or numeros.max() >= self.total_lotes):
            raise ValueError("Lote fora do catálogo.")
        lotes = self.jogos[numeros]
        return np.zeros_like(lotes), lotes


def ler_csv(dados: bytes, primeiro_jogo: int, rotulo: str) -> np.ndarray:
    """Dezenas (n, 6) do CSV de largura fixa; confere cabeçalho, separadores e a sequência Lote/Jogo a partir de `primeiro_jogo`."""
    cabecalho = n.CABECALHO_CSV.encode()
    if not dados.startswith(cabecalho):
        raise ValueError(f"{rotulo}: cabeçalho inesperado.")
    corpo = dados[len(cabecalho):]
    if len(corpo) % LARGURA_LINHA:
        raise ValueError(f"{rotulo}: tamanho fora do formato de largura fixa (arquivo cortado?).")
    linhas = np.frombuffer(corpo, dtype=np.uint8).reshape(-1, LARGURA_LINHA)
    digitos = linhas[:, :7].astype(np.int64) - 48
    if (linhas[:, 7] != ord(";")).any() or (linhas[:, 9] != ord(";")).any() or (linhas[:, -1] != ord("\n")).any() or ((digitos < 0) | (digitos > 9)).any():
        raise ValueError(f"{rotulo}: linhas fora do formato Lote;Jogo;D1..D6.")
    lotes = digitos @ (10 ** np.arange(6, -1, -1))
    jogos = linhas[:, 8].astype(np.int64) - 48
    sequencia = np.arange(primeiro_jogo, primeiro_jogo + len(linhas))
    if (lotes != sequencia // n.JOGOS_POR_LOTE + 1).any() or (jogos != sequencia % n.JOGOS_POR_LOTE + 1).any():
        raise ValueError(f"{rotulo}: a numeração de lotes/jogos não é contínua a partir do lote {primeiro_jogo // n.JOGOS_POR_LOTE + 1}.")
    colunas = [linhas[:, n.BYTES_PREFIXO_CSV + 3 * k : n.BYTES_PREFIXO_CSV + 3 * k + 2].astype(np.int16) - 48 for k in range(n.COLUNAS_POR_BLOCO)]
    dezenas = np.stack([c[:, 0] * 10 + c[:, 1] for c in colunas], axis=1)
    if ((dezenas < 1) | (dezenas > 60)).any():
        raise ValueError(f"{rotulo}: dezena fora de 01 a 60.")
    return dezenas.astype(np.uint8)


def descobrir_pacotes(pasta: Path) -> tuple[list[Path], str, str]:
    """ZIPs da pasta, em ordem, completos (1..M) e todos do mesmo código e ID de catálogo."""
    encontrados = []
    for caminho in sorted(pasta.glob("senamatch_*_pacote*de*.zip")):
        achado = NOME_PACOTE.fullmatch(caminho.name)
        if achado:
            encontrados.append((int(achado["n"]), int(achado["total"]), achado["codigo"], achado["id"], caminho))
    if not encontrados:
        raise ValueError(f"Nenhum pacote senamatch_<codigo>_<ID>_pacoteNNdeM.zip em {pasta}.")
    if len({(codigo, id_catalogo, total) for _, total, codigo, id_catalogo, _ in encontrados}) != 1:
        raise ValueError("Há pacotes de catálogos diferentes (código, ID ou total) na mesma pasta.")
    _, total, codigo, id_catalogo, _ = encontrados[0]
    if [numero for numero, *_ in encontrados] != list(range(1, total + 1)):
        raise ValueError(f"Faltam pacotes: esperados 1 a {total}, encontrados {[e[0] for e in encontrados]}.")
    return [e[4] for e in encontrados], codigo, id_catalogo


def conferir_sha256(pacotes: list[Path], tabela: Path) -> list[str]:
    """Compara o SHA-256 de cada pacote com a tabela de docs/PACOTES_R2.md; devolve os problemas."""
    esperado = {m["nome"]: m["sha"] for m in LINHA_TABELA.finditer(tabela.read_text(encoding="utf-8"))} if tabela.is_file() else {}
    problemas = []
    for caminho in pacotes:
        if caminho.name not in esperado:
            problemas.append(f"{caminho.name}: não consta em {tabela.name} (SHA-256 não conferido).")
            continue
        h = hashlib.sha256()
        with caminho.open("rb") as arq:
            for bloco in iter(lambda: arq.read(1 << 20), b""):
                h.update(bloco)
        if h.hexdigest() != esperado[caminho.name]:
            problemas.append(f"{caminho.name}: SHA-256 difere do registrado em {tabela.name}.")
    return problemas


def ler_pacotes(pacotes: list[Path]) -> np.ndarray:
    """Jogos (lotes, 5, 6) de todos os CSV dos pacotes, na ordem, validando a continuidade da numeração."""
    partes, lidos = [], 0
    for caminho in pacotes:
        with zipfile.ZipFile(caminho) as zf:
            for nome in sorted(zf.namelist(), key=lambda x: int(re.search(r"_parte(\d+)de", x)[1])):
                dezenas = ler_csv(zf.read(nome), lidos, f"{caminho.name}:{nome}")
                partes.append(dezenas)
                lidos += len(dezenas)
    if lidos % n.JOGOS_POR_LOTE:
        raise ValueError("O total de jogos não é múltiplo de 5: pacotes incompletos.")
    return np.concatenate(partes).reshape(-1, n.JOGOS_POR_LOTE, n.COLUNAS_POR_BLOCO)


def ler_argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--pacotes", type=Path, default=Path("pacotes"), help="Pasta com os ZIPs baixados do R2 (padrão: pacotes/).")
    p.add_argument("--id-catalogo", default=None, help="ID esperado; por padrão, o dos nomes dos pacotes. Se informado, tem de coincidir.")
    p.add_argument("--tabela-sha256", type=Path, default=RAIZ / "docs" / "PACOTES_R2.md", help="Tabela de SHA-256 dos pacotes (padrão: docs/PACOTES_R2.md).")
    p.add_argument("--jogos-descartados", type=int, default=3, help="Jogos aprovados fora de lotes completos (padrão: 3, como no catálogo v5).")
    p.add_argument("--saida", type=Path, default=Path("lotes_carga.sql"), help="Arquivo SQL de saída (padrão: lotes_carga.sql).")
    p.add_argument("--lotes-por-arquivo", type=int, default=250_000, help="Máximo de lotes por arquivo SQL (padrão: 250000).")
    p.add_argument("--manifesto-publico", type=Path, default=mf.MANIFESTO_PUBLICO, help="Onde gravar catalogo_manifesto.json.")
    p.add_argument("--sobrescrever", action="store_true", help="Remove a saída anterior (SQL e manifesto) antes de gravar.")
    p.add_argument("--ignorar-sha256", action="store_true", help="Não aborta se o SHA-256 de um pacote divergir ou faltar na tabela.")
    args = p.parse_args(argv)
    if args.lotes_por_arquivo <= 0:
        p.error("--lotes-por-arquivo deve ser positivo.")
    return args


def main(argv: list[str] | None = None) -> None:
    args = ler_argumentos(argv)
    try:
        pacotes, codigo, id_pacotes = descobrir_pacotes(args.pacotes)
    except ValueError as erro:
        sys.exit(f"erro: {erro}")
    id_catalogo = (args.id_catalogo or id_pacotes).strip().upper()
    if id_catalogo != id_pacotes:
        sys.exit(f"erro: o ID informado ({id_catalogo}) difere do dos pacotes ({id_pacotes}).")
    problemas = conferir_sha256(pacotes, args.tabela_sha256)
    if problemas and not args.ignorar_sha256:
        sys.exit("erro: pacotes não conferem com a tabela de SHA-256 (use --ignorar-sha256 só se souber o motivo):\n- " + "\n- ".join(problemas))
    try:
        export.preparar_saida(args.saida, args.sobrescrever)
    except FileExistsError as erro:
        sys.exit(f"erro: {erro}")
    print(f"Lendo {len(pacotes)} pacote(s) do catálogo {id_catalogo}...", file=sys.stderr)
    try:
        catalogo = CatalogoDePacotes(ler_pacotes(pacotes), args.jogos_descartados)
    except ValueError as erro:
        sys.exit(f"erro: {erro}")
    print(f"{catalogo.total_lotes:,} lotes lidos. Validando as regras {n.REGRAS_VERSAO} e gravando o SQL...", file=sys.stderr)

    # Semente sintética: só carrega o ID para os manifestos (criar_id_lote usa os 8 primeiros dígitos hexadecimais)
    semente = int(id_catalogo.replace("-", ""), 16) << 224
    caminhos, comandos = export.exportar(catalogo, 0, args.saida, args.lotes_por_arquivo)
    amostra_hash = mf.amostra_sha256(mf.amostra_do_catalogo(catalogo))
    export.anexar_meta(caminhos[-1], export.sql_meta(id_catalogo, catalogo.total_lotes, True, amostra_hash))
    manifesto = export.montar_manifesto(catalogo, semente, codigo, caminhos, 0, args.lotes_por_arquivo, comandos)
    manifesto["ancoras_sha256"] = None
    manifesto["amostra_sha256"] = amostra_hash
    manifesto["origem"] = "pacotes_zip"
    destino = export.caminho_do_manifesto(args.saida)
    destino.write_text(json.dumps(manifesto, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    publico = mf.montar_manifesto_publico(catalogo, semente, codigo, None)
    args.manifesto_publico.parent.mkdir(parents=True, exist_ok=True)
    args.manifesto_publico.write_text(json.dumps(publico, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{comandos:,} comandos INSERT em {len(caminhos)} arquivo(s); manifestos em {destino} e {args.manifesto_publico}.", file=sys.stderr)
    print(f"Catálogo {id_catalogo} ({n.REGRAS_VERSAO}): {catalogo.total_lotes:,} lotes, {catalogo.total_jogos:,} jogos.", file=sys.stderr)


if __name__ == "__main__":
    main()
