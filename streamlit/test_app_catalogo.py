import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from streamlit.testing.v1 import AppTest

import catalogo_filtrado as cf
import manifesto as mf
import nucleo as n


def test_interface_experimental_isolada(monkeypatch):
    monkeypatch.setenv("SENAMATCH_DEV", "1")
    monkeypatch.delenv("SENAMATCH_SECRET", raising=False)
    monkeypatch.setattr(n, "carregar_ancoras_padrao", lambda: n.PADRAO_ANCORAS)
    chamadas = []

    def catalogo_teste(ancoras, semente):
        chamadas.append((ancoras, semente))
        return cf.CatalogoExperimental(n.ancoras_para_array(ancoras), semente, np.arange(10, dtype=np.uint32))

    monkeypatch.setattr(cf, "criar_catalogo", catalogo_teste)
    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
    assert not app.exception
    app.button(key="gerar_experimental").click().run()
    assert any("30 pares" in aviso.value for aviso in app.error)
    assert not chamadas

    texto = "; ".join(f"N{i + 1}: {2 * i + 1:02d}, {2 * i + 2:02d}" for i in range(30))
    app.text_area(key="ancoras_experimentais").input(texto).run()
    app.button(key="gerar_experimental").click().run()
    assert not app.exception
    assert len(chamadas) == 1
    assert app.session_state["catalogo_experimental"].total_lotes == 2
    assert app.number_input(key="numero_lote_experimental").value == 1
    assert len(app.dataframe[-1].value) == 5

    app.number_input(key="numero_lote_experimental").set_value(2).run()
    assert not app.exception
    assert app.number_input(key="numero_lote_experimental").value == 2
    app.text_area(key="ancoras_experimentais").input(texto + "; N31: 01, 02").run()
    assert not app.exception
    assert "catalogo_experimental" not in app.session_state


def test_id_do_catalogo_divergente_bloqueia_a_exibicao(monkeypatch):
    monkeypatch.setenv("SENAMATCH_DEV", "1")
    monkeypatch.setenv("SENAMATCH_ID_CATALOGO", "F00C-3C48")
    monkeypatch.delenv("SENAMATCH_SECRET", raising=False)
    monkeypatch.setattr(n, "carregar_ancoras_padrao", lambda: n.PADRAO_ANCORAS)

    def nao_deve_montar(*args, **kwargs):
        raise AssertionError("não deve montar o catálogo de um conjunto divergente")

    monkeypatch.setattr(n, "criar_catalogo", nao_deve_montar)
    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
    app.button(key="btn_gerar").click().run()
    assert not app.exception
    assert any("F00C-3C48" in erro.value and app.session_state["resultado"]["id"] in erro.value for erro in app.error)
    assert not app.success


def _manifesto(caminho, id_catalogo, ancoras_sha256="x"):
    caminho.write_text(
        json.dumps(
            {
                "id_catalogo": id_catalogo,
                "regras_versao": n.REGRAS_VERSAO,
                "ancoras_sha256": ancoras_sha256,
                "catalogo": {"total_lotes": 1},
                "amostra": [],
                "amostra_sha256": mf.amostra_sha256([]),
            }
        ),
        encoding="utf-8",
    )


def test_manifesto_oficial_define_o_id_esperado_e_bloqueia_outro_conjunto(monkeypatch, tmp_path):
    monkeypatch.delenv("SENAMATCH_DEV", raising=False)
    monkeypatch.delenv("SENAMATCH_ID_CATALOGO", raising=False)
    monkeypatch.setenv("SENAMATCH_SECRET", "segredo-de-teste")
    monkeypatch.setattr(n, "carregar_ancoras_padrao", lambda: n.PADRAO_ANCORAS)
    manifesto = tmp_path / "catalogo_manifesto.json"
    _manifesto(manifesto, "AAAA-BBBB")
    monkeypatch.setattr(mf, "MANIFESTO_PUBLICO", manifesto)

    def nao_deve_montar(*args, **kwargs):
        raise AssertionError("não deve montar o catálogo de um conjunto divergente")

    monkeypatch.setattr(n, "criar_catalogo", nao_deve_montar)
    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
    app.button(key="btn_gerar").click().run()
    assert not app.exception
    assert any("AAAA-BBBB" in erro.value and app.session_state["resultado"]["id"] in erro.value for erro in app.error)
    assert not app.success


def test_manifesto_com_mesmo_id_mas_outras_ancoras_bloqueia_a_exibicao(monkeypatch, tmp_path):
    monkeypatch.delenv("SENAMATCH_DEV", raising=False)
    monkeypatch.delenv("SENAMATCH_ID_CATALOGO", raising=False)
    monkeypatch.setenv("SENAMATCH_SECRET", "segredo-de-teste-2")
    monkeypatch.setattr(n, "carregar_ancoras_padrao", lambda: n.PADRAO_ANCORAS)
    id_gerado = n.criar_id_lote(n.criar_semente("segredo-de-teste-2", "593775", n.PADRAO_ANCORAS))
    manifesto = tmp_path / "catalogo_manifesto.json"
    _manifesto(manifesto, id_gerado)
    monkeypatch.setattr(mf, "MANIFESTO_PUBLICO", manifesto)
    monkeypatch.setattr(n, "criar_catalogo", lambda ancoras, semente: SimpleNamespace(total_lotes=1))

    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
    app.button(key="btn_gerar").click().run()
    assert not app.exception
    assert any("manifesto oficial" in erro.value and "âncoras" in erro.value for erro in app.error)
    assert not app.success
