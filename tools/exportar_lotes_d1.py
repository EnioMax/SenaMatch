"""Exporta lotes reais (catálogo filtrado) como SQL para importar na tabela `lotes` do Cloudflare D1.

Cada lote tem 5 jogos aprovados por `catalogo_filtrado.jogos_aprovados`. A numeração começa em 1
e segue a ordem do catálogo filtrado. O SQL usa INSERT OR REPLACE multi-linha (250 linhas por
comando), então pode ser reexecutado sem duplicar lotes.

A semente é secreta em produção: passe-a por --semente ou pela variável SENAMATCH_SEMENTE
(inteiro decimal ou hexadecimal com prefixo 0x) e nunca a versione. O arquivo gerado
(`lotes_carga*.sql`) contém os jogos e também não deve ser versionado.

Uso (a partir da raiz do repositório):
    SENAMATCH_SEMENTE=... streamlit/.venv/bin/python tools/exportar_lotes_d1.py --quantidade 50000
    npx wrangler d1 execute senamatch-db --remote --file lotes_carga.sql
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "streamlit"))

import catalogo_filtrado as cf
import nucleo as n

LINHAS_POR_INSERT = 250
LOTES_POR_FAIXA = 5_000
STATUS_INICIAL = "disponivel"
CABECALHO_INSERT = "INSERT OR REPLACE INTO lotes (numero, dezenas_unicas, mascara_bits, hash_sha256, jogos, status) VALUES\n"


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
    if not cf.jogos_aprovados(np.array(jogos)).all():
        raise ValueError(f"Lote {numero}: contém jogo reprovado pelo filtro.")


def inteiro(texto: str) -> int:
    return int(texto, 0)


def ler_argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--quantidade", type=int, default=50_000, help="Quantidade de lotes a exportar (padrão: 50000).")
    p.add_argument(
        "--semente",
        type=inteiro,
        default=None,
        help="Semente inteira (decimal ou 0x...). Padrão: variável SENAMATCH_SEMENTE.",
    )
    p.add_argument("--saida", type=Path, default=Path("lotes_carga.sql"), help="Arquivo SQL de saída (padrão: lotes_carga.sql).")
    p.add_argument("--ancoras", type=Path, default=n.ARQUIVO_ANCORAS_PADRAO, help="JSON com as 30 âncoras (padrão: ancoras_padrao.json).")
    args = p.parse_args(argv)
    if args.semente is None:
        valor = os.environ.get("SENAMATCH_SEMENTE")
        if not valor:
            p.error("informe --semente ou a variável de ambiente SENAMATCH_SEMENTE.")
        try:
            args.semente = inteiro(valor)
        except ValueError:
            p.error("SENAMATCH_SEMENTE deve ser um inteiro (decimal ou 0x...).")
    if args.quantidade <= 0:
        p.error("--quantidade deve ser positivo.")
    return args


def exportar(catalogo: cf.CatalogoExperimental, quantidade: int, saida: Path) -> int:
    """Grava o SQL em streaming; retorna o número de comandos INSERT."""
    if quantidade > catalogo.total_lotes:
        raise ValueError(f"O catálogo filtrado tem só {catalogo.total_lotes:,} lotes; pedidos: {quantidade:,}.")
    pendentes: list[str] = []
    comandos = 0
    with saida.open("w", encoding="utf-8", newline="\n") as arq:

        def descarregar() -> None:
            nonlocal comandos
            if pendentes:
                arq.write(CABECALHO_INSERT + ",\n".join(pendentes) + ";\n")
                comandos += 1
                pendentes.clear()

        for inicio in range(0, quantidade, LOTES_POR_FAIXA):
            fim = min(inicio + LOTES_POR_FAIXA, quantidade)
            jogos = catalogo.gerar_lotes(np.arange(inicio, fim)).tolist()
            for indice, lote in zip(range(inicio, fim), jogos, strict=True):
                numero = indice + 1
                validar_lote(numero, lote)
                pendentes.append(linha_sql(numero, lote))
                if len(pendentes) == LINHAS_POR_INSERT:
                    descarregar()
            print(f"{fim:,}/{quantidade:,} lotes", file=sys.stderr)
        descarregar()
    return comandos


def main(argv: list[str] | None = None) -> None:
    args = ler_argumentos(argv)
    ancoras = n.carregar_ancoras_padrao(args.ancoras)
    print("Filtrando o catálogo inteiro (pode levar alguns minutos)...", file=sys.stderr)
    catalogo = cf.criar_catalogo(ancoras, args.semente)
    comandos = exportar(catalogo, args.quantidade, args.saida)
    print(f"{args.quantidade:,} lotes em {comandos:,} comandos INSERT gravados em {args.saida}", file=sys.stderr)


if __name__ == "__main__":
    main()
