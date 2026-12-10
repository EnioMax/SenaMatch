"""Gera os pacotes ZIP do catálogo v5 (CSV Lote;Jogo;D1..D6) para o bucket privado `senamatch-pacotes` do R2.

Os pacotes contêm TODOS os jogos do produto: não os versione nem os torne públicos. O nome do arquivo leva o código e o ID
do catálogo (`senamatch_<codigo>_<ID>_pacoteNNdeM.zip`), então pacotes de catálogos diferentes nunca se confundem.

Trava de consistência: --id-esperado (ou SENAMATCH_ID_CATALOGO) é obrigatório; se o ID gerado for outro, nada é gravado.
Ao final imprime a tabela de SHA-256 (para docs/PACOTES_R2.md) e os comandos de envio e de conferência por download.

Uso (a partir da raiz do repositório; informe o segredo sem deixá-lo no histórico do shell):
    read -rs SENAMATCH_SECRET && export SENAMATCH_SECRET
    streamlit/.venv/bin/python tools/gerar_pacotes_r2.py --codigo 593775 --id-esperado ID_DO_APP --saida pacotes
"""

import argparse
import hashlib
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "streamlit"))

import manifesto as mf
import nucleo as n

BUCKET = "senamatch-pacotes"


def nome_do_pacote(codigo: str, id_catalogo: str, numero: int, total: int) -> str:
    return f"senamatch_{codigo}_{id_catalogo}_pacote{numero:02d}de{total}.zip"


def sha256_dos_bytes(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def ler_argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--codigo", default="593775", help="Código global do catálogo (padrão: 593775).")
    p.add_argument("--id-esperado", default=os.environ.get("SENAMATCH_ID_CATALOGO"), help="ID oficial do catálogo (padrão: SENAMATCH_ID_CATALOGO).")
    p.add_argument("--ancoras", type=Path, default=n.ARQUIVO_ANCORAS_PADRAO, help="JSON com as 30 âncoras (padrão: ancoras_padrao.json).")
    p.add_argument("--saida", type=Path, default=Path("pacotes"), help="Pasta de saída (padrão: pacotes/).")
    p.add_argument("--manifesto", type=Path, default=mf.MANIFESTO_PUBLICO, help="Manifesto público para conferir o catálogo gerado.")
    args = p.parse_args(argv)
    args.codigo = args.codigo.strip()
    if not args.codigo:
        p.error("--codigo não pode ser vazio.")
    if not os.environ.get("SENAMATCH_SECRET"):
        p.error("configure SENAMATCH_SECRET.")
    if not (args.id_esperado or "").strip():
        p.error("informe --id-esperado (ou SENAMATCH_ID_CATALOGO) com o ID que o app mostra.")
    args.id_esperado = args.id_esperado.strip().upper()
    return args


def main(argv: list[str] | None = None) -> None:
    args = ler_argumentos(argv)
    ancoras = n.carregar_ancoras_padrao(args.ancoras)
    semente = n.criar_semente(os.environ["SENAMATCH_SECRET"], args.codigo, ancoras)
    id_catalogo = n.criar_id_lote(semente)
    if id_catalogo != args.id_esperado:
        dicas = mf.dicas_de_divergencia(os.environ["SENAMATCH_SECRET"], args.codigo, ancoras, args.id_esperado, args.ancoras)
        sys.exit(
            f"erro: o ID gerado ({id_catalogo}) difere do esperado ({args.id_esperado}). "
            "Confira SENAMATCH_SECRET, --codigo e as âncoras. Nada foi gravado.\n- " + "\n- ".join(dicas)
        )
    print("Aplicando as regras v5 ao catálogo inteiro (pode levar alguns minutos)...", file=sys.stderr)
    catalogo = n.criar_catalogo(ancoras, semente)
    manifesto = mf.carregar_manifesto(args.manifesto)
    if manifesto is not None:
        problemas = mf.verificar_catalogo(manifesto, catalogo, semente, ancoras)
        if problemas:
            sys.exit("erro: o catálogo gerado não bate com o manifesto público:\n- " + "\n- ".join(problemas))
        print("Catálogo conferido com o manifesto público.", file=sys.stderr)
    else:
        print(f"Aviso: {args.manifesto} não existe; o catálogo não foi conferido com um manifesto.", file=sys.stderr)

    args.saida.mkdir(parents=True, exist_ok=True)
    prefixo = f"senamatch_{args.codigo}_{id_catalogo}"
    linhas = []
    for numero in range(1, catalogo.total_zips + 1):
        dados = catalogo.gerar_zip(numero, prefixo)
        destino = args.saida / nome_do_pacote(args.codigo, id_catalogo, numero, catalogo.total_zips)
        destino.write_bytes(dados)
        linhas.append((destino, len(dados), sha256_dos_bytes(dados)))
        print(f"{destino} ({len(dados):,} bytes)", file=sys.stderr)

    print(f"\nCatálogo {id_catalogo} ({n.REGRAS_VERSAO}): {catalogo.total_lotes:,} lotes, {catalogo.total_jogos:,} jogos.\n")
    print("| Arquivo | Bytes | SHA-256 |\n|---|---|---|")
    for destino, tamanho, sha in linhas:
        print(f"| `{destino.name}` | {tamanho:,} | `{sha}` |".replace(",", "."))
    print("\nEnvio ao R2 (bucket privado) e conferência por download:")
    for destino, _, _ in linhas:
        print(f"npx wrangler r2 object put {BUCKET}/{destino.name} --file {destino} --remote")
    for destino, _, _ in linhas:
        print(f"npx wrangler r2 object get {BUCKET}/{destino.name} --file /tmp/conferencia.zip --remote && sha256sum /tmp/conferencia.zip")


if __name__ == "__main__":
    main()
