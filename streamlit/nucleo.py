"""
SenaMatch - núcleo de cálculo (sem Streamlit).

Estrutura:
  - 30 colunas (N1..N30), cada uma com 2 dezenas âncora (as 60 dezenas, todas distintas).
  - Um BLOCO é a escolha de 6 colunas entre as 30: C(30,6) = 593.775 blocos.
  - Cada bloco gera 2^6 = 64 jogos (1 dezena de cada coluna escolhida): 38.001.600 jogos.
  - Cada dezena aparece no mesmo número de jogos (3.800.160): igualdade exata.
  - Os blocos são agrupados de 5 em 5 (118.755 GRUPOS, 320 jogos cada) e cada grupo forma 64 LOTES
    de 5 jogos: 7.600.320 lotes. O lote L (0-based) é o lote m = L % 64 do grupo G = L // 64.
    Herança: o jogo k (0..4) do lote vem da posição m do bloco 5*G' + (m + k) % 5, com
    G' = (G + k*23.751) mod 118.755. O jogo 1 (k=0) fica no próprio grupo; os outros 4 vêm de
    grupos diferentes, espalhados por toda a lista. Cada jogo aparece uma única vez, sem sorteio.

CATÁLOGO DE VENDA: os jogos que se enquadram nas regras de exclusão (ver `jogos_excluidos`) não entram em
nenhum lote; `Catalogo` forma os lotes de 5 só com os jogos aprovados, na ordem acima, com numeração própria.
Isso desfaz a igualdade exata entre as dezenas.

O código do apostador e o segredo (HMAC) definem a ORDEM dos blocos e a ordem dos
64 jogos dentro de cada bloco. Mesmo código + mesmas âncoras -> sempre o mesmo conjunto.
Tudo é calculado sob demanda (por faixa de lotes), sem guardar os 38 milhões de jogos.
"""

import hashlib
import hmac
import io
import json
import os
import re
import zipfile
from functools import lru_cache
from itertools import chain, combinations
from math import ceil, comb
from pathlib import Path

import numpy as np

NUM_COLUNAS = 30
COLUNAS_POR_BLOCO = 6
DEZENAS_POR_COLUNA = 2
JOGOS_POR_BLOCO = DEZENAS_POR_COLUNA**COLUNAS_POR_BLOCO  # 64
TOTAL_BLOCOS = comb(NUM_COLUNAS, COLUNAS_POR_BLOCO)  # 593.775
TOTAL_JOGOS = TOTAL_BLOCOS * JOGOS_POR_BLOCO  # 38.001.600
JOGOS_POR_LOTE = 5
TOTAL_LOTES = TOTAL_JOGOS // JOGOS_POR_LOTE  # 7.600.320
# 5 blocos (5 x 64 = 320 jogos) formam um grupo de 64 lotes de 5 jogos
TOTAL_GRUPOS = TOTAL_BLOCOS // JOGOS_POR_LOTE  # 118.755
LOTES_POR_GRUPO = JOGOS_POR_BLOCO  # 64
PASSO_DE_HERANCA = TOTAL_GRUPOS // JOGOS_POR_LOTE  # 23.751: espalha os 5 jogos de um lote por toda a lista
JOGOS_POR_DEZENA = comb(NUM_COLUNAS - 1, COLUNAS_POR_BLOCO - 1) * JOGOS_POR_BLOCO // DEZENAS_POR_COLUNA
DEZENA_MIN, DEZENA_MAX = 1, 60

# 192.000 lotes = 960.000 jogos por arquivo: cabe no limite de linhas do Excel (1.048.576)
LOTES_POR_ARQUIVO = 192_000
TOTAL_ARQUIVOS = ceil(TOTAL_LOTES / LOTES_POR_ARQUIVO)

# Pacotes ZIP de 5 arquivos (~26 MB) para baixar tudo em poucos downloads
ARQUIVOS_POR_ZIP = 5
TOTAL_ZIPS = ceil(TOTAL_ARQUIVOS / ARQUIVOS_POR_ZIP)

PADRAO_ANCORAS = [
    [7, 12], [11, 27], [6, 38], [31, 46], [50, 35], [14, 52], [34, 40], [55, 10], [17, 49], [45, 33],
    [3, 57], [13, 47], [16, 9], [24, 18], [20, 43], [23, 30], [1, 28], [25, 51], [22, 39], [8, 32],
    [15, 58], [56, 60], [37, 53], [4, 41], [19, 44], [36, 29], [21, 54], [42, 26], [2, 48], [5, 59],
]
ARQUIVO_ANCORAS_PADRAO = Path(__file__).with_name("ancoras_padrao.json")

CABECALHO_CSV = "Lote;Jogo;" + ";".join(f"D{k}" for k in range(1, COLUNAS_POR_BLOCO + 1)) + "\n"
BYTES_PREFIXO_CSV = 10  # 'LLLLLLL;J;'

# Jogo k (0..63) escolhe, na coluna j, a dezena de índice = bit j de k
BITS = ((np.arange(JOGOS_POR_BLOCO)[:, None] >> np.arange(COLUNAS_POR_BLOCO - 1, -1, -1)) & 1).astype(np.intp)


# ----------------------------------------------------------------------
# Segredo, semente e validação
# ----------------------------------------------------------------------
def criar_semente(segredo: str, codigo: str, ancoras: list[list[int]]) -> int:
    """Semente determinística: depende do código e das âncoras (a ordem das colunas conta)."""
    texto = "/".join(",".join(f"{d:02d}" for d in sorted(col)) for col in ancoras)
    digest = hmac.new(segredo.encode(), f"{codigo}|{texto}".encode(), hashlib.sha256).digest()
    return int.from_bytes(digest, "big")


def criar_id_lote(semente: int) -> str:
    """Identificador curto do lote, ex.: 'A3F9-12BC'."""
    h = f"{semente:064x}"[:8].upper()
    return f"{h[:4]}-{h[4:]}"


