import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

import manifesto as mf
import nucleo as n

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import exportar_lotes_d1 as export
import verificar_catalogo as verificar

SEMENTE = 0xF00C3C48 << 224
ANCORAS = [list(c) for c in n.PADRAO_ANCORAS]


def _jogos_validos(quantidade=3_000):
    """Jogos aprovados pelas regras v5, gerados com semente fixa (o catálogo de teste só sorteia deles)."""
    rng = np.random.default_rng(1)
    candidatos = np.sort(np.array([rng.choice(60, 6, replace=False) + 1 for _ in range(quantidade * 2)]), axis=1)
    return np.unique(candidatos[~n.jogos_excluidos(candidatos)], axis=0)


POOL = _jogos_validos()


class CatalogoVariado:
    """Catálogo pequeno em que cada lote tem jogos próprios (e válidos): erros de numeração aparecem nos testes."""

    total_aprovados = 5_003
    total_jogos = 5_000
    jogos_descartados = 3

    def __init__(self, total_lotes=1_000):
        self.total_lotes = total_lotes

    def gerar_lotes(self, numeros):
        lotes = np.array([POOL[np.random.default_rng(int(k)).choice(len(POOL), 5, replace=False)] for k in numeros], dtype=np.int64)
        return np.zeros_like(lotes), lotes


def test_amostra_tem_os_lotes_fixos_o_ultimo_e_e_estavel():
    numeros = mf.numeros_da_amostra(4_176_479)
    assert numeros == sorted(set(numeros)) and len(numeros) == mf.TAMANHO_AMOSTRA
    assert {1, 2, 647, 500_300, 4_176_479} <= set(numeros)
    assert numeros == mf.numeros_da_amostra(4_176_479)
    assert mf.numeros_da_amostra(3) == [1, 2, 3]


def test_manifesto_publico_nao_tem_segredo_nem_jogos_e_confere_com_o_proprio_catalogo():
    catalogo = CatalogoVariado()
    manifesto = mf.montar_manifesto_publico(catalogo, SEMENTE, "593775", ANCORAS)
    assert manifesto["id_catalogo"] == "F00C-3C48" and manifesto["regras_versao"] == "v5"
    assert manifesto["catalogo"]["total_lotes"] == 1_000
    assert mf.verificar_catalogo(manifesto, catalogo, SEMENTE, ANCORAS) == []
    texto = json.dumps(manifesto)
    assert str(SEMENTE) not in texto and '"jogos"' not in texto
    # o lote 647 do manifesto é o 647 do catálogo, e não outro
    item = next(i for i in manifesto["amostra"] if i["numero"] == 647)
    _, jogos = catalogo.gerar_lotes([646])  # gerar_lotes é 0-based; o manifesto numera de 1
    assert item["hash_sha256"] == n.hash_do_lote(jogos[0]) and item["dezenas_unicas"] == n.dezenas_unicas_do_lote(jogos[0])


def test_verificar_catalogo_aponta_cada_tipo_de_divergencia():
    catalogo = CatalogoVariado()
    manifesto = mf.montar_manifesto_publico(catalogo, SEMENTE, "593775", ANCORAS)

    assert any("ID" in p for p in mf.verificar_catalogo(manifesto, catalogo, SEMENTE ^ (0xFF << 248), ANCORAS))
    trocadas = [ANCORAS[1], ANCORAS[0], *ANCORAS[2:]]
    assert any("âncoras" in p for p in mf.verificar_catalogo(manifesto, catalogo, SEMENTE, trocadas))
    assert any("Total de lotes" in p for p in mf.verificar_catalogo(manifesto, CatalogoVariado(999), SEMENTE, ANCORAS))

    adulterado = json.loads(json.dumps(manifesto))
    adulterado["amostra"][0]["hash_sha256"] = "0" * 64
    problemas = mf.verificar_catalogo(adulterado, catalogo, SEMENTE, ANCORAS)
    assert any("amostra do manifesto foi alterada" in p for p in problemas)

    # catálogo com jogos diferentes (mesmo ID e totais): só a amostra denuncia
    class Outro(CatalogoVariado):
        def gerar_lotes(self, numeros):
            colunas, lotes = super().gerar_lotes([k + 1 for k in numeros])
            return colunas, lotes

    assert any("não bate" in p for p in mf.verificar_catalogo(manifesto, Outro(), SEMENTE, ANCORAS))


