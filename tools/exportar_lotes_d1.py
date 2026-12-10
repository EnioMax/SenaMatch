"""Exporta lotes v5 do núcleo como SQL para importar na tabela `lotes` do Cloudflare D1.

Cada lote tem 5 jogos aprovados por `nucleo.Catalogo`. A numeração começa em 1 e segue a ordem do
catálogo v5. Por padrão, a semente é derivada de SENAMATCH_SECRET, --codigo e as âncoras, como no app.
O SQL usa INSERT OR REPLACE multi-linha (250 linhas por comando).

O segredo nunca deve ser versionado. O arquivo gerado (`lotes_carga*.sql`) contém os jogos e também
não deve ser versionado. `--semente` existe apenas para reprodução controlada; em produção prefira
SENAMATCH_SECRET e o mesmo código/âncoras usados pelo app.

Por padrão (--quantidade 0) exporta todos os lotes v5 (só os jogos que cabem em lotes completos;
excedentes aprovados permanecem fora). Um número positivo gera uma carga parcial, só para testes.
Acima de --lotes-por-arquivo (padrão 250000) a saída é dividida em arquivos sequenciais
(lotes_carga_001.sql, lotes_carga_002.sql, ...), para importar um por vez no D1 remoto.

Junto com o SQL é gravado `<saida>_manifesto.json` (identificador do catálogo, totais e SHA-256 de cada
arquivo), sem jogos e sem segredo. Se já existir saída anterior (SQL ou manifesto), o exportador recusa
continuar: apague os arquivos ou use --sobrescrever, que remove os antigos antes de gravar. Isso evita
importar no D1 um arquivo velho que sobrou de outra execução.

Travas de consistência com o app e o site:
- --id-esperado (ou SENAMATCH_ID_CATALOGO) é obrigatório na exportação completa: se o ID gerado for outro, nada é gravado.
- Na exportação completa também é gravado o manifesto público `catalogo_manifesto.json` (sem segredo, sem jogos: ID,
  regras, totais, hash das âncoras e uma amostra fixa de lotes). Versione-o: o app e tools/verificar_catalogo.py o usam.
- O fim do último arquivo SQL preenche `catalogo_meta` (ID, regras, totais, hash da amostra), lida por GET /api/catalogo.
  Como o último arquivo é o último a ser importado, o D1 só se declara completo depois de todos os lotes.

O SQL usa INSERT OR REPLACE com status 'disponivel': rode a carga completa só antes de começar a vender.
Depois das vendas, repetir a carga devolveria lotes vendidos ao estado 'disponivel'.

Uso (a partir da raiz do repositório; informe o segredo sem deixá-lo no histórico do shell):
    read -rs SENAMATCH_SECRET && export SENAMATCH_SECRET
    streamlit/.venv/bin/python tools/exportar_lotes_d1.py --codigo 593775 --id-esperado ID_DO_APP
    for f in lotes_carga_*.sql; do npx wrangler d1 execute senamatch-db --remote --yes --file "$f" || break; done
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from math import ceil
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "streamlit"))

import manifesto as mf
import nucleo as n

LINHAS_POR_INSERT = 250
LOTES_POR_FAIXA = 5_000
STATUS_INICIAL = "disponivel"
CABECALHO_INSERT = "INSERT OR REPLACE INTO lotes (numero, dezenas_unicas, mascara_bits, hash_sha256, jogos, status) VALUES\n"
CRIAR_META = (
    "CREATE TABLE IF NOT EXISTS catalogo_meta (id INTEGER PRIMARY KEY CHECK (id = 1), id_catalogo TEXT NOT NULL, "
    "regras_versao TEXT NOT NULL, total_lotes INTEGER NOT NULL, total_jogos INTEGER NOT NULL, "
    "completa INTEGER NOT NULL, amostra_sha256 TEXT NOT NULL, carregado_em TEXT NOT NULL);\n"
)


def json_compacto(jogos: list[list[int]]) -> str:
    return json.dumps(jogos, separators=(",", ":"))


def dezenas_unicas(jogos: list[list[int]]) -> str:
    return ",".join(f"{d:02d}" for d in sorted({d for jogo in jogos for d in jogo}))


def mascara_bits(jogos: list[list[int]]) -> int:
    """Inteiro de 60 bits: a dezena d liga o bit (d - 1)."""
    mascara = 0
    for jogo in jogos:
        for d in jogo:
            mascara |= 1 << (d - 1)
    return mascara


def hash_sha256(jogos: list[list[int]]) -> str:
    return hashlib.sha256(json_compacto(jogos).encode("utf-8")).hexdigest()


def aspas_sql(texto: str) -> str:
    return "'" + texto.replace("'", "''") + "'"


def linha_sql(numero: int, jogos: list[list[int]]) -> str:
    return (
        f"({numero},{aspas_sql(dezenas_unicas(jogos))},{mascara_bits(jogos)},"
        f"{aspas_sql(hash_sha256(jogos))},{aspas_sql(json_compacto(jogos))},{aspas_sql(STATUS_INICIAL)})"
    )


def validar_lote(numero: int, jogos: list[list[int]]) -> None:
    if len(jogos) != n.JOGOS_POR_LOTE or len({tuple(j) for j in jogos}) != n.JOGOS_POR_LOTE:
        raise ValueError(f"Lote {numero}: esperados {n.JOGOS_POR_LOTE} jogos distintos.")
    if any(len(j) != 6 or j != sorted(j) or len(set(j)) != 6 for j in jogos):
        raise ValueError(f"Lote {numero}: cada jogo deve ter seis dezenas distintas em ordem crescente.")
    if n.jogos_excluidos(np.array(jogos)).any():
        raise ValueError(f"Lote {numero}: contém jogo reprovado pelas regras v5.")


def inteiro(texto: str) -> int:
    return int(texto, 0)


def ler_argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--quantidade", type=int, default=0, help="Quantidade de lotes a exportar; 0 = todos (padrão: 0).")
    p.add_argument("--codigo", default="593775", help="Código global do catálogo (padrão: 593775).")
    p.add_argument(
        "--semente",
        type=inteiro,
        default=None,
        help="Semente inteira (decimal ou 0x...). Sobrescreve SENAMATCH_SECRET + --codigo.",
    )
    p.add_argument("--saida", type=Path, default=Path("lotes_carga.sql"), help="Arquivo SQL de saída (padrão: lotes_carga.sql).")
    p.add_argument(
        "--lotes-por-arquivo",
        type=int,
        default=250_000,
        help="Máximo de lotes por arquivo; acima disso divide em <saida>_001.sql, _002.sql... (padrão: 250000).",
    )
    p.add_argument("--ancoras", type=Path, default=n.ARQUIVO_ANCORAS_PADRAO, help="JSON com as 30 âncoras (padrão: ancoras_padrao.json).")
    p.add_argument(
        "--id-esperado",
        default=os.environ.get("SENAMATCH_ID_CATALOGO"),
        help="ID do catálogo oficial (o 'ID do conjunto' do app, ex.: F00C-3C48). Se o ID gerado for outro, nada é gravado. "
        "Obrigatório na exportação completa. Padrão: SENAMATCH_ID_CATALOGO.",
    )
    p.add_argument(
        "--manifesto-publico",
        type=Path,
        default=mf.MANIFESTO_PUBLICO,
        help="Onde gravar o manifesto público versionável, só em exportação completa (padrão: catalogo_manifesto.json na raiz).",
    )
    p.add_argument(
        "--sobrescrever",
        action="store_true",
        help="Remove a saída anterior (SQL e manifesto) antes de gravar; sem isso, a existência de saída anterior é um erro.",
    )
    args = p.parse_args(argv)
    args.codigo = args.codigo.strip()
    if not args.codigo:
        p.error("--codigo não pode ser vazio.")
    if args.semente is None and not os.environ.get("SENAMATCH_SECRET"):
        p.error("informe --semente ou configure SENAMATCH_SECRET.")
    if args.quantidade < 0:
        p.error("--quantidade deve ser 0 (todos) ou positivo.")
    if args.lotes_por_arquivo <= 0:
        p.error("--lotes-por-arquivo deve ser positivo.")
    return args


def caminhos_de_saida(saida: Path, quantidade: int, lotes_por_arquivo: int) -> list[Path]:
    total = ceil(quantidade / lotes_por_arquivo)
    if total <= 1:
        return [saida]
    return [saida.with_name(f"{saida.stem}_{k:03d}{saida.suffix}") for k in range(1, total + 1)]


def caminho_do_manifesto(saida: Path) -> Path:
    return saida.with_name(f"{saida.stem}_manifesto.json")


def saidas_anteriores(saida: Path) -> list[Path]:
    """Arquivos de uma execução anterior: `<saida>.sql`, `<saida>_NNN.sql` e o manifesto."""
    padrao = re.compile(rf"{re.escape(saida.stem)}(_\d{{3}})?{re.escape(saida.suffix)}")
    pasta = saida.parent
    sql = [c for c in pasta.iterdir() if c.is_file() and padrao.fullmatch(c.name)] if pasta.is_dir() else []
    manifesto = caminho_do_manifesto(saida)
    return sorted(sql + ([manifesto] if manifesto.is_file() else []))


def preparar_saida(saida: Path, sobrescrever: bool) -> None:
    antigos = saidas_anteriores(saida)
    if not antigos:
        return
    if not sobrescrever:
        nomes = ", ".join(c.name for c in antigos[:5]) + (", ..." if len(antigos) > 5 else "")
        raise FileExistsError(
            f"Já existem {len(antigos)} arquivo(s) de uma exportação anterior ({nomes}). "
            "Apague-os ou use --sobrescrever, para não importar no D1 um SQL antigo."
        )
    for caminho in antigos:
        caminho.unlink()


def descarregar(arq, pendentes: list[str]) -> int:
    if not pendentes:
        return 0
    arq.write(CABECALHO_INSERT + ",\n".join(pendentes) + ";\n")
    pendentes.clear()
    return 1


def exportar(catalogo: n.Catalogo, quantidade: int, saida: Path, lotes_por_arquivo: int = 250_000) -> tuple[list[Path], int]:
    """Grava o SQL em streaming (quantidade 0 = todos); retorna os arquivos e o número de comandos INSERT."""
    if quantidade == 0:
        quantidade = catalogo.total_lotes
    if quantidade > catalogo.total_lotes:
        raise ValueError(f"O catálogo v5 tem só {catalogo.total_lotes:,} lotes; pedidos: {quantidade:,}.")
    caminhos = caminhos_de_saida(saida, quantidade, lotes_por_arquivo)
    comandos = 0
    for k, caminho in enumerate(caminhos):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        primeiro = k * lotes_por_arquivo
        ultimo = min(primeiro + lotes_por_arquivo, quantidade)
        pendentes: list[str] = []
        with caminho.open("w", encoding="utf-8", newline="\n") as arq:
            for inicio in range(primeiro, ultimo, LOTES_POR_FAIXA):
                fim = min(inicio + LOTES_POR_FAIXA, ultimo)
                _, jogos = catalogo.gerar_lotes(np.arange(inicio, fim))
                for indice, lote in zip(range(inicio, fim), jogos, strict=True):
                    numero = indice + 1
                    lote = lote.tolist()
                    validar_lote(numero, lote)
                    pendentes.append(linha_sql(numero, lote))
                    if len(pendentes) == LINHAS_POR_INSERT:
                        comandos += descarregar(arq, pendentes)
            comandos += descarregar(arq, pendentes)
        print(f"{caminho} ({ultimo:,}/{quantidade:,} lotes)", file=sys.stderr)
    return caminhos, comandos


def sql_meta(id_catalogo: str, quantidade: int, completa: bool, amostra_hash: str) -> str:
    """Cria (se preciso) e preenche `catalogo_meta`: o D1 passa a dizer qual catálogo guarda (lido por /api/catalogo)."""
    agora = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        CRIAR_META
        + "INSERT OR REPLACE INTO catalogo_meta (id, id_catalogo, regras_versao, total_lotes, total_jogos, completa, "
        f"amostra_sha256, carregado_em) VALUES (1,{aspas_sql(id_catalogo)},{aspas_sql(n.REGRAS_VERSAO)},{quantidade},"
        f"{quantidade * n.JOGOS_POR_LOTE},{int(completa)},{aspas_sql(amostra_hash)},{aspas_sql(agora)});\n"
    )


def anexar_meta(caminho: Path, sql: str) -> None:
    with caminho.open("a", encoding="utf-8", newline="\n") as arq:
        arq.write(sql)


def sha256_do_arquivo(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as arq:
        for bloco in iter(lambda: arq.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def montar_manifesto(catalogo, semente: int, codigo: str | None, caminhos: list[Path], quantidade: int, lotes_por_arquivo: int, comandos: int) -> dict:
    """Resumo da exportação, sem jogos, segredo nem semente: serve para conferir o D1 e os pacotes depois."""
    if quantidade == 0:
        quantidade = catalogo.total_lotes
    arquivos = []
    for k, caminho in enumerate(caminhos):
        primeiro = k * lotes_por_arquivo + 1
        ultimo = min((k + 1) * lotes_por_arquivo, quantidade)
        arquivos.append(
            {
                "arquivo": caminho.name,
                "primeiro_lote": primeiro,
                "ultimo_lote": ultimo,
                "lotes": ultimo - primeiro + 1,
                "bytes": caminho.stat().st_size,
                "sha256": sha256_do_arquivo(caminho),
            }
        )
    return {
        "regras_versao": n.REGRAS_VERSAO,
        "codigo": codigo,
        "id_catalogo": n.criar_id_lote(semente),
        "semente_informada_manualmente": codigo is None,
        "jogos_por_lote": n.JOGOS_POR_LOTE,
        "catalogo": {
            "total_lotes": catalogo.total_lotes,
            "total_jogos": catalogo.total_jogos,
            "jogos_aprovados": catalogo.total_aprovados,
            "jogos_descartados": catalogo.jogos_descartados,
        },
        "exportacao": {
            "completa": quantidade == catalogo.total_lotes,
            "lotes": quantidade,
            "jogos": quantidade * n.JOGOS_POR_LOTE,
            "comandos_insert": comandos,
            "arquivos": arquivos,
        },
    }


def main(argv: list[str] | None = None) -> None:
    args = ler_argumentos(argv)
    ancoras = n.carregar_ancoras_padrao(args.ancoras)
    semente = args.semente
    if semente is None:
        semente = n.criar_semente(os.environ["SENAMATCH_SECRET"], args.codigo, ancoras)
    id_catalogo = n.criar_id_lote(semente)
    esperado = (args.id_esperado or "").strip().upper()
    if args.quantidade == 0 and not esperado:
        sys.exit("erro: informe --id-esperado (ou SENAMATCH_ID_CATALOGO) com o ID que o app mostra, ex.: F00C-3C48.")
    if esperado and esperado != id_catalogo:
        dicas = [] if args.semente is not None else mf.dicas_de_divergencia(
            os.environ["SENAMATCH_SECRET"], args.codigo, ancoras, esperado, args.ancoras
        )
        sys.exit(
            f"erro: o ID gerado ({id_catalogo}) difere do esperado ({esperado}). Confira SENAMATCH_SECRET, "
            "--codigo e as âncoras (ancoras_padrao.json). Nada foi gravado.\n- " + "\n- ".join(dicas)
        )
    try:
        preparar_saida(args.saida, args.sobrescrever)
    except FileExistsError as erro:
        sys.exit(f"erro: {erro}")
    print("Aplicando as regras v5 ao catálogo inteiro (pode levar alguns minutos)...", file=sys.stderr)
    catalogo = n.criar_catalogo(ancoras, semente)
    caminhos, comandos = exportar(catalogo, args.quantidade, args.saida, args.lotes_por_arquivo)
    codigo = None if args.semente is not None else args.codigo
    quantidade = args.quantidade or catalogo.total_lotes
    completa = quantidade == catalogo.total_lotes
    amostra_hash = mf.amostra_sha256(mf.amostra_do_catalogo(catalogo, quantidade))
    # Último arquivo: a identificação do catálogo só chega ao D1 depois de todos os lotes terem sido importados
    anexar_meta(caminhos[-1], sql_meta(id_catalogo, quantidade, completa, amostra_hash))
    manifesto = montar_manifesto(catalogo, semente, codigo, caminhos, args.quantidade, args.lotes_por_arquivo, comandos)
    manifesto["ancoras_sha256"] = mf.ancoras_sha256(ancoras)
    manifesto["amostra_sha256"] = amostra_hash
    destino = caminho_do_manifesto(args.saida)
    destino.write_text(json.dumps(manifesto, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    exportacao = manifesto["exportacao"]
    print(f"{comandos:,} comandos INSERT gravados em {len(caminhos)} arquivo(s); manifesto em {destino}.", file=sys.stderr)
    if completa:
        publico = mf.montar_manifesto_publico(catalogo, semente, codigo, ancoras)
        args.manifesto_publico.parent.mkdir(parents=True, exist_ok=True)
        args.manifesto_publico.write_text(json.dumps(publico, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Manifesto público (sem segredo nem jogos) em {args.manifesto_publico}: versione-o no Git.", file=sys.stderr)
    else:
        print("Carga parcial: o manifesto público não foi gravado.", file=sys.stderr)
    print(
        f"Catálogo {manifesto['id_catalogo']} ({n.REGRAS_VERSAO}): {exportacao['lotes']:,} de "
        f"{catalogo.total_lotes:,} lotes, {exportacao['jogos']:,} jogos, {catalogo.jogos_descartados} descartados.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