def dezenas_repetidas(ancoras: list[list[int]]) -> list[int]:
    todas = [d for col in ancoras for d in col]
    return sorted({d for d in todas if todas.count(d) > 1})


def validar_ancoras(ancoras: list[list[int | None]]) -> list[str]:
    """Lista de problemas (vazia = âncoras válidas)."""
    erros = []
    todas = [d for col in ancoras for d in col]
    if any(d is None for d in todas):
        erros.append("Há células vazias: preencha as 60 dezenas.")
        return erros
    if any(not DEZENA_MIN <= d <= DEZENA_MAX for d in todas):
        erros.append(f"As dezenas devem estar entre {DEZENA_MIN:02d} e {DEZENA_MAX:02d}.")
        return erros
    rep = dezenas_repetidas(ancoras)
    if rep:
        erros.append(
            "Dezenas repetidas: " + ", ".join(f"{d:02d}" for d in rep)
            + ". As 60 âncoras precisam ser todas diferentes."
        )
    return erros


# ----------------------------------------------------------------------
# Âncoras padrão definidas pelo usuário
# ----------------------------------------------------------------------
def carregar_ancoras_padrao(caminho: Path = ARQUIVO_ANCORAS_PADRAO) -> list[list[int]]:
    """Âncoras padrão salvas pelo usuário, ou as âncoras definidas no código."""
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        ancoras = [[int(d) for d in col] for col in dados]
        formato_ok = len(ancoras) == NUM_COLUNAS and all(len(c) == DEZENAS_POR_COLUNA for c in ancoras)
        if formato_ok and not validar_ancoras(ancoras):
            return ancoras
    except (OSError, ValueError, TypeError):
        pass
    return [list(c) for c in PADRAO_ANCORAS]


def salvar_ancoras_padrao(ancoras: list[list[int]], caminho: Path = ARQUIVO_ANCORAS_PADRAO) -> None:
    """Grava as âncoras como padrão (só se válidas). Escrita atômica: nunca deixa o arquivo pela metade."""
    if len(ancoras) != NUM_COLUNAS or any(len(c) != DEZENAS_POR_COLUNA for c in ancoras):
        raise ValueError("Formato inválido: são necessárias 30 colunas com 2 dezenas.")
    erros = validar_ancoras(ancoras)
    if erros:
        raise ValueError(erros[0])
    temporario = caminho.with_suffix(".tmp")
    temporario.write_text(json.dumps([list(c) for c in ancoras]), encoding="utf-8")
    os.replace(temporario, caminho)


def remover_ancoras_padrao(caminho: Path = ARQUIVO_ANCORAS_PADRAO) -> None:
    """Remove as âncoras personalizadas e restaura o padrão definido no código."""
    caminho.unlink(missing_ok=True)


# ----------------------------------------------------------------------
# Blocos e ordem
# ----------------------------------------------------------------------
@lru_cache(maxsize=1)
def todas_combinacoes() -> np.ndarray:
    """(593775, 6): colunas (0..29) de cada bloco, em ordem lexicográfica."""
    plano = np.fromiter(
        chain.from_iterable(combinations(range(NUM_COLUNAS), COLUNAS_POR_BLOCO)),
        dtype=np.uint8,
        count=TOTAL_BLOCOS * COLUNAS_POR_BLOCO,
    )
    return plano.reshape(TOTAL_BLOCOS, COLUNAS_POR_BLOCO)


@lru_cache(maxsize=2)
def ordem_dos_blocos(semente: int) -> np.ndarray:
    """ordem[p] = índice (na lista lexicográfica) do bloco que ocupa a posição p (0-based)."""
    return np.random.default_rng(semente).permutation(TOTAL_BLOCOS).astype(np.int32)


@lru_cache(maxsize=2)
def posicao_dos_blocos(semente: int) -> np.ndarray:
    """Inversa de ordem_dos_blocos: posição de cada bloco."""
    ordem = ordem_dos_blocos(semente)
    inv = np.empty_like(ordem)
    inv[ordem] = np.arange(TOTAL_BLOCOS, dtype=np.int32)
    return inv


def _mistura(x: np.ndarray) -> np.ndarray:
    """splitmix64 vetorizado: embaralhamento reproduzível e de acesso aleatório."""
    x = x + np.uint64(0x9E3779B97F4A7C15)
    x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return x ^ (x >> np.uint64(31))


def _ordem_dos_jogos(semente: int, posicoes: np.ndarray, k: np.ndarray | None = None) -> np.ndarray:
    """Padrão (0..63) que ocupa a posição k de cada bloco: permutação afim (a*k + b) mod 64.

    Com `a` ímpar é uma bijeção, então os 64 jogos do bloco aparecem uma vez cada, e o cálculo é
    O(1) por jogo. (a, b) dependem só de (semente, posição). `k` tem o shape de `posicoes`
    (ou (n, 64) se omitido: ordem completa de cada bloco).
    """
    chave = np.uint64(semente & 0xFFFFFFFFFFFFFFFF)
    with np.errstate(over="ignore"):
        h = _mistura(np.asarray(posicoes).astype(np.uint64) ^ chave)
    a = ((h & np.uint64(63)) | np.uint64(1)).astype(np.int64)
    b = ((h >> np.uint64(6)) & np.uint64(63)).astype(np.int64)
    if k is None:
        a, b, k = a[:, None], b[:, None], np.arange(JOGOS_POR_BLOCO, dtype=np.int64)
    return (a * k + b) % JOGOS_POR_BLOCO


def ancoras_para_array(ancoras: list[list[int]]) -> np.ndarray:
    return np.asarray(ancoras, dtype=np.uint8).reshape(NUM_COLUNAS, DEZENAS_POR_COLUNA)