def test_carregar_manifesto_ignora_ausente_ou_invalido(tmp_path):
    assert mf.carregar_manifesto(tmp_path / "nao_existe.json") is None
    ruim = tmp_path / "ruim.json"
    ruim.write_text("{", encoding="utf-8")
    assert mf.carregar_manifesto(ruim) is None
    ruim.write_text('{"id_catalogo": "X"}', encoding="utf-8")
    assert mf.carregar_manifesto(ruim) is None
    bom = tmp_path / "bom.json"
    bom.write_text(json.dumps(mf.montar_manifesto_publico(CatalogoVariado(), SEMENTE, None, ANCORAS)), encoding="utf-8")
    assert mf.carregar_manifesto(bom)["id_catalogo"] == "F00C-3C48"


def test_dicas_de_divergencia_acham_erro_de_digitacao_sem_revelar_o_segredo():
    segredo = "meu-segredo-super-secreto"
    esperado = n.criar_id_lote(n.criar_semente(segredo, "593775", ANCORAS))
    dicas = mf.dicas_de_divergencia(segredo + "\n", "593775", ANCORAS, esperado)
    assert any("quebra de linha nas pontas" in d for d in dicas)
    assert any(mf.ancoras_sha256(ANCORAS)[:12] in d for d in dicas)
    dicas = mf.dicas_de_divergencia("outro-segredo", "593775", ANCORAS, esperado)
    assert any("Nenhuma variação simples" in d for d in dicas)
    assert not any(segredo in d or "outro-segredo" in d for d in dicas)


# ---- exportador: trava de ID, manifesto público e catalogo_meta ----------------------------------------------
def _exportar(monkeypatch, tmp_path, *argv, secret="segredo-de-teste", catalogo=None):
    monkeypatch.setenv("SENAMATCH_SECRET", secret)
    monkeypatch.delenv("SENAMATCH_ID_CATALOGO", raising=False)
    monkeypatch.setattr(n, "criar_catalogo", lambda ancoras, semente: catalogo or CatalogoVariado(total_lotes=5))
    ancoras = tmp_path / "sem_ancoras.json"  # inexistente: usa as âncoras padrão do código
    export.main(
        ["--saida", str(tmp_path / "lotes_carga.sql"), "--manifesto-publico", str(tmp_path / "publico.json"), "--ancoras", str(ancoras), *argv]
    )


def _id_do_teste(secret="segredo-de-teste"):
    return n.criar_id_lote(n.criar_semente(secret, "593775", ANCORAS))


def test_exportacao_completa_exige_id_esperado_e_recusa_id_diferente(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="id-esperado"):
        _exportar(monkeypatch, tmp_path)
    with pytest.raises(SystemExit, match="difere do esperado"):
        _exportar(monkeypatch, tmp_path, "--id-esperado", "AAAA-BBBB")
    assert list(tmp_path.glob("lotes_carga*")) == [] and not (tmp_path / "publico.json").exists()


