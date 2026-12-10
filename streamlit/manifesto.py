"""Manifesto público do catálogo de venda: amarra o app, a carga do D1, o site e os pacotes do R2.

O manifesto (`catalogo_manifesto.json`, versionado no Git) não tem segredo, semente nem jogos. Guarda o ID do catálogo,
a versão das regras, os totais, o hash das âncoras e uma amostra fixa de lotes (número, dezenas únicas e SHA-256).
Quem gera ou publica o catálogo compara o seu resultado com essa amostra: qualquer diferença de segredo, código,
âncoras ou regras aparece na hora, em vez de os lotes divergirem sem aviso.
"""

import hashlib
import json
import random
from pathlib import Path

import numpy as np

import nucleo as n

MANIFESTO_VERSAO = 1
MANIFESTO_PUBLICO = Path(__file__).resolve().parent.parent / "catalogo_manifesto.json"
LOTES_FIXOS = (1, 2, 647, 500_300)  # casos acompanhados pelo cliente; o último lote entra sempre
TAMANHO_AMOSTRA = 200
SEMENTE_AMOSTRA = 20261210  # só escolhe quais lotes entram na amostra; não tem relação com a semente do catálogo


def ancoras_sha256(ancoras: list[list[int]]) -> str:
    """Hash das âncoras na ordem das colunas (a ordem muda o catálogo)."""
    return hashlib.sha256(json.dumps([[int(d) for d in col] for col in ancoras], separators=(",", ":")).encode()).hexdigest()


def numeros_da_amostra(total_lotes: int) -> list[int]:
    """Números de lote da amostra (1-based, ordenados): os fixos, o último e sorteados com semente fixa."""
    fixos = {x for x in (*LOTES_FIXOS, total_lotes) if 1 <= x <= total_lotes}
    restantes = max(min(TAMANHO_AMOSTRA, total_lotes) - len(fixos), 0)
    sorteio = random.Random(SEMENTE_AMOSTRA).sample(range(1, total_lotes + 1), min(restantes, total_lotes))
    return sorted(fixos | set(sorteio))


def itens_do_catalogo(catalogo, numeros: list[int]) -> list[dict]:
    """Dezenas únicas e SHA-256 dos lotes (1-based) pedidos, como o D1 e /api/lotes os guardam."""
    _, jogos = catalogo.gerar_lotes(np.array(numeros) - 1)
    return [
        {"numero": numero, "dezenas_unicas": n.dezenas_unicas_do_lote(lote), "hash_sha256": n.hash_do_lote(lote)}
        for numero, lote in zip(numeros, jogos, strict=True)
    ]


def amostra_do_catalogo(catalogo, total_lotes: int | None = None) -> list[dict]:
    """Amostra do catálogo (`total_lotes` menor que o do catálogo serve às cargas parciais)."""
    return itens_do_catalogo(catalogo, numeros_da_amostra(total_lotes or catalogo.total_lotes))


def amostra_sha256(amostra: list[dict]) -> str:
    return hashlib.sha256(json.dumps(amostra, separators=(",", ":")).encode()).hexdigest()


def montar_manifesto_publico(catalogo, semente: int, codigo: str | None, ancoras: list[list[int]]) -> dict:
    amostra = amostra_do_catalogo(catalogo)
    return {
        "manifesto_versao": MANIFESTO_VERSAO,
        "id_catalogo": n.criar_id_lote(semente),
        "regras_versao": n.REGRAS_VERSAO,
        "codigo": codigo,
        "ancoras_sha256": ancoras_sha256(ancoras),
        "catalogo": {
            "total_lotes": catalogo.total_lotes,
            "total_jogos": catalogo.total_jogos,
            "jogos_aprovados": catalogo.total_aprovados,
            "jogos_descartados": catalogo.jogos_descartados,
        },
        "amostra_sha256": amostra_sha256(amostra),
        "amostra": amostra,
    }


def carregar_manifesto(caminho: Path = MANIFESTO_PUBLICO) -> dict | None:
    """O manifesto válido, ou None se não existir ou estiver ilegível (a checagem fica desligada, não o app)."""
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    chaves = ("id_catalogo", "regras_versao", "ancoras_sha256", "catalogo", "amostra", "amostra_sha256")
    if not isinstance(dados, dict) or any(chave not in dados for chave in chaves):
        return None
    return dados


def verificar_catalogo(manifesto: dict, catalogo, semente: int, ancoras: list[list[int]]) -> list[str]:
    """Problemas entre o catálogo gerado agora e o manifesto (lista vazia = idêntico)."""
    problemas = []
    id_gerado = n.criar_id_lote(semente)
    if id_gerado != manifesto["id_catalogo"]:
        problemas.append(f"ID {id_gerado} difere do manifesto ({manifesto['id_catalogo']}).")
    if n.REGRAS_VERSAO != manifesto["regras_versao"]:
        problemas.append(f"Regras {n.REGRAS_VERSAO} diferem do manifesto ({manifesto['regras_versao']}).")
    if ancoras_sha256(ancoras) != manifesto["ancoras_sha256"]:
        problemas.append("As âncoras (ou a ordem das colunas) diferem das do manifesto.")
    if catalogo.total_lotes != manifesto["catalogo"]["total_lotes"]:
        problemas.append(f"Total de lotes {catalogo.total_lotes} difere do manifesto ({manifesto['catalogo']['total_lotes']}).")
    esperada = {item["numero"]: item for item in manifesto["amostra"]}
    if amostra_sha256(manifesto["amostra"]) != manifesto["amostra_sha256"]:
        problemas.append("A amostra do manifesto foi alterada (hash da amostra não confere).")
    if esperada and 1 <= min(esperada) and max(esperada) <= catalogo.total_lotes:
        calculada = {item["numero"]: item for item in itens_do_catalogo(catalogo, sorted(esperada))}
        erradas = [num for num, item in esperada.items() if calculada[num] != item]
        if erradas:
            problemas.append(f"{len(erradas)} lote(s) da amostra não batem com o manifesto (ex.: {erradas[:5]}).")
    return problemas
