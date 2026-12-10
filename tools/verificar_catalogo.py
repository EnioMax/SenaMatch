"""Verifica se o site (D1) serve o mesmo catálogo do manifesto público `catalogo_manifesto.json`.

Só leitura. Usa as rotas públicas do site, o mesmo caminho que o navegador percorre:
  1. GET /api/catalogo       -> ID, regras, totais e hash da amostra gravados no D1 (carga completa);
  2. GET /api/lotes?numero=N -> dezenas únicas e SHA-256 de cada lote da amostra do manifesto (inclui o lote 647);
  3. GET /api/lotes?dezenas= -> busca por 6 dezenas: o lote da amostra aparece, e cada lote apontado, quando
                                inspecionado em seguida, contém mesmo as dezenas pedidas.
Com --sql-dir confere também os arquivos .sql gerados (SHA-256 e ID) contra o manifesto da carga, antes de importar.
Com --hash-esperado NUMERO=SHA256 (repetível) confere ainda o hash de lotes de referência, por exemplo os que o app mostra.

Uso (a partir da raiz do repositório):
    python3 tools/verificar_catalogo.py                        # site oficial
    python3 tools/verificar_catalogo.py --url http://localhost:8788
    python3 tools/verificar_catalogo.py --sql-dir .            # confere os .sql antes de importar
    python3 tools/verificar_catalogo.py --sql-dir carga_nova --manifesto carga_nova/catalogo_manifesto.json --hash-esperado 647=<hash do app>
Sai com código 1 se algo divergir.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

RAIZ = Path(__file__).resolve().parent.parent
MANIFESTO_PUBLICO = RAIZ / "catalogo_manifesto.json"
URL_PADRAO = "https://senamatch.com.br"
BUSCAS_DE_CONSISTENCIA = 3
LOTES_INSPECIONADOS_POR_BUSCA = 5
LINHA_LOTE = re.compile(r"\((?P<numero>\d+),'[\d,]+',\d+,'(?P<hash>[0-9a-f]{64})'")


def buscar_http(base: str):
    """Devolve `buscar(caminho) -> (status, json | None)` para o site em `base`."""

    def buscar(caminho: str):
        pedido = Request(base.rstrip("/") + caminho, headers={"User-Agent": "Mozilla/5.0 SenaMatch-verificador", "Accept": "application/json"})
        for tentativa in range(3):
            try:
                with urlopen(pedido, timeout=30) as resposta:
                    corpo = resposta.read()
                    status = resposta.status
            except HTTPError as erro:
                status, corpo = erro.code, erro.read()
            except OSError:
                time.sleep(1 + tentativa)
                continue
            try:
                return status, json.loads(corpo)
            except ValueError:
                return status, None  # página HTML (rota inexistente) ou resposta quebrada: não adianta repetir
        return 0, None

    return buscar


def verificar_identificacao(manifesto: dict, buscar) -> list[str]:
    status, corpo = buscar("/api/catalogo")
    if status != 200 or not isinstance(corpo, dict) or not corpo.get("ok"):
        sem_json = "" if corpo else " (sem JSON)"
        return [
            f"/api/catalogo respondeu {status or 'sem resposta'}{sem_json}: o D1 não está identificado "
            "(função não publicada, carga incompleta, sem catalogo_meta ou sem binding DB)."
        ]
    problemas = []
    esperado = {
        "id_catalogo": manifesto["id_catalogo"],
        "regras_versao": manifesto["regras_versao"],
        "total_lotes": manifesto["catalogo"]["total_lotes"],
        "total_jogos": manifesto["catalogo"]["total_jogos"],
        "amostra_sha256": manifesto["amostra_sha256"],
        "completa": True,
    }
    for campo, valor in esperado.items():
        if corpo.get(campo) != valor:
            problemas.append(f"/api/catalogo: {campo} = {corpo.get(campo)!r}, esperado {valor!r}.")
    return problemas


def verificar_amostra(manifesto: dict, buscar, trabalhadores: int = 8) -> list[str]:
    def conferir(item):
        status, corpo = buscar(f"/api/lotes?numero={item['numero']}")
        if status != 200 or not corpo or not corpo.get("ok"):
            return f"Lote {item['numero']}: a API respondeu {status}."
        lote = corpo["lote"]
        if lote.get("dezenas_unicas") != item["dezenas_unicas"]:
            return f"Lote {item['numero']}: dezenas do site {lote.get('dezenas_unicas')} != manifesto {item['dezenas_unicas']}."
        if lote.get("hash_sha256") != item["hash_sha256"]:
            return f"Lote {item['numero']}: hash do site {str(lote.get('hash_sha256'))[:12]}… != manifesto {item['hash_sha256'][:12]}…."
        return None

    with ThreadPoolExecutor(max_workers=trabalhadores) as pool:
        return [p for p in pool.map(conferir, manifesto["amostra"]) if p]


def verificar_busca_e_inspecao(manifesto: dict, buscar) -> list[str]:
    """A busca por 6 dezenas e a inspeção do lote apontado têm de concordar entre si e com o manifesto."""
    problemas = []
    amostra = sorted(manifesto["amostra"], key=lambda i: (i["numero"] != 647, i["numero"]))
    for item in [i for i in amostra if len(i["dezenas_unicas"]) >= 6][:BUSCAS_DE_CONSISTENCIA]:
        pedidas = item["dezenas_unicas"][:6]
        status, corpo = buscar("/api/lotes?dezenas=" + quote(",".join(f"{d:02d}" for d in pedidas)))
        if status != 200 or not corpo or not corpo.get("ok") or not corpo.get("match_exato"):
            problemas.append(f"Busca {pedidas}: sem match exato (HTTP {status}), mas o lote {item['numero']} as contém.")
            continue
        numeros = [l["numero"] for l in corpo["lotes"]]
        # A busca devolve no máximo 1000 lotes, em ordem crescente: só dá para exigir o lote se a lista não foi cortada
        if len(numeros) < 1000 and item["numero"] not in numeros:
            problemas.append(f"Busca {pedidas}: o lote {item['numero']} não foi apontado.")
        for numero in numeros[:LOTES_INSPECIONADOS_POR_BUSCA]:
            st, lote = buscar(f"/api/lotes?numero={numero}")
            if st != 200 or not lote or not set(pedidas) <= set(lote["lote"]["dezenas_unicas"]):
                problemas.append(f"Busca {pedidas} apontou o lote {numero}, que ao ser inspecionado não contém todas as dezenas.")
    return problemas


def sha256_do_arquivo(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as arq:
        for bloco in iter(lambda: arq.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def verificar_arquivos_sql(manifesto: dict, pasta: Path) -> list[str]:
    """Os .sql da pasta são os do manifesto da carga (SHA-256) e do catálogo oficial (ID, amostra)?"""
    caminho = pasta / "lotes_carga_manifesto.json"
    if not caminho.is_file():
        return [f"{caminho} não existe: rode o exportador antes."]
    carga = json.loads(caminho.read_text(encoding="utf-8"))
    problemas = []
    if carga.get("id_catalogo") != manifesto["id_catalogo"]:
        problemas.append(f"A carga é do catálogo {carga.get('id_catalogo')}, não {manifesto['id_catalogo']}.")
    if carga.get("amostra_sha256") != manifesto["amostra_sha256"]:
        problemas.append("O hash da amostra da carga difere do manifesto público.")
    if not carga.get("exportacao", {}).get("completa"):
        problemas.append("A carga é parcial: não serve para a venda.")
    for item in carga.get("exportacao", {}).get("arquivos", []):
        arquivo = pasta / item["arquivo"]
        if not arquivo.is_file():
            problemas.append(f"{item['arquivo']} não existe.")
        elif sha256_do_arquivo(arquivo) != item["sha256"]:
            problemas.append(f"{item['arquivo']} foi alterado depois da exportação (SHA-256 difere).")
    return problemas


def hashes_do_sql(pasta: Path, numeros: set[int]) -> dict[int, str]:
    """SHA-256 dos lotes pedidos, lidos das linhas `(numero,'dezenas',mascara,'hash',...` dos .sql da pasta."""
    achados: dict[int, str] = {}
    for arquivo in sorted(pasta.glob("lotes_carga_*.sql")) or [pasta / "lotes_carga.sql"]:
        if not arquivo.is_file() or len(achados) == len(numeros):
            continue
        with arquivo.open(encoding="utf-8") as arq:
            for linha in arq:
                achado = LINHA_LOTE.match(linha)
                if achado and int(achado["numero"]) in numeros:
                    achados[int(achado["numero"])] = achado["hash"]
                    if len(achados) == len(numeros):
                        break
    return achados


def verificar_hashes_esperados(esperados: dict[int, str], obter) -> list[str]:
    """`obter(numeros) -> {numero: hash}` (SQL ou site). Compara com os hashes de referência (ex.: os vistos no app)."""
    achados = obter(set(esperados))
    problemas = []
    for numero, esperado in sorted(esperados.items()):
        if numero not in achados:
            problemas.append(f"Lote {numero}: não encontrado na fonte verificada.")
        elif achados[numero] != esperado:
            problemas.append(f"Lote {numero}: hash {achados[numero][:12]}… difere do de referência {esperado[:12]}….")
    return problemas


def ler_hash_esperado(texto: str) -> tuple[int, str]:
    numero, _, hash_sha256 = texto.partition("=")
    if not numero.isdigit() or not re.fullmatch(r"[0-9a-f]{64}", hash_sha256.lower()):
        raise argparse.ArgumentTypeError("use NUMERO=SHA256 (64 hexadecimais), ex.: 647=487b0cf0...")
    return int(numero), hash_sha256.lower()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--url", default=URL_PADRAO, help=f"Endereço do site (padrão: {URL_PADRAO}).")
    p.add_argument("--manifesto", type=Path, default=MANIFESTO_PUBLICO, help="Manifesto público (padrão: catalogo_manifesto.json).")
    p.add_argument("--sql-dir", type=Path, default=None, help="Pasta dos lotes_carga_*.sql: confere os arquivos, sem consultar o site.")
    p.add_argument(
        "--hash-esperado",
        type=ler_hash_esperado,
        action="append",
        default=[],
        metavar="NUMERO=SHA256",
        help="Hash de referência de um lote (ex.: o que o app mostra); repita para vários. Vale para os .sql (--sql-dir) ou para o site.",
    )
    args = p.parse_args(argv)
    esperados = dict(args.hash_esperado)
    try:
        manifesto = json.loads(args.manifesto.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifesto = None
    if manifesto is None:
        if args.sql_dir is None or not esperados:
            print(f"erro: não consegui ler o manifesto {args.manifesto}. Gere-o com tools/exportar_lotes_d1.py.", file=sys.stderr)
            return 2
        # Carga parcial (ex.: Gate 1) não grava manifesto público: confere só os hashes de referência
        print("Sem manifesto: conferindo apenas os hashes de referência nos .sql.")
        problemas = verificar_hashes_esperados(esperados, lambda nums: hashes_do_sql(args.sql_dir, nums))
        print(("OK    " if not problemas else "FALHOU") + "  Lotes de referência nos .sql")
        for problema in problemas:
            print(f"        - {problema}")
        return 1 if problemas else 0

    if args.sql_dir is not None:
        etapas = [("Arquivos SQL", lambda: verificar_arquivos_sql(manifesto, args.sql_dir))]
        if esperados:
            etapas.append(("Lotes de referência nos .sql", lambda: verificar_hashes_esperados(esperados, lambda nums: hashes_do_sql(args.sql_dir, nums))))
    else:
        buscar = buscar_http(args.url)

        def hashes_do_site(numeros):
            respostas = {num: buscar(f"/api/lotes?numero={num}") for num in numeros}
            return {num: c["lote"]["hash_sha256"] for num, (st, c) in respostas.items() if st == 200 and c and c.get("ok")}

        etapas = [
            ("Identificação do catálogo no D1", lambda: verificar_identificacao(manifesto, buscar)),
            (f"Amostra de {len(manifesto['amostra'])} lotes (dezenas e hash)", lambda: verificar_amostra(manifesto, buscar)),
            ("Busca por 6 dezenas x inspeção do lote", lambda: verificar_busca_e_inspecao(manifesto, buscar)),
        ]
        if esperados:
            etapas.append(("Lotes de referência no site", lambda: verificar_hashes_esperados(esperados, hashes_do_site)))
    print(f"Catálogo esperado: {manifesto['id_catalogo']} ({manifesto['regras_versao']})")
    falhou = False
    for nome, etapa in etapas:
        problemas = etapa()
        print(("OK    " if not problemas else "FALHOU") + f"  {nome}")
        for problema in problemas[:10]:
            print(f"        - {problema}")
        if len(problemas) > 10:
            print(f"        ... e mais {len(problemas) - 10}.")
        falhou = falhou or bool(problemas)
    return 1 if falhou else 0


if __name__ == "__main__":
    sys.exit(main())