def test_exportacao_completa_grava_manifesto_publico_e_meta_no_ultimo_arquivo(monkeypatch, tmp_path):
    _exportar(monkeypatch, tmp_path, "--id-esperado", _id_do_teste().lower(), "--lotes-por-arquivo", "2")
    arquivos = sorted(tmp_path.glob("lotes_carga_0*.sql"))
    assert [a.name for a in arquivos] == ["lotes_carga_001.sql", "lotes_carga_002.sql", "lotes_carga_003.sql"]
    assert "catalogo_meta" not in arquivos[0].read_text(encoding="utf-8")

    publico = json.loads((tmp_path / "publico.json").read_text(encoding="utf-8"))
    carga = json.loads((tmp_path / "lotes_carga_manifesto.json").read_text(encoding="utf-8"))
    assert publico["id_catalogo"] == carga["id_catalogo"] == _id_do_teste()
    assert carga["amostra_sha256"] == publico["amostra_sha256"] and carga["exportacao"]["completa"] is True
    # o SHA-256 do último arquivo no manifesto da carga já inclui o catalogo_meta
    assert carga["exportacao"]["arquivos"][-1]["sha256"] == verificar.sha256_do_arquivo(arquivos[-1])

    banco = sqlite3.connect(":memory:")
    banco.executescript((export.RAIZ / "schema.sql").read_text(encoding="utf-8"))
    for arquivo in arquivos:
        banco.executescript(arquivo.read_text(encoding="utf-8"))
    meta = banco.execute("SELECT id_catalogo, regras_versao, total_lotes, total_jogos, completa, amostra_sha256 FROM catalogo_meta").fetchall()
    assert meta == [(_id_do_teste(), "v5", 5, 25, 1, publico["amostra_sha256"])]
    assert banco.execute("SELECT COUNT(*) FROM lotes").fetchone()[0] == 5


def test_carga_parcial_marca_meta_incompleta_e_nao_grava_manifesto_publico(monkeypatch, tmp_path):
    _exportar(monkeypatch, tmp_path, "--quantidade", "3")
    assert not (tmp_path / "publico.json").exists()
    banco = sqlite3.connect(":memory:")
    banco.executescript((export.RAIZ / "schema.sql").read_text(encoding="utf-8"))
    banco.executescript((tmp_path / "lotes_carga.sql").read_text(encoding="utf-8"))
    assert banco.execute("SELECT total_lotes, completa FROM catalogo_meta").fetchone() == (3, 0)


# ---- verificador pós-carga ---------------------------------------------------------------------------------
def _site_falso(manifesto, meta=None, hash_errado_no=None, lote_incoerente=None):
    lotes = {i["numero"]: dict(i) for i in manifesto["amostra"]}
    if hash_errado_no:
        lotes[hash_errado_no]["hash_sha256"] = "f" * 64
    meta = meta or {
        "id_catalogo": manifesto["id_catalogo"],
        "regras_versao": manifesto["regras_versao"],
        "total_lotes": manifesto["catalogo"]["total_lotes"],
        "total_jogos": manifesto["catalogo"]["total_jogos"],
        "completa": True,
        "amostra_sha256": manifesto["amostra_sha256"],
    }

    def buscar(caminho):
        if caminho == "/api/catalogo":
            return 200, {"ok": True, **meta}
        if caminho.startswith("/api/lotes?numero="):
            numero = int(caminho.rsplit("=", 1)[1])
            if numero not in lotes:
                return 404, {"ok": False}
            dezenas = [1, 2] if numero == lote_incoerente else lotes[numero]["dezenas_unicas"]
            return 200, {"ok": True, "lote": {"numero": numero, "dezenas_unicas": dezenas, "hash_sha256": lotes[numero]["hash_sha256"]}}
        pedidas = {int(d) for d in caminho.split("=", 1)[1].replace("%2C", ",").split(",")}
        achados = [{"numero": k} for k, v in sorted(lotes.items()) if pedidas <= set(v["dezenas_unicas"])]
        return 200, {"ok": True, "match_exato": True, "total": len(achados), "lotes": achados}

    return buscar


def test_verificador_aprova_site_igual_ao_manifesto():
    manifesto = mf.montar_manifesto_publico(CatalogoVariado(), SEMENTE, "593775", ANCORAS)
    buscar = _site_falso(manifesto)
    assert verificar.verificar_identificacao(manifesto, buscar) == []
    assert verificar.verificar_amostra(manifesto, buscar) == []
    assert verificar.verificar_busca_e_inspecao(manifesto, buscar) == []


