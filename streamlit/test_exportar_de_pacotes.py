import hashlib
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

import manifesto as mf
import nucleo as n
from test_manifesto import CatalogoVariado

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import exportar_de_pacotes as de_pacotes
import exportar_lotes_d1 as export
import verificar_catalogo as verificar

ID = "F00C-3C48"
TOTAL_LOTES = 12


def _csvs(total=TOTAL_LOTES, por_csv=7):
    catalogo = CatalogoVariado(total)
    csvs = []
    for ini in range(0, total, por_csv):
        numeros = np.arange(ini, min(ini + por_csv, total))
        csvs.append(n._csv_de_lotes(numeros, catalogo.gerar_lotes(numeros)[1]))
    return catalogo, csvs


def _pacotes(pasta, csvs, id_catalogo=ID, repartir=((0,), (1,))):
    nomes = []
    for k, indices in enumerate(repartir, start=1):
        caminho = pasta / f"senamatch_593775_{id_catalogo}_pacote{k:02d}de{len(repartir)}.zip"
        with zipfile.ZipFile(caminho, "w") as zf:
            for i in indices:
                zf.writestr(f"x_parte{i + 1:02d}de{len(csvs)}.csv", csvs[i])
        nomes.append(caminho)
    return nomes


def _tabela(pasta, pacotes):
    linhas = ["| Arquivo | Bytes | SHA-256 |", "|---|---|---|"]
    linhas += [f"| `{p.name}` | 1 | `{hashlib.sha256(p.read_bytes()).hexdigest()}` |" for p in pacotes]
    caminho = pasta / "tabela.md"
    caminho.write_text("\n".join(linhas), encoding="utf-8")
    return caminho


def _rodar(pasta, *extra):
    de_pacotes.main(
        [
            "--pacotes", str(pasta), "--saida", str(pasta / "lotes_carga.sql"), "--manifesto-publico", str(pasta / "publico.json"),
            "--tabela-sha256", str(pasta / "tabela.md"), "--lotes-por-arquivo", "5", *extra,
        ]
    )


def test_reconstroi_a_carga_dos_pacotes_com_meta_e_manifesto(tmp_path):
    catalogo, csvs = _csvs()
    _tabela(tmp_path, _pacotes(tmp_path, csvs))
    _rodar(tmp_path)

    arquivos = sorted(tmp_path.glob("lotes_carga_0*.sql"))
    assert [a.name for a in arquivos] == ["lotes_carga_001.sql", "lotes_carga_002.sql", "lotes_carga_003.sql"]
    banco = sqlite3.connect(":memory:")
    banco.executescript((export.RAIZ / "schema.sql").read_text(encoding="utf-8"))
    for arquivo in arquivos:
        banco.executescript(arquivo.read_text(encoding="utf-8"))
    assert banco.execute("SELECT COUNT(*), MIN(numero), MAX(numero) FROM lotes").fetchone() == (12, 1, 12)
    # cada linha do D1 é exatamente o lote do catálogo original (dezenas e hash), e a meta traz o ID dos pacotes
    for numero in (1, 6, 12):
        _, jogos = catalogo.gerar_lotes([numero - 1])
        dezenas, hash_sha256 = banco.execute("SELECT dezenas_unicas, hash_sha256 FROM lotes WHERE numero = ?", (numero,)).fetchone()
        assert hash_sha256 == n.hash_do_lote(jogos[0])
        assert dezenas == ",".join(f"{d:02d}" for d in n.dezenas_unicas_do_lote(jogos[0]))
    meta = banco.execute("SELECT id_catalogo, regras_versao, total_lotes, completa FROM catalogo_meta").fetchone()
    assert meta == (ID, "v5", 12, 1)

    publico = json.loads((tmp_path / "publico.json").read_text(encoding="utf-8"))
    assert publico["id_catalogo"] == ID and publico["ancoras_sha256"] is None and publico["catalogo"]["total_lotes"] == 12
    # o manifesto gerado dos pacotes valida o catálogo original (sem exigir âncoras) e os arquivos SQL gravados
    assert mf.verificar_catalogo(publico, catalogo, 0xF00C3C48 << 224, [[1, 2]] * 30) == []
    assert verificar.verificar_arquivos_sql(publico, tmp_path) == []


def test_recusa_pacote_alterado_faltando_ou_de_outro_catalogo(tmp_path):
    _, csvs = _csvs()
    pacotes = _pacotes(tmp_path, csvs)
    _tabela(tmp_path, pacotes)

    pacotes[1].write_bytes(pacotes[1].read_bytes() + b"x")
    with pytest.raises(SystemExit, match="SHA-256"):
        _rodar(tmp_path)
    pacotes[1].unlink()
    with pytest.raises(SystemExit, match="Faltam pacotes"):
        _rodar(tmp_path)
    with pytest.raises(SystemExit):
        de_pacotes.main(["--pacotes", str(tmp_path / "vazia")])
    assert not list(tmp_path.glob("lotes_carga*"))

    _, csvs = _csvs()
    outra = tmp_path / "outra"
    outra.mkdir()
    pacotes = _pacotes(outra, csvs)
    _tabela(outra, pacotes)
    with pytest.raises(SystemExit, match="difere do dos pacotes"):
        _rodar(outra, "--id-catalogo", "AAAA-BBBB")


def test_recusa_csv_com_buraco_na_numeracao_ou_jogo_reprovado(tmp_path):
    catalogo, csvs = _csvs()
    # remove uma linha do meio do primeiro CSV: a numeração deixa de ser contínua
    cabecalho = n.CABECALHO_CSV.encode()
    corpo = csvs[0][len(cabecalho):]
    largura = de_pacotes.LARGURA_LINHA
    cortado = cabecalho + corpo[: 3 * largura] + corpo[4 * largura :]
    with pytest.raises(ValueError, match="não é contínua"):
        de_pacotes.ler_csv(cortado, 0, "teste.csv")
    with pytest.raises(ValueError, match="cabeçalho"):
        de_pacotes.ler_csv(b"outro\n" + corpo, 0, "teste.csv")
    with pytest.raises(ValueError, match="largura fixa"):
        de_pacotes.ler_csv(csvs[0][:-3], 0, "teste.csv")

    # um jogo com as 6 dezenas pares viola a regra v5: a exportação para antes de gravar o manifesto
    ruim = bytearray(csvs[0])
    inicio = len(cabecalho) + n.BYTES_PREFIXO_CSV
    for k in range(6):
        ruim[inicio + 3 * k : inicio + 3 * k + 2] = f"{2 * (k + 1):02d}".encode()
    csvs[0] = bytes(ruim)
    _tabela(tmp_path, _pacotes(tmp_path, csvs))
    with pytest.raises(ValueError, match="reprovado pelas regras v5"):
        _rodar(tmp_path)
    assert not (tmp_path / "publico.json").exists()