def gerar_blocos(ancoras: np.ndarray, semente: int, posicoes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Gera os blocos de origem (6 colunas + 64 jogos) nas posições dadas (0-based).

    Retorna (colunas (n,6), jogos (n,64,6)); a dezena Dk de cada jogo pertence à k-ésima coluna
    do bloco (colunas em ordem crescente), preservando a ancoragem. O jogo na posição k do bloco
    é o padrão definido por `_ordem_dos_jogos`.
    """
    posicoes = np.asarray(posicoes, dtype=np.int64)
    colunas = todas_combinacoes()[ordem_dos_blocos(semente)[posicoes]]
    por_coluna = ancoras[colunas]  # (n, 6, 2)
    jogos = por_coluna[:, np.arange(COLUNAS_POR_BLOCO)[None, :], BITS]  # (n, 64, 6)
    jogos = np.take_along_axis(jogos, _ordem_dos_jogos(semente, posicoes)[:, :, None], axis=1)
    return colunas, jogos


def origem_dos_jogos(lotes: np.ndarray, k: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(posição do bloco, posição do jogo no bloco) do jogo k (0..4) do lote (0-based).

    Lote L = G*64 + m. O jogo k vem do grupo G' = (G + k*PASSO) mod grupos, do bloco
    5*G' + (m + k) mod 5, na posição m. O jogo 0 (k=0) fica no próprio grupo.
    """
    lotes = np.asarray(lotes, dtype=np.int64)[..., None]
    k = np.asarray(k, dtype=np.int64)
    grupo, m = lotes // LOTES_POR_GRUPO, lotes % LOTES_POR_GRUPO
    grupo_origem = (grupo + k * PASSO_DE_HERANCA) % TOTAL_GRUPOS
    posicao = JOGOS_POR_LOTE * grupo_origem + (m + k) % JOGOS_POR_LOTE
    return posicao, np.broadcast_to(m, posicao.shape)


def lote_do_jogo(posicao_bloco: np.ndarray, j: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Inversa de origem_dos_jogos: (lote 0-based, k 0..4) do jogo j do bloco na posição dada."""
    posicao_bloco = np.asarray(posicao_bloco, dtype=np.int64)
    m = np.asarray(j, dtype=np.int64)
    k = (posicao_bloco % JOGOS_POR_LOTE - m) % JOGOS_POR_LOTE
    grupo = (posicao_bloco // JOGOS_POR_LOTE - k * PASSO_DE_HERANCA) % TOTAL_GRUPOS
    return grupo * LOTES_POR_GRUPO + m, k


def gerar_lotes(ancoras: np.ndarray, semente: int, lotes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Gera os lotes (0-based) com a distribuição por herança: cada lote tem 5 jogos.

    Cada jogo é o jogo j do bloco na posição p dadas por `origem_dos_jogos`. Como
    (lote, k) <-> (bloco, j) é uma bijeção, cada jogo do conjunto aparece exatamente uma vez.
    Retorna (colunas (n,5,6), jogos (n,5,6)): as colunas de origem de cada jogo e as dezenas,
    com as 6 dezenas de cada jogo em ordem crescente (colunas acompanham as dezenas).
    """
    lotes = np.asarray(lotes, dtype=np.int64)
    pos, j = origem_dos_jogos(lotes, np.arange(JOGOS_POR_LOTE))  # (n, 5)
    colunas = todas_combinacoes()[ordem_dos_blocos(semente)[pos]]  # (n, 5, 6)
    padrao = _ordem_dos_jogos(semente, pos, j)  # (n, 5)
    por_coluna = ancoras[colunas]  # (n, 5, 6, 2)
    escolha = BITS[padrao][..., None]  # (n, 5, 6, 1)
    jogos = np.take_along_axis(por_coluna, escolha, axis=3)[..., 0]
    crescente = np.argsort(jogos, axis=-1)
    return np.take_along_axis(colunas, crescente, axis=-1), np.take_along_axis(jogos, crescente, axis=-1)


# ----------------------------------------------------------------------
# Regras de exclusão de jogos (pedidas pelo cliente)
#
# Os jogos que se enquadram nas regras NÃO entram no catálogo de venda (ver `Catalogo`): os lotes
# de 5 são formados só com jogos aprovados. Excluir padrões não aumenta a chance de uma combinação
# (todas valem 1 em 50.063.860).
# ----------------------------------------------------------------------
REGRAS_VERSAO = "v5"  # registre com qual versão cada lote foi vendido
MAX_SEGUIDAS = 3  # exclui jogos com 4 ou mais dezenas consecutivas (ex.: 22-23-24-25)
MAX_POR_FAIXA = 3  # exclui jogos com mais de 3 dezenas em qualquer faixa de dezena
SOMA_MIN = 150  # exclui jogos cuja soma das 6 dezenas fique fora de [SOMA_MIN, SOMA_MAX] (limites incluídos)
SOMA_MAX = 216
MOTIVOS_EXCLUSAO = (
    "todas pares",
    "todas ímpares",
    f"{MAX_SEGUIDAS + 1} ou mais consecutivas",
    f"mais de {MAX_POR_FAIXA} na mesma faixa de dezena",
    f"soma fora de {SOMA_MIN} a {SOMA_MAX}",
)


def motivos_exclusao(jogos: np.ndarray) -> np.ndarray:
    """Máscaras de exclusão por regra, shape (5, ...): paridade, consecutivas, faixa de dezena e soma.

    jogos: (..., 6), com dezenas de 1 a 60, em qualquer ordem.
    """
    ordenados = np.sort(np.asarray(jogos, dtype=np.int16), axis=-1)
    if ordenados.shape[-1] != COLUNAS_POR_BLOCO:
        raise ValueError("Cada jogo deve ter 6 dezenas na última dimensão.")
    pares = (ordenados % 2 == 0).sum(axis=-1)
    seguidas = np.diff(ordenados, axis=-1) == 1
    sequencia = np.zeros(pares.shape, dtype=bool)
    # (MAX_SEGUIDAS + 1) consecutivas = MAX_SEGUIDAS diferenças iguais a 1 em sequência
    for i in range(seguidas.shape[-1] - MAX_SEGUIDAS + 1):
        sequencia |= seguidas[..., i : i + MAX_SEGUIDAS].all(axis=-1)
    faixas = (ordenados - 1) // 10
    repeticoes_por_dezena = (faixas[..., :, None] == faixas[..., None, :]).sum(axis=-1)
    faixa_concentrada = repeticoes_por_dezena.max(axis=-1) > MAX_POR_FAIXA
    soma = ordenados.sum(axis=-1)
    soma_fora = (soma < SOMA_MIN) | (soma > SOMA_MAX)
    return np.stack([pares == COLUNAS_POR_BLOCO, pares == 0, sequencia, faixa_concentrada, soma_fora])


def jogos_excluidos(jogos: np.ndarray) -> np.ndarray:
    """Máscara dos jogos excluídos por paridade, sequência, concentração na faixa 01-10 ... 51-60 ou soma."""
    return motivos_exclusao(jogos).any(axis=0)


# ----------------------------------------------------------------------
# Arquivos CSV
# ----------------------------------------------------------------------
def intervalo_do_arquivo(numero: int) -> tuple[int, int]:
    """Lotes [ini, fim) (0-based) do arquivo `numero` (1..TOTAL_ARQUIVOS)."""
    ini = (numero - 1) * LOTES_POR_ARQUIVO
    return ini, min(ini + LOTES_POR_ARQUIVO, TOTAL_LOTES)


def _escrever_2(saida: np.ndarray, col: int, valores: np.ndarray) -> None:
    saida[:, col] = 48 + valores // 10
    saida[:, col + 1] = 48 + valores % 10


def _csv_de_lotes(numeros: np.ndarray, jogos: np.ndarray) -> bytes:
    """CSV de largura fixa dos lotes (numeros: 0-based; jogos: (n, 5, 6))."""
    total_jogos_arquivo = len(numeros) * JOGOS_POR_LOTE
    saida = np.full((total_jogos_arquivo, BYTES_PREFIXO_CSV + 3 * COLUNAS_POR_BLOCO), ord(";"), dtype=np.uint8)

    lotes = np.repeat(numeros + 1, JOGOS_POR_LOTE)
    for k in range(7):
        saida[:, 6 - k] = 48 + (lotes // 10**k) % 10
    saida[:, 8] = 48 + np.tile(np.arange(1, JOGOS_POR_LOTE + 1), len(numeros))
    dezenas = jogos.reshape(total_jogos_arquivo, COLUNAS_POR_BLOCO).astype(np.int64)
    for k in range(COLUNAS_POR_BLOCO):
        _escrever_2(saida, BYTES_PREFIXO_CSV + 3 * k, dezenas[:, k])
    saida[:, -1] = ord("\n")
    return CABECALHO_CSV.encode() + saida.tobytes()


def gerar_csv(ancoras: list[list[int]], semente: int, numero_arquivo: int) -> bytes:
    """CSV (separador ';', abre direto no Excel): Lote;Jogo;D1..D6, linhas de largura fixa.

    Conjunto completo, sem as regras de exclusão (a venda usa `Catalogo.gerar_csv`).
    """
    ini, fim = intervalo_do_arquivo(numero_arquivo)
    lotes_arquivo = np.arange(ini, fim)
    _, jogos = gerar_lotes(ancoras_para_array(ancoras), semente, lotes_arquivo)
    return _csv_de_lotes(lotes_arquivo, jogos)


def arquivos_do_zip(numero_zip: int) -> range:
    """Números dos arquivos CSV que compõem o pacote ZIP `numero_zip` (1..TOTAL_ZIPS)."""
    ini = (numero_zip - 1) * ARQUIVOS_POR_ZIP + 1
    return range(ini, min(ini + ARQUIVOS_POR_ZIP, TOTAL_ARQUIVOS + 1))


def gerar_zip(ancoras: list[list[int]], semente: int, numero_zip: int, prefixo: str, progresso=None) -> bytes:
    """ZIP com os CSVs do pacote. `progresso(feitos, total)` é chamado a cada arquivo."""
    arquivos = arquivos_do_zip(numero_zip)
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, numero in enumerate(arquivos):
            zf.writestr(f"{prefixo}_parte{numero:02d}de{TOTAL_ARQUIVOS}.csv", gerar_csv(ancoras, semente, numero))
            if progresso:
                progresso(i + 1, len(arquivos))
    return saida.getvalue()


# ----------------------------------------------------------------------
# Conferência
# ----------------------------------------------------------------------
def interpretar_sorteios(texto: str) -> tuple[list[tuple[str, tuple[int, ...]]], list[str]]:
    """Lê um sorteio por linha (6 dezenas, separadas por espaço, vírgula, '-' ou ';').

    Uma linha pode ter um rótulo antes de ':' (ex.: 'Concurso 2800: 04 11 25 38 47 59').
    Retorna (sorteios válidos como (rótulo, dezenas), lista de erros).
    """
    sorteios: list[tuple[str, tuple[int, ...]]] = []
    erros: list[str] = []
    for n, linha in enumerate(texto.splitlines(), start=1):
        linha = linha.strip()
        if not linha:
            continue
        rotulo, _, resto = linha.rpartition(":")
        rotulo = rotulo.strip() or f"Sorteio {len(sorteios) + len(erros) + 1}"
        partes = resto.replace(",", " ").replace(";", " ").replace("-", " ").split()
        if not all(p.isdigit() for p in partes):
            erros.append(f"Linha {n}: use apenas números separados por espaço, vírgula ou hífen.")
            continue
        dezenas = [int(p) for p in partes]
        if len(dezenas) != 6:
            erros.append(f"Linha {n}: informe 6 dezenas (encontradas {len(dezenas)}).")
        elif len(set(dezenas)) != 6:
            erros.append(f"Linha {n}: há dezenas repetidas.")
        elif not all(DEZENA_MIN <= d <= DEZENA_MAX for d in dezenas):
            erros.append(f"Linha {n}: as dezenas devem estar entre {DEZENA_MIN:02d} e {DEZENA_MAX:02d}.")
        else:
            sorteios.append((rotulo, tuple(sorted(dezenas))))
    return sorteios, erros


def resumir_sorteio(ancoras: list[list[int]], sorteio: tuple[int, ...]) -> dict:
    """Contagem de Quadras, Quinas e Senas do lote inteiro por combinatória (instantâneo).

    Em cada coluna, a quantidade de dezenas sorteadas é 0, 1 ou 2. Num bloco com i2 colunas
    de 2, i1 de 1 e i0 de 0: as de 2 acertam em qualquer escolha, as de 1 acertam em
    1 das 2 escolhas e as de 0 nunca acertam.
    """
    anc = ancoras_para_array(ancoras)
    sorteadas = np.zeros(DEZENA_MAX + 1, dtype=bool)
    sorteadas[list(sorteio)] = True
    por_coluna = sorteadas[anc].sum(axis=1)
    a2, a1 = int((por_coluna == 2).sum()), int((por_coluna == 1).sum())
    a0 = NUM_COLUNAS - a1 - a2

    contagem = {4: 0, 5: 0, 6: 0}
    for i2 in range(min(a2, COLUNAS_POR_BLOCO) + 1):
        for i1 in range(min(a1, COLUNAS_POR_BLOCO - i2) + 1):
            i0 = COLUNAS_POR_BLOCO - i2 - i1
            if i0 > a0:
                continue
            blocos = comb(a2, i2) * comb(a1, i1) * comb(a0, i0)
            for j in range(i1 + 1):
                if i2 + j >= 4:
                    contagem[i2 + j] += blocos * comb(i1, j) * 2 ** (i2 + i0)
    return {
        "contagem": contagem,
        "melhor": min(a1 + a2, COLUNAS_POR_BLOCO),
        "cobertura": {"duplos": a2, "simples": a1},
    }


def conferir_sorteio(ancoras: list[list[int]], semente: int, sorteio: tuple[int, ...]) -> dict:
    """Confere o sorteio contra os 38 milhões de jogos sem percorrê-los todos.

    Um jogo só tem 4+ acertos se seu bloco tiver 4+ colunas que contenham dezenas sorteadas;
    só esses blocos (alguns milhares) são gerados e conferidos.
    Retorna: contagem por acertos (4, 5, 6), melhor resultado do lote e os jogos premiados
    (lote, jogo, dezenas, acertos), ordenados por acertos (desc), lote e jogo.
    """
    anc = ancoras_para_array(ancoras)
    sorteadas = np.zeros(DEZENA_MAX + 1, dtype=bool)
    sorteadas[list(sorteio)] = True

    por_coluna = sorteadas[anc].sum(axis=1)  # (30,): dezenas sorteadas em cada coluna
    a2, a1 = int((por_coluna == 2).sum()), int((por_coluna == 1).sum())
    ativa = por_coluna > 0
    # Cada coluna conta no máximo 1 acerto por jogo, e todo conjunto de colunas é um bloco.
    melhor = int(ativa.sum())

    # Cada jogo só tem 4+ acertos se seu bloco tiver 4+ colunas que contenham dezenas sorteadas
    candidatos = np.flatnonzero(ativa[todas_combinacoes()].sum(axis=1) >= 4)
    posicoes_blocos = np.sort(posicao_dos_blocos(semente)[candidatos]).astype(np.int64)
    _, jogos = gerar_blocos(anc, semente, posicoes_blocos)

    acertos = sorteadas[jogos].sum(axis=2)  # (n, 64)
    b, j = np.nonzero(acertos >= 4)
    n_acertos = acertos[b, j].astype(np.int64)
    # O jogo j do bloco na posição p é o jogo k do lote L (ver lote_do_jogo)
    lotes, k = lote_do_jogo(posicoes_blocos[b], j)
    ordem = np.lexsort((k, lotes, -n_acertos))
    b, j, k, n_acertos, lotes = b[ordem], j[ordem], k[ordem], n_acertos[ordem], lotes[ordem]

    return {
        "melhor": min(melhor, 6),
        "contagem": {m: int((n_acertos == m).sum()) for m in (4, 5, 6)},
        "blocos": lotes + 1,
        "jogos": k + 1,
        "dezenas": np.sort(jogos[b, j], axis=-1),
        "acertos": n_acertos,
        "cobertura": {"duplos": a2, "simples": a1},
    }


# ----------------------------------------------------------------------
# Conferência por lotes escolhidos, ranking, filtros e retorno financeiro
# ----------------------------------------------------------------------
MAX_LOTES_SELECIONADOS = 100_000  # 500.000 jogos
FAIXAS_PREMIADAS = (6, 5, 4)


def interpretar_lotes(texto: str, total: int = TOTAL_LOTES) -> tuple[np.ndarray | None, list[str]]:
    """Lê uma seleção de lotes como '25, 100-200, 1.000' (1-based).

    Retorna (lotes 0-based, ordenados e sem repetição; None se o texto estiver vazio), erros).
    Em caso de erro, o primeiro item é None.
    """
    texto = texto.strip()
    if not texto:
        return None, []
    faixas: list[tuple[int, int]] = []
    erros: list[str] = []
    for parte in re.split(r"[,;\s]+", texto):
        if not parte:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", parte.replace(".", ""))
        if not m:
            erros.append(f"'{parte}' não é um lote nem uma faixa (use, por exemplo, 25 ou 100-200).")
            continue
        ini, fim = int(m[1]), int(m[2] or m[1])
        if ini > fim:
            erros.append(f"Faixa invertida: {parte}.")
        elif ini < 1 or fim > total:
            erros.append(f"'{parte}' está fora do conjunto: os lotes vão de 1 a {total:,}.".replace(",", "."))
        else:
            faixas.append((ini - 1, fim))
    if erros:
        return None, erros
    faixas.sort()
    unidas: list[list[int]] = []
    for ini, fim in faixas:
        if unidas and ini <= unidas[-1][1]:
            unidas[-1][1] = max(unidas[-1][1], fim)
        else:
            unidas.append([ini, fim])
    quantidade = sum(fim - ini for ini, fim in unidas)
    if quantidade > MAX_LOTES_SELECIONADOS:
        limite = f"{MAX_LOTES_SELECIONADOS:,}".replace(",", ".")
        return None, [f"Selecione no máximo {limite} lotes por vez (você escolheu {quantidade:,}).".replace(",", ".")]
    return np.concatenate([np.arange(ini, fim, dtype=np.int64) for ini, fim in unidas]), []


def conferir_lotes(
    ancoras: list[list[int]],
    semente: int,
    lotes: np.ndarray,
    sorteios: list[tuple[int, ...]],
    catalogo: "Catalogo | None" = None,
) -> list[dict]:
    """Confere só os lotes dados (0-based) contra cada sorteio, gerando os jogos uma única vez.

    Com `catalogo`, os lotes são os do catálogo de venda (só jogos aprovados).

    Cada jogo vira uma máscara de bits (bit d = dezena d); os acertos são o popcount de
    (jogo & sorteio). Devolve, por sorteio, o mesmo formato de `conferir_sorteio` mais
    `jogos_conferidos`; `melhor` é o maior número de acertos entre os lotes escolhidos.
    """
    anc = ancoras_para_array(ancoras)
    lotes = np.asarray(lotes, dtype=np.int64)
    mascaras = [np.uint64(sum(1 << d for d in sorteio)) for sorteio in sorteios]
    partes: list[list[tuple[np.ndarray, ...]]] = [[] for _ in sorteios]
    melhor = [0] * len(sorteios)
    for ini in range(0, len(lotes), 20_000):
        grupo = lotes[ini : ini + 20_000]
        _, jogos = catalogo.gerar_lotes(grupo) if catalogo else gerar_lotes(anc, semente, grupo)
        bits = np.bitwise_or.reduce(np.left_shift(np.uint64(1), jogos.astype(np.uint64)), axis=-1)  # (n, 5)
        for i, mascara in enumerate(mascaras):
            acertos = np.bitwise_count(bits & mascara).astype(np.int64)
            melhor[i] = max(melhor[i], int(acertos.max()))
            idx, k = np.nonzero(acertos >= 4)
            partes[i].append((grupo[idx], k, acertos[idx, k], jogos[idx, k]))
    resultados = []
    for i in range(len(sorteios)):
        vazio = (np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0, np.int64), np.empty((0, COLUNAS_POR_BLOCO), np.uint8))
        lt, k, ac, dz = (np.concatenate(c) for c in zip(*partes[i])) if partes[i] else vazio
        ordem = np.lexsort((k, lt, -ac))
        lt, k, ac, dz = lt[ordem], k[ordem], ac[ordem], dz[ordem]
        resultados.append(
            {
                "melhor": min(melhor[i], 6),
                "contagem": {m: int((ac == m).sum()) for m in (4, 5, 6)},
                "blocos": lt + 1,
                "jogos": k + 1,
                "dezenas": dz,
                "acertos": ac,
                "jogos_conferidos": len(lotes) * JOGOS_POR_LOTE,
            }
        )
    return resultados


def filtrar_premiados(
    r: dict,
    faixas: tuple[int, ...] | None = None,
    lotes: np.ndarray | None = None,
    jogos: tuple[int, ...] | None = None,
) -> dict:
    """Restringe os jogos premiados às faixas (acertos), aos lotes (0-based) e/ou aos jogos (1 a 5) informados."""
    mascara = np.ones(len(r["acertos"]), dtype=bool)
    if faixas is not None:
        mascara &= np.isin(r["acertos"], faixas)
    if lotes is not None:
        mascara &= np.isin(r["blocos"] - 1, lotes)
    if jogos is not None:
        mascara &= np.isin(r["jogos"], jogos)
    return {chave: r[chave][mascara] for chave in ("blocos", "jogos", "dezenas", "acertos")}


def rotulos_unicos(sorteios: list[tuple[str, tuple[int, ...]]]) -> tuple[list[tuple[str, tuple[int, ...]]], list[str]]:
    """Torna os rótulos únicos ('Concurso 1', 'Concurso 1 (2)', ...) e devolve os rótulos que se repetiam."""
    usados: set[str] = set()
    repetidos: list[str] = []
    resultado = []
    for rotulo, dezenas in sorteios:
        novo, contador = rotulo, 1
        while novo in usados:
            contador += 1
            novo = f"{rotulo} ({contador})"
        if novo != rotulo and rotulo not in repetidos:
            repetidos.append(rotulo)
        usados.add(novo)
        resultado.append((novo, dezenas))
    return resultado, repetidos


def nome_de_arquivo(texto: str) -> str:
    """Troca por '_' tudo que não é letra, número ou hífen, para o rótulo servir de nome de arquivo."""
    return re.sub(r"[^\w-]+", "_", texto).strip("_") or "sorteio"


def ranking_por_lote(r: dict) -> dict:
    """Agrupa os jogos premiados por lote: contagem de Sena, Quina e Quadra e melhor resultado.

    Ordenado por Sena, Quina e Quadra (desc) e depois pelo número do lote.
    """
    lotes, acertos = np.asarray(r["blocos"]), np.asarray(r["acertos"])
    if not len(lotes):
        vazio = np.empty(0, np.int64)
        return {"lote": vazio, "sena": vazio, "quina": vazio, "quadra": vazio, "melhor": vazio}
    unicos, inverso = np.unique(lotes, return_inverse=True)
    contar = lambda m: np.bincount(inverso, weights=(acertos == m), minlength=len(unicos)).astype(np.int64)
    sena, quina, quadra = contar(6), contar(5), contar(4)
    melhor = np.zeros(len(unicos), dtype=np.int64)
    np.maximum.at(melhor, inverso, acertos)
    ordem = np.lexsort((unicos, -quadra, -quina, -sena))
    return {
        "lote": unicos[ordem], "sena": sena[ordem], "quina": quina[ordem], "quadra": quadra[ordem], "melhor": melhor[ordem]
    }


def calcular_retorno(contagem: dict[int, int], premios: dict[int, float], jogos: int, valor_aposta: float) -> dict:
    """Prêmio total, capital investido (jogos x valor da aposta), saldo e retorno percentual (ROI)."""
    premio = sum(contagem.get(f, 0) * premios.get(f, 0.0) for f in FAIXAS_PREMIADAS)
    investido = jogos * valor_aposta
    saldo = premio - investido
    return {"premio": premio, "investido": investido, "saldo": saldo, "roi": saldo / investido * 100 if investido else None}


# ----------------------------------------------------------------------
# Catálogo de venda: lotes de 5 formados só com os jogos aprovados
# ----------------------------------------------------------------------
class Catalogo:
    """Os jogos aprovados (fora das regras de exclusão), na ordem do conjunto completo, em lotes de 5.

    O lote N (0-based) reúne os jogos aprovados de posição 5N a 5N+4. Os jogos excluídos não entram em
    nenhum lote. Se o total de aprovados não for múltiplo de 5, os últimos jogos (`jogos_descartados`,
    no máximo 4) ficam sem lote. Cada jogo aprovado continua aparecendo uma única vez.

    Guarda só um bit por jogo do conjunto completo (~5 MB) e as somas acumuladas por palavra de 64 bits,
    o que permite achar "o jogo aprovado nº X" sem percorrer os 38 milhões de jogos.
    """

    def __init__(self, ancoras: list[list[int]], semente: int, aprovados: np.ndarray, por_dezena: np.ndarray, por_motivo):
        self.ancoras = [list(par) for par in ancoras]
        self.semente = semente
        self._anc = ancoras_para_array(ancoras)
        self._palavras = np.packbits(aprovados, bitorder="little").view("<u8")
        self._acumulado = np.concatenate(([0], np.cumsum(np.bitwise_count(self._palavras), dtype=np.int64)))
        self.total_aprovados = int(self._acumulado[-1])
        self.total_lotes = self.total_aprovados // JOGOS_POR_LOTE
        self.total_jogos = self.total_lotes * JOGOS_POR_LOTE
        self.jogos_descartados = self.total_aprovados - self.total_jogos
        self.total_excluidos = TOTAL_JOGOS - self.total_aprovados
        self.excluidos_por_motivo = {motivo: int(q) for motivo, q in zip(MOTIVOS_EXCLUSAO, por_motivo, strict=True)}
        self.total_arquivos = ceil(self.total_lotes / LOTES_POR_ARQUIVO)
        self.total_zips = ceil(self.total_arquivos / ARQUIVOS_POR_ZIP)
        # Jogos por dezena entre os que estão em lotes (tira os poucos descartados no fim)
        postos = np.arange(self.total_jogos, self.total_aprovados)
        sobra = self._jogos_dos_postos(postos)[1] if len(postos) else np.empty((0, COLUNAS_POR_BLOCO), np.uint8)
        self.jogos_por_dezena = por_dezena - np.bincount(sobra.ravel(), minlength=DEZENA_MAX + 1)

    # -- posições (0-based, no conjunto completo) e postos (0-based, entre os aprovados) --
    def aprovado(self, posicoes: np.ndarray) -> np.ndarray:
        """Máscara: o jogo na posição dada do conjunto completo é aprovado?"""
        posicoes = np.asarray(posicoes, dtype=np.int64)
        deslocamento = (posicoes & 63).astype(np.uint64)
        return ((self._palavras[posicoes >> 6] >> deslocamento) & np.uint64(1)).astype(bool)

    def posto(self, posicoes: np.ndarray) -> np.ndarray:
        """Quantos jogos aprovados vêm antes de cada posição (para um jogo aprovado, é o seu posto)."""
        posicoes = np.asarray(posicoes, dtype=np.int64)
        palavra = posicoes >> 6
        antes = (np.uint64(1) << (posicoes & 63).astype(np.uint64)) - np.uint64(1)
        return self._acumulado[palavra] + np.bitwise_count(self._palavras[palavra] & antes).astype(np.int64)

    def posicoes(self, postos: np.ndarray) -> np.ndarray:
        """Posição no conjunto completo do jogo aprovado de cada posto (inverso de `posto`)."""
        postos = np.asarray(postos, dtype=np.int64)
        if len(postos) and (postos.min() < 0 or postos.max() >= self.total_aprovados):
            raise ValueError("Posto fora do catálogo.")
        palavra = np.searchsorted(self._acumulado, postos, side="right") - 1
        resto = postos - self._acumulado[palavra]
        saida = np.empty(len(postos), dtype=np.int64)
        for ini in range(0, len(postos), 100_000):
            parte = slice(ini, ini + 100_000)
            bits = (self._palavras[palavra[parte], None] >> np.arange(64, dtype=np.uint64)) & np.uint64(1)
            alvo = (resto[parte, None] + 1).astype(np.uint64)
            saida[parte] = palavra[parte] * 64 + np.argmax(np.cumsum(bits, axis=1) == alvo, axis=1)
        return saida

    def _jogos_dos_postos(self, postos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(colunas, dezenas), ambos (n, 6), dos jogos aprovados nos postos dados."""
        posicoes = self.posicoes(postos)
        lotes, k = posicoes // JOGOS_POR_LOTE, posicoes % JOGOS_POR_LOTE
        unicos, inverso = np.unique(lotes, return_inverse=True)
        colunas, jogos = gerar_lotes(self._anc, self.semente, unicos)
        return colunas[inverso, k], jogos[inverso, k]

    def gerar_lotes(self, numeros: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Lotes do catálogo (0-based): retorna (colunas (n,5,6), jogos (n,5,6)), dezenas em ordem crescente."""
        numeros = np.asarray(numeros, dtype=np.int64)
        if len(numeros) and (numeros.min() < 0 or numeros.max() >= self.total_lotes):
            raise ValueError("Lote fora do catálogo.")
        postos = (numeros[:, None] * JOGOS_POR_LOTE + np.arange(JOGOS_POR_LOTE)).reshape(-1)
        colunas, jogos = self._jogos_dos_postos(postos)
        formato = (len(numeros), JOGOS_POR_LOTE, COLUNAS_POR_BLOCO)
        return colunas.reshape(formato), jogos.reshape(formato)

    # -- arquivos --
    def intervalo_do_arquivo(self, numero: int) -> tuple[int, int]:
        """Lotes [ini, fim) (0-based) do arquivo `numero` (1..total_arquivos)."""
        ini = (numero - 1) * LOTES_POR_ARQUIVO
        return ini, min(ini + LOTES_POR_ARQUIVO, self.total_lotes)

    def gerar_csv(self, numero_arquivo: int) -> bytes:
        ini, fim = self.intervalo_do_arquivo(numero_arquivo)
        lotes = np.arange(ini, fim)
        return _csv_de_lotes(lotes, self.gerar_lotes(lotes)[1])

    def arquivos_do_zip(self, numero_zip: int) -> range:
        ini = (numero_zip - 1) * ARQUIVOS_POR_ZIP + 1
        return range(ini, min(ini + ARQUIVOS_POR_ZIP, self.total_arquivos + 1))

    def gerar_zip(self, numero_zip: int, prefixo: str, progresso=None) -> bytes:
        arquivos = self.arquivos_do_zip(numero_zip)
        saida = io.BytesIO()
        with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, numero in enumerate(arquivos):
                zf.writestr(f"{prefixo}_parte{numero:02d}de{self.total_arquivos}.csv", self.gerar_csv(numero))
                if progresso:
                    progresso(i + 1, len(arquivos))
        return saida.getvalue()

    # -- conferência do catálogo inteiro --
    def conferir_sorteio(self, sorteio: tuple[int, ...]) -> dict:
        """Como `conferir_sorteio`, mas só com jogos aprovados e na numeração de lotes do catálogo.

        `melhor` é o maior número de acertos entre os jogos do catálogo; sem Quadra ou mais, usa-se
        no máximo 3 (com 6 dezenas sorteadas, sempre há jogos com 3 acertos no conjunto completo).
        """
        base = conferir_sorteio(self.ancoras, self.semente, sorteio)
        original = (base["blocos"] - 1) * JOGOS_POR_LOTE + (base["jogos"] - 1)
        indices = np.flatnonzero(self.aprovado(original))
        postos = self.posto(original[indices])
        em_lote = postos < self.total_jogos  # os poucos aprovados do fim, sem lote, ficam de fora
        indices, postos = indices[em_lote], postos[em_lote]
        lotes, k = postos // JOGOS_POR_LOTE, postos % JOGOS_POR_LOTE
        acertos = base["acertos"][indices]
        ordem = np.lexsort((k, lotes, -acertos))
        acertos, lotes, k, indices = acertos[ordem], lotes[ordem], k[ordem], indices[ordem]
        return {
            "melhor": int(acertos.max()) if len(acertos) else min(base["melhor"], 3),
            "contagem": {m: int((acertos == m).sum()) for m in (4, 5, 6)},
            "blocos": lotes + 1,
            "jogos": k + 1,
            "dezenas": base["dezenas"][indices],
            "acertos": acertos,
            "cobertura": base["cobertura"],
        }

    def resumir_sorteio(self, sorteio: tuple[int, ...]) -> dict:
        r = self.conferir_sorteio(sorteio)
        return {chave: r[chave] for chave in ("contagem", "melhor", "cobertura")}


def criar_catalogo(ancoras: list[list[int]], semente: int, tamanho: int = 50_000, progresso=None) -> Catalogo:
    """Monta o catálogo de venda percorrendo o conjunto completo (cerca de 20 a 40 segundos).

    `progresso(feitos, total)` é chamado a cada faixa de `tamanho` lotes originais.
    """
    anc = ancoras_para_array(ancoras)
    aprovados = np.empty(TOTAL_JOGOS, dtype=bool)
    por_motivo = np.zeros(len(MOTIVOS_EXCLUSAO), dtype=np.int64)
    por_dezena = np.zeros(DEZENA_MAX + 1, dtype=np.int64)
    for ini in range(0, TOTAL_LOTES, tamanho):
        fim = min(ini + tamanho, TOTAL_LOTES)
        _, jogos = gerar_lotes(anc, semente, np.arange(ini, fim))
        motivos = motivos_exclusao(jogos)  # (5, n, 5)
        ok = ~motivos.any(axis=0)
        aprovados[ini * JOGOS_POR_LOTE : fim * JOGOS_POR_LOTE] = ok.reshape(-1)
        por_motivo += motivos.reshape(len(MOTIVOS_EXCLUSAO), -1).sum(axis=1)
        por_dezena += np.bincount(jogos[ok].ravel(), minlength=DEZENA_MAX + 1)
        if progresso:
            progresso(fim, TOTAL_LOTES)
    return Catalogo(ancoras, semente, aprovados, por_dezena, por_motivo)


# ----------------------------------------------------------------------
# Pesquisa por número (catálogo de venda)
# ----------------------------------------------------------------------
def lote_e_jogo_do_numero(numero_jogo: int) -> tuple[int, int]:
    """(lote, jogo dentro do lote), ambos de 1 a N, do jogo de número global `numero_jogo` (1 a total_jogos).

    Os jogos são numerados em sequência pelos lotes: o jogo 1 é o jogo 1 do lote 1, o jogo 6 é o jogo 1 do lote 2.
    """
    if numero_jogo < 1:
        raise ValueError("O número do jogo começa em 1.")
    lote, resto = divmod(numero_jogo - 1, JOGOS_POR_LOTE)
    return lote + 1, resto + 1


def dezenas_unicas_do_lote(jogos) -> list[int]:
    """União das dezenas dos jogos do lote, em ordem crescente (o `dezenas_unicas` do D1 e de /api/lotes)."""
    return sorted({int(d) for jogo in np.asarray(jogos).tolist() for d in jogo})


def hash_do_lote(jogos) -> str:
    """SHA-256 do JSON compacto dos jogos do lote (o `hash_sha256` do D1 e de /api/lotes)."""
    compacto = json.dumps(np.asarray(jogos).tolist(), separators=(",", ":"))
    return hashlib.sha256(compacto.encode("utf-8")).hexdigest()