def test_verificador_denuncia_catalogo_diferente_hash_errado_e_busca_incoerente():
    manifesto = mf.montar_manifesto_publico(CatalogoVariado(), SEMENTE, "593775", ANCORAS)
    outro = {**_site_falso(manifesto)("/api/catalogo")[1], "id_catalogo": "7FBF-C752"}
    outro.pop("ok")
    problemas = verificar.verificar_identificacao(manifesto, _site_falso(manifesto, meta=outro))
    assert any("id_catalogo" in p and "7FBF-C752" in p for p in problemas)

    problemas = verificar.verificar_amostra(manifesto, _site_falso(manifesto, hash_errado_no=647))
    assert len(problemas) == 1 and "Lote 647" in problemas[0] and "hash" in problemas[0]

    # a busca aponta o lote 647, mas a inspeção dele devolve outras dezenas (o caso do cliente)
    problemas = verificar.verificar_busca_e_inspecao(manifesto, _site_falso(manifesto, lote_incoerente=647))
    assert any("647" in p and "não contém" in p for p in problemas)

    sem_catalogo = lambda caminho: (503, None)  # noqa: E731
    assert "503" in verificar.verificar_identificacao(manifesto, sem_catalogo)[0]


def test_hash_de_referencia_confere_nos_sql_e_aponta_divergencia(monkeypatch, tmp_path, capsys):
    _exportar(monkeypatch, tmp_path, "--id-esperado", _id_do_teste())
    publico = json.loads((tmp_path / "publico.json").read_text(encoding="utf-8"))
    item = next(i for i in publico["amostra"] if i["numero"] == 3)
    referencia = {3: item["hash_sha256"], 5: next(i for i in publico["amostra"] if i["numero"] == 5)["hash_sha256"]}

    # sem manifesto (carga parcial do Gate 1): só os hashes de referência são conferidos
    args = ["--sql-dir", str(tmp_path), "--manifesto", str(tmp_path / "nao_existe.json")]
    assert verificar.main([*args, "--hash-esperado", f"3={referencia[3]}"]) == 0
    assert verificar.main([*args, "--hash-esperado", "3=" + "a" * 64]) == 1
    assert verificar.main(args) == 2
    capsys.readouterr()

    def do_sql(numeros):
        return verificar.hashes_do_sql(tmp_path, numeros)

    assert verificar.verificar_hashes_esperados(referencia, do_sql) == []
    problemas = verificar.verificar_hashes_esperados({**referencia, 3: "a" * 64, 99: "b" * 64}, do_sql)
    assert any("Lote 3" in p and "difere" in p for p in problemas) and any("Lote 99" in p and "não encontrado" in p for p in problemas)
    assert verificar.ler_hash_esperado("647=" + "A" * 64) == (647, "a" * 64)
    with pytest.raises(Exception, match="NUMERO=SHA256"):
        verificar.ler_hash_esperado("647=curto")


def test_verificar_arquivos_sql_detecta_arquivo_alterado_e_carga_de_outro_catalogo(monkeypatch, tmp_path):
    _exportar(monkeypatch, tmp_path, "--id-esperado", _id_do_teste())
    manifesto = json.loads((tmp_path / "publico.json").read_text(encoding="utf-8"))
    assert verificar.verificar_arquivos_sql(manifesto, tmp_path) == []

    assert any("catálogo" in p for p in verificar.verificar_arquivos_sql({**manifesto, "id_catalogo": "7FBF-C752"}, tmp_path))
    with (tmp_path / "lotes_carga.sql").open("a", encoding="utf-8") as arq:
        arq.write("-- alterado\n")
    assert any("foi alterado" in p for p in verificar.verificar_arquivos_sql(manifesto, tmp_path))
    assert verificar.verificar_arquivos_sql(manifesto, tmp_path / "vazio")[0].endswith("rode o exportador antes.")
