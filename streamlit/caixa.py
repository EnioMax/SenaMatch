"""Consulta somente leitura dos resultados da Mega-Sena na API pública da Caixa (sem Streamlit)."""

import json
import math
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://servicebus2.caixa.gov.br/portaldeloterias/api/megasena"
# A Caixa pode recusar servidores fora do Brasil (como o Streamlit Cloud): o endpoint do site, que roda na
# Cloudflare, serve de alternativa. SENAMATCH_SORTEIOS_URL troca o endereço (precisa ser https).
SORTEIOS_SITE = "https://senamatch.com.br/api/sorteios"
TIMEOUT = 10
MAX_BYTES = 1_000_000
MAX_CONCURSOS = 50
FAIXA_PARA_ACERTOS = {1: 6, 2: 5, 3: 4}


def normalizar(dados) -> dict | None:
    """Aceita só dados válidos: concurso inteiro e 6 dezenas distintas entre 1 e 60.

    Retorna {'numero', 'data', 'dezenas' (ordenadas), 'premios': {acertos: valor por ganhador}}.
    """
    if not isinstance(dados, dict):
        return None
    try:
        numero = int(dados["numero"])
        dezenas = sorted(int(d) for d in dados["listaDezenas"])
    except (KeyError, TypeError, ValueError):
        return None
    if numero < 1 or len(dezenas) != 6 or len(set(dezenas)) != 6 or not all(1 <= d <= 60 for d in dezenas):
        return None
    premios: dict[int, float] = {}
    rateio = dados.get("listaRateioPremio")
    for faixa in rateio if isinstance(rateio, list) else []:
        try:
            acertos = FAIXA_PARA_ACERTOS.get(int(faixa["faixa"]))
            valor = float(faixa["valorPremio"])
        except (KeyError, TypeError, ValueError):
            continue
        if acertos and math.isfinite(valor) and valor >= 0:
            premios[acertos] = valor
    data = str(dados.get("dataApuracao") or "")
    return {"numero": numero, "data": data if len(data) == 10 else "", "dezenas": tuple(dezenas), "premios": premios}


def normalizar_do_site(dados) -> dict | None:
    """Converte um item de /api/sorteios do site ({numero, data, dezenas, premios}) para o formato de `normalizar`."""
    if not isinstance(dados, dict) or not isinstance(dados.get("premios"), dict):
        return None
    rateio = [
        {"faixa": faixa, "valorPremio": dados["premios"].get(str(acertos))}
        for faixa, acertos in FAIXA_PARA_ACERTOS.items()
    ]
    return normalizar(
        {
            "numero": dados.get("numero"),
            "dataApuracao": dados.get("data"),
            "listaDezenas": dados.get("dezenas"),
            "listaRateioPremio": rateio,
        }
    )


def _baixar(url: str):
    pedido = Request(url, headers={"User-Agent": "Mozilla/5.0 SenaMatch", "Accept": "application/json"})
    try:
        with urlopen(pedido, timeout=TIMEOUT) as resposta:
            corpo = resposta.read(MAX_BYTES + 1)
        if len(corpo) > MAX_BYTES:
            return None
        return json.loads(corpo)
    except (OSError, ValueError):
        return None


def _url_do_site(numero: int | None) -> str | None:
    base = os.environ.get("SENAMATCH_SORTEIOS_URL", SORTEIOS_SITE).strip()
    if not base.startswith("https://"):
        return None
    return f"{base}?n=1" if numero is None else f"{base}?concurso={int(numero)}"


def diagnosticar() -> list[str]:
    """Motivo da falha de cada fonte (Caixa e site), para mostrar quando a busca não funciona."""
    fontes = {"Caixa": API, "Site": _url_do_site(None)}
    motivos = []
    for nome, url in fontes.items():
        if not url:
            motivos.append(f"{nome}: endereço inválido (precisa ser https)")
            continue
        pedido = Request(url, headers={"User-Agent": "Mozilla/5.0 SenaMatch", "Accept": "application/json"})
        try:
            with urlopen(pedido, timeout=TIMEOUT) as resposta:
                corpo = resposta.read(MAX_BYTES + 1)
            motivos.append(f"{nome}: HTTP {resposta.status}" + ("" if len(corpo) <= MAX_BYTES else ", resposta grande demais"))
        except HTTPError as erro:
            motivos.append(f"{nome}: HTTP {erro.code}")
        except OSError as erro:
            motivos.append(f"{nome}: {type(erro).__name__} ({erro})")
    return motivos


def buscar_concurso(numero: int | None = None, pelo_site: bool = False) -> dict | None:
    """Um concurso (None = o último). Devolve None se a API falhar ou responder algo inesperado.

    `pelo_site` consulta o endpoint /api/sorteios do site em vez da Caixa.
    """
    if not pelo_site:
        return normalizar(_baixar(API if numero is None else f"{API}/{int(numero)}"))
    url = _url_do_site(numero)
    dados = _baixar(url) if url else None
    sorteios = dados.get("sorteios") if isinstance(dados, dict) else None
    return normalizar_do_site(sorteios[0]) if isinstance(sorteios, list) and sorteios else None


def buscar_ultimos(quantidade: int) -> tuple[list[dict], int]:
    """Os `quantidade` concursos mais recentes (do mais novo ao mais antigo) e quantos falharam.

    Tenta a Caixa; se nem o último concurso vier, usa o site para todos (evita esperar o limite de tempo a cada um).
    """
    quantidade = max(1, min(int(quantidade), MAX_CONCURSOS))
    pelo_site = False
    ultimo = buscar_concurso()
    if ultimo is None:
        pelo_site = True
        ultimo = buscar_concurso(pelo_site=True)
    if ultimo is None:
        return [], quantidade
    numeros = range(ultimo["numero"] - 1, max(ultimo["numero"] - quantidade, 0), -1)
    with ThreadPoolExecutor(max_workers=6) as pool:
        outros = list(pool.map(partial(buscar_concurso, pelo_site=pelo_site), numeros))
    concursos = [ultimo] + [c for c in outros if c]
    return concursos, quantidade - len(concursos)
