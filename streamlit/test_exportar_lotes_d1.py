import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import exportar_lotes_d1 as export

LOTE_VALIDO = np.array(
    [[
        [1, 12, 23, 34, 45, 56],
        [2, 14, 25, 37, 48, 59],
        [3, 16, 27, 38, 49, 60],
        [4, 17, 28, 39, 50, 53],
        [5, 18, 29, 40, 47, 52],
    ]]
)


def test_validar_lote_rejeita_jogo_com_soma_fora_da_v5():
    lote = [
        [2, 3, 17, 36, 44, 53],
        [3, 13, 14, 23, 50, 58],
        [1, 4, 7, 25, 52, 55],
        [4, 29, 32, 45, 47, 50],
        [8, 30, 33, 41, 48, 50],
    ]

    jogo_fora_da_soma = np.array([lote[2]])
    assert export.n.jogos_excluidos(jogo_fora_da_soma).any()

    with pytest.raises(ValueError, match="reprovado pelas regras v5"):
        export.validar_lote(4_000_001, lote)


class CatalogoSimulado:
    """Devolve o mesmo lote válido para qualquer número: basta para exercitar a numeração e a gravação."""

    total_aprovados = 4_176_479 * 5 + 3
    total_jogos = 4_176_479 * 5
    jogos_descartados = 3

    def __init__(self, total_lotes=1):
        self.total_lotes = total_lotes

    def gerar_lotes(self, numeros):
        lotes = np.repeat(LOTE_VALIDO, len(numeros), axis=0)
        return np.zeros_like(lotes), lotes


def test_exportar_desempacota_catalogo_v5_e_grava_lote(tmp_path):
    arquivos, comandos = export.exportar(CatalogoSimulado(), 0, tmp_path / "carga.sql")
    conteudo = arquivos[0].read_text(encoding="utf-8")

    assert comandos == 1
    assert "(1," in conteudo
    assert "[1,12,23,34,45,56]" in conteudo


def test_dezenas_unicas_e_hash_iguais_aos_da_carga_do_d1():
    """A aba de pesquisa do app mostra os mesmos valores que o D1 e /api/lotes guardam para o lote."""
    jogos = LOTE_VALIDO[0]
    assert ",".join(f"{d:02d}" for d in export.n.dezenas_unicas_do_lote(jogos)) == export.dezenas_unicas(jogos.tolist())
    assert export.n.hash_do_lote(jogos) == export.hash_sha256(jogos.tolist())


def test_sql_exportado_carrega_no_schema_e_responde_como_a_api(tmp_path):
    """Ida e volta: o SQL gerado entra no schema.sql e a consulta de lotes.js acha o lote pela máscara."""
    arquivos, _ = export.exportar(CatalogoSimulado(total_lotes=3), 0, tmp_path / "carga.sql", lotes_por_arquivo=2)
    assert [a.name for a in arquivos] == ["carga_001.sql", "carga_002.sql"]

    banco = sqlite3.connect(":memory:")
    banco.executescript((export.RAIZ / "schema.sql").read_text(encoding="utf-8"))
    for arquivo in arquivos:
        banco.executescript(arquivo.read_text(encoding="utf-8"))

    assert [l[0] for l in banco.execute("SELECT numero FROM lotes ORDER BY numero")] == [1, 2, 3]
    jogos = LOTE_VALIDO[0].tolist()
    numero, dezenas, mascara, hash_sha256, texto, status = banco.execute("SELECT * FROM lotes WHERE numero = 3").fetchone()
    assert json.loads(texto) == jogos
    assert hashlib.sha256(texto.encode("utf-8")).hexdigest() == hash_sha256
    assert dezenas == ",".join(f"{d:02d}" for d in sorted({d for j in jogos for d in j}))
    assert mascara == sum(1 << (d - 1) for d in {d for j in jogos for d in j})
    assert mascara >= 2**53 and status == "disponivel"  # a dezena 60 usa o bit 59, além da precisão de um Number JS

    consulta = "SELECT numero FROM lotes WHERE status = 'disponivel' AND (mascara_bits & CAST(? AS INTEGER)) = CAST(? AS INTEGER) ORDER BY numero"
    busca = str((1 << 0) | (1 << 59))  # dezenas 01 e 60, como a API monta a máscara de busca
    assert [l[0] for l in banco.execute(consulta, (busca, busca))] == [1, 2, 3]


def test_exportar_recusa_quantidade_maior_que_o_catalogo(tmp_path):
    with pytest.raises(ValueError, match="catálogo v5 tem só 1 lotes"):
        export.exportar(CatalogoSimulado(), 2, tmp_path / "carga.sql")


def test_saida_anterior_bloqueia_a_exportacao_e_sobrescrever_remove(tmp_path):
    saida = tmp_path / "lotes_carga.sql"
    antigos = [tmp_path / "lotes_carga_001.sql", tmp_path / "lotes_carga_002.sql", tmp_path / "lotes_carga_manifesto.json"]
    for antigo in antigos:
        antigo.write_text("velho", encoding="utf-8")
    (tmp_path / "outro.sql").write_text("não relacionado", encoding="utf-8")

    with pytest.raises(FileExistsError, match="--sobrescrever"):
        export.preparar_saida(saida, sobrescrever=False)
    assert all(a.exists() for a in antigos)

    export.preparar_saida(saida, sobrescrever=True)
    assert not any(a.exists() for a in antigos)
    assert (tmp_path / "outro.sql").exists()
    export.preparar_saida(saida, sobrescrever=False)


def test_manifesto_descreve_a_exportacao_sem_segredo_nem_jogos(tmp_path):
    catalogo = CatalogoSimulado(total_lotes=3)
    arquivos, comandos = export.exportar(catalogo, 0, tmp_path / "carga.sql", lotes_por_arquivo=2)
    semente = 0xF00C3C48 << 224

    manifesto = export.montar_manifesto(catalogo, semente, "593775", arquivos, 0, 2, comandos)

    assert manifesto["id_catalogo"] == "F00C-3C48"
    assert manifesto["regras_versao"] == "v5" and manifesto["codigo"] == "593775"
    assert manifesto["catalogo"] == {
        "total_lotes": 3,
        "total_jogos": 4_176_479 * 5,
        "jogos_aprovados": 4_176_479 * 5 + 3,
        "jogos_descartados": 3,
    }
    exportacao = manifesto["exportacao"]
    assert exportacao["completa"] is True and exportacao["lotes"] == 3 and exportacao["jogos"] == 15
    assert [(a["primeiro_lote"], a["ultimo_lote"], a["lotes"]) for a in exportacao["arquivos"]] == [(1, 2, 2), (3, 3, 1)]
    for item, arquivo in zip(exportacao["arquivos"], arquivos, strict=True):
        assert item["sha256"] == hashlib.sha256(arquivo.read_bytes()).hexdigest()
        assert item["bytes"] == arquivo.stat().st_size
    texto = json.dumps(manifesto)
    assert "[1,12,23" not in texto and "[1, 12, 23" not in texto and str(semente) not in texto


def test_quantidade_padrao_exporta_o_catalogo_inteiro(monkeypatch):
    monkeypatch.setenv("SENAMATCH_SECRET", "segredo-de-teste")
    assert export.ler_argumentos([]).quantidade == 0
