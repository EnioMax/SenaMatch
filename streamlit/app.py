"""
SenaMatch - Simulador de Lotes (v5)

Regra do conjunto:
  - 30 colunas (N1..N30), cada uma com 2 dezenas âncora (as 60 dezenas, todas diferentes).
  - Um BLOCO é a escolha de 6 colunas entre as 30: C(30;6) = 593.775 blocos.
  - Cada bloco gera 2^6 = 64 jogos (1 dezena de cada coluna escolhida), sem repetição.
  - Total do conjunto: 593.775 x 64 = 38.001.600 jogos; cada dezena aparece no mesmo número de jogos.
  - Distribuição: os blocos formam 118.755 grupos de 5 (320 jogos), e cada grupo vira 64 lotes de
    5 jogos: 7.600.320 lotes. O jogo k (0..4) do lote m do grupo G vem da posição m do bloco
    5 x G' + (m + k) mod 5, com G' = (G + k x 23.751) mod 118.755. O jogo 1 fica no próprio grupo
    e os outros 4 são herdados de grupos diferentes. Nenhum jogo se repete. A regra é fixa (sem sorteio).
  - Cada jogo mostra as 6 dezenas em ordem crescente (menor à esquerda), como o resultado do sorteio.

Catálogo de venda: jogos com 6 pares, 6 ímpares, 4+ consecutivas ou mais de 3 dezenas na mesma faixa de dezena
ficam de fora. Os lotes de 5 são formados só com os jogos aprovados (nucleo.Catalogo), com numeração própria.

O código do apostador e o segredo do servidor definem a ORDEM dos blocos e dos jogos
(HMAC). Mesmo código + mesmas âncoras -> sempre o mesmo conjunto.
Os jogos são gerados sob demanda e entregues em arquivos CSV (cabem no Excel).

Segredo: defina SENAMATCH_SECRET em st.secrets (Streamlit Cloud) ou como variável de ambiente.
O app não inicia sem ele; para testes locais use SENAMATCH_DEV=1.
"""

import os

import numpy as np
import pandas as pd
import streamlit as st

import caixa
import catalogo_filtrado as cf
import manifesto as mf
import nucleo as n

FAIXAS = {6: "🏆 Sena", 5: "🥈 Quina", 4: "🥉 Quadra"}
MAX_JOGOS_EXIBIDOS = 200
LOTES_NA_TELA = 15
COLUNAS_NA_TELA = 3
MAX_SORTEIOS = 1000
MAX_DETALHES = 5  # até aqui mostra os jogos premiados de todos os sorteios
MAX_RANKING = 100  # lotes mostrados no ranking (o CSV leva todos)
VALOR_APOSTA_PADRAO = 6.00
FILTROS_PADRAO = {"filtro_faixas": list(FAIXAS), "filtro_lotes": "", "filtro_jogo": "Todos"}

# Uma cor por posição de coluna dentro do lote (tons que funcionam em tema claro e escuro)
CORES = ["#d97706", "#059669", "#2563eb", "#9333ea", "#dc2626", "#db2777"]
COR_ACERTO = "#059669"

ESTILO_BOLA = (
    "display:inline-flex;align-items:center;justify-content:center;"
    "width:34px;height:34px;border-radius:50%;font-weight:600;font-size:14px;"
    "box-sizing:border-box;"
)


# ----------------------------------------------------------------------
# Segredo
# ----------------------------------------------------------------------
def obter_segredo() -> tuple[str, bool]:
    """Retorna (segredo, seguro). Sem segredo configurado, o app para (falha fechada).

    O modo de desenvolvimento só existe com SENAMATCH_DEV=1 no ambiente (nunca no deploy).
    """
    try:
        segredo = str(st.secrets["SENAMATCH_SECRET"])
    except Exception:
        segredo = os.environ.get("SENAMATCH_SECRET", "")
    if segredo:
        return segredo, True
    if os.environ.get("SENAMATCH_DEV") == "1":
        return "segredo-de-desenvolvimento", False
    st.error("Configuração incompleta: defina SENAMATCH_SECRET (Secrets do Streamlit ou variável de ambiente).")
    st.stop()


def manifesto_oficial() -> dict | None:
    """Manifesto público do catálogo (catalogo_manifesto.json, versionado). Em desenvolvimento (SENAMATCH_DEV=1) não vale."""
    if os.environ.get("SENAMATCH_DEV") == "1":
        return None
    return mf.carregar_manifesto(mf.MANIFESTO_PUBLICO)


def id_esperado() -> str:
    """ID do catálogo da venda (ex.: F00C-3C48): SENAMATCH_ID_CATALOGO (Secrets ou ambiente) ou o do manifesto; vazio = sem checagem."""
    try:
        valor = st.secrets["SENAMATCH_ID_CATALOGO"]
    except Exception:
        valor = os.environ.get("SENAMATCH_ID_CATALOGO", "")
    if not str(valor).strip():
        valor = (manifesto_oficial() or {}).get("id_catalogo", "")
    return str(valor).strip().upper()


def motivo_da_divergencia(res: dict) -> str | None:
    """Por que o conjunto gerado não é o catálogo da venda (D1 e site), ou None se bate."""
    esperado = id_esperado()
    if esperado and res["id"] != esperado:
        return (
            f"O ID do conjunto gerado é **{res['id']}**, mas o catálogo da venda (D1 e site) é **{esperado}**. "
            "Os lotes deste conjunto não são os do site. Confira o SENAMATCH_SECRET, o código do apostador e as "
            "âncoras: devem ser exatamente os usados na carga do D1."
        )
    manifesto = manifesto_oficial()
    if manifesto is None:
        return None
    chave = ("manifesto_conferido", res["id"], mf.ancoras_sha256(res["ancoras"]), manifesto["amostra_sha256"])
    if chave not in st.session_state:
        st.session_state[chave] = mf.verificar_catalogo(manifesto, catalogo_de(res), res["semente"], res["ancoras"])
    if st.session_state[chave]:
        return (
            "O conjunto gerado não bate com o manifesto oficial do catálogo (`catalogo_manifesto.json`): "
            + " ".join(st.session_state[chave])
        )
    return None


def id_divergente(res: dict) -> bool:
    """Avisa e devolve True se o conjunto gerado não é o catálogo carregado no D1 (outro segredo, código, âncoras ou regras)."""
    motivo = motivo_da_divergencia(res)
    if motivo:
        st.error(motivo)
    return motivo is not None


# ----------------------------------------------------------------------
# Exibição
# ----------------------------------------------------------------------
def html_bloco(colunas: np.ndarray, jogos: np.ndarray, destaque: int | None = None) -> str:
    """Os jogos de um lote (colunas e jogos: (5, 6)); cada bolinha mostra a coluna de origem ao passar o mouse.

    `destaque` (1 a 5) realça o jogo pesquisado.
    """
    celula = "padding:2px 4px;text-align:center;"
    bola = (
        "display:inline-flex;align-items:center;justify-content:center;width:28px;height:28px;"
        "border-radius:50%;font-weight:600;font-size:12px;color:#fff;box-sizing:border-box;"
    )
    cabecalho = "".join(
        f'<th style="{celula}font-size:11px;line-height:1.3;color:{CORES[k]};">D{k + 1}</th>' for k in range(6)
    )
    linhas = []
    for num, (jogo, cols) in enumerate(zip(jogos, colunas), start=1):
        celulas = "".join(
            f'<td style="{celula}"><span title="N{int(cols[k]) + 1}" style="{bola}background:{CORES[k]};">{int(d):02d}</span></td>'
            for k, d in enumerate(jogo)
        )
        fundo = "background:#fbbf2433;" if num == destaque else ""
        linhas.append(
            f'<tr style="{fundo}"><td style="padding:2px 6px 2px 0;font-weight:600;white-space:nowrap;font-size:13px;">Jogo {num}</td>{celulas}</tr>'
        )
    return (
        '<div style="overflow-x:auto;"><table style="border-collapse:collapse;">'
        f'<thead><tr><th></th>{cabecalho}</tr></thead><tbody>' + "".join(linhas) + "</tbody></table></div>"
    )


def html_jogo_conferido(bloco: int, jogo: int, dezenas: np.ndarray, sorteio: tuple[int, ...]) -> str:
    """Dezenas acertadas em destaque (cheias, com brilho); as demais apagadas."""
    acertos = sorted(int(d) for d in dezenas if int(d) in sorteio)
    bolas = "".join(
        f'<span style="{ESTILO_BOLA}'
        + (
            f"background:{COR_ACERTO};color:#fff;border:2px solid {COR_ACERTO};box-shadow:0 0 0 3px {COR_ACERTO}55;"
            if int(d) in acertos
            else "border:2px solid #9ca3af55;color:#9ca3af;opacity:.5;font-weight:400;"
        )
        + f'">{int(d):02d}</span>'
        for d in dezenas
    )
    lista = ", ".join(f"{d:02d}" for d in acertos)
    return (
        '<div style="display:flex;align-items:center;gap:8px;margin:6px 0;flex-wrap:wrap;">'
        f'<span style="min-width:150px;font-weight:600;">Lote {bloco:07d} · Jogo {jogo}</span>{bolas}'
        f'<span style="margin-left:6px;"><b>{FAIXAS[len(acertos)]} · {len(acertos)} acertos</b>: {lista}</span></div>'
    )


def milhar(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def reais(valor: float) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@st.cache_resource(show_spinner=False, max_entries=2)
def obter_catalogo(ancoras: tuple, semente: int) -> n.Catalogo:
    """Catálogo de venda do conjunto (os jogos aprovados em lotes de 5); montado uma vez por conjunto."""
    return n.criar_catalogo([list(par) for par in ancoras], semente)


def catalogo_de(res: dict) -> n.Catalogo:
    return obter_catalogo(tuple(tuple(par) for par in res["ancoras"]), res["semente"])


def avisar_sorteios_excluidos(sorteios: list[tuple[str, tuple[int, ...]]]) -> None:
    """Explica os sorteios que, como jogo, estariam fora do catálogo pelas regras de exclusão."""
    for rotulo, dezenas in sorteios:
        motivos = [
            m for m, ativo in zip(n.MOTIVOS_EXCLUSAO, n.motivos_exclusao(np.array(dezenas)), strict=True) if ativo
        ]
        if motivos:
            st.info(
                f"**{rotulo}** ({' '.join(f'{d:02d}' for d in dezenas)}) se enquadra nas regras de exclusão "
                f"({', '.join(motivos)}): esse jogo não existe no catálogo, então **Sena não é possível** neste sorteio. "
                "Quinas e Quadras vêm de outros jogos aprovados que acertam 5 ou 4 dessas dezenas."
            )


def mostrar_regras_exclusao(cat: n.Catalogo) -> None:
    """Regras do cliente: os jogos excluídos não entram em nenhum lote."""
    with st.expander(f"✅ Jogos excluídos do catálogo (regras {n.REGRAS_VERSAO})", expanded=False):
        st.write(
            "Ficam **de fora** os jogos com **as 6 dezenas pares**, **as 6 ímpares** ou "
            f"**{n.MAX_SEGUIDAS + 1} ou mais dezenas consecutivas** (ex.: 22-23-24-25), "
            f"ou com **mais de {n.MAX_POR_FAIXA} dezenas na mesma faixa** "
            "(01-10, 11-20, 21-30, 31-40, 41-50 ou 51-60). "
            f"Também ficam de fora os jogos cuja **soma das 6 dezenas** não esteja **entre {n.SOMA_MIN} e {n.SOMA_MAX}** "
            "(limites incluídos). "
            "Os lotes de 5 são formados só com os jogos aprovados, na ordem do conjunto completo."
        )
        a, b, c, d = st.columns(4)
        a.metric("Jogos do conjunto completo", milhar(n.TOTAL_JOGOS))
        b.metric("Jogos excluídos", milhar(cat.total_excluidos))
        c.metric("Jogos aprovados", milhar(cat.total_aprovados))
        d.metric("Lotes formados", milhar(cat.total_lotes))
        st.table(
            pd.DataFrame(
                {"Jogos excluídos": [milhar(q) for q in cat.excluidos_por_motivo.values()]},
                index=pd.Index([m.capitalize() for m in cat.excluidos_por_motivo], name="Regra"),
            )
        )
        st.caption("Um jogo pode se enquadrar em mais de uma regra; por isso, a soma das contagens por regra pode superar o total excluído.")
        if cat.jogos_descartados:
            st.caption(
                f"Como {milhar(cat.total_aprovados)} não é múltiplo de {n.JOGOS_POR_LOTE}, os últimos "
                f"{cat.jogos_descartados} jogos aprovados ficam sem lote."
            )
        st.caption(
            "Excluir padrões não aumenta a chance de uma combinação: todas valem 1 em 50.063.860. "
            "Com a exclusão, as dezenas deixam de aparecer exatamente o mesmo número de vezes."
        )


def mostrar_pesquisa(cat: n.Catalogo, id_conjunto: str) -> None:
    """Pesquisa um lote (1 a total_lotes) ou um jogo (1 a total_jogos, numerados em sequência pelos lotes)."""
    st.write(
        "Informe o número de um lote ou de um jogo do catálogo. O jogo é numerado em sequência: o jogo 1 é o "
        "Jogo 1 do lote 1, o jogo 6 é o Jogo 1 do lote 2, e assim por diante."
    )
    tipo = st.radio("Pesquisar por", ["Número do lote", "Número do jogo"], horizontal=True, key="tipo_pesquisa")
    por_lote = tipo == "Número do lote"
    limite = cat.total_lotes if por_lote else cat.total_jogos
    # Chave própria por tipo: os limites são diferentes e o valor de um não pode estourar o máximo do outro
    numero = int(
        st.number_input(
            f"Número do {'lote' if por_lote else 'jogo'} (1 a {milhar(limite)})",
            min_value=1,
            max_value=limite,
            value=1,
            step=1,
            key="numero_pesquisa_lote" if por_lote else "numero_pesquisa_jogo",
        )
    )
    lote, jogo = (numero, None) if por_lote else n.lote_e_jogo_do_numero(numero)
    colunas, jogos = cat.gerar_lotes(np.array([lote - 1]))
    titulo = f"**Lote {lote:07d}**" + (f" · jogo nº {milhar(numero)} é o Jogo {jogo} deste lote" if jogo else "")
    st.markdown(titulo)
    st.markdown(html_bloco(colunas[0], jogos[0], destaque=jogo), unsafe_allow_html=True)
    st.caption(
        "Para conferir com o site e o banco (D1): as dezenas únicas e o SHA-256 abaixo são os valores de "
        f"`/api/lotes?numero={lote}`. ID do conjunto: **{id_conjunto}**."
    )
    st.code(
        "dezenas_unicas: " + ",".join(f"{d:02d}" for d in n.dezenas_unicas_do_lote(jogos[0]))
        + f"\nhash_sha256: {n.hash_do_lote(jogos[0])}",
        language=None,
    )


def mostrar_resultado(res: dict) -> None:
    cat = catalogo_de(res)

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Lotes no conjunto", milhar(cat.total_lotes), help="Cada lote tem 5 jogos aprovados.")
    c2.metric("Jogos por lote", n.JOGOS_POR_LOTE, help="Cada lote reúne 5 jogos do conjunto.")
    c3.metric("Jogos no conjunto", milhar(cat.total_jogos), help="Todos os lotes juntos, sem os jogos excluídos.")
    por_dezena = cat.jogos_por_dezena[1:]
    c4.metric(
        "Jogos por dezena",
        f"{milhar(int(por_dezena.min()))} a {milhar(int(por_dezena.max()))}",
        help="Quantos jogos do conjunto contêm cada dezena (menor e maior valor entre as 60 dezenas).",
    )
    c5.metric("ID do conjunto", res["id"], help="Identifica este conjunto: depende do segredo do servidor, do código do apostador e das âncoras.")
    st.caption(f"Código: `{res['codigo']}` · SHA-256 das âncoras: `{mf.ancoras_sha256(res['ancoras'])[:12]}` (para comparar com a carga do D1).")

    mostrar_regras_exclusao(cat)

    aba_bloco, aba_pesquisa, aba_arquivos = st.tabs(
        ["🔎 Ver os jogos de um lote", "🔍 Pesquisar por número", "⬇️ Baixar os jogos do conjunto"]
    )

    with aba_bloco:
        ultimo_inicio = cat.total_lotes - LOTES_NA_TELA + 1
        inicio = st.number_input(
            f"Lote inicial (1 a {milhar(ultimo_inicio)})",
            min_value=1,
            max_value=ultimo_inicio,
            value=1,
            step=LOTES_NA_TELA,
            key="numero_bloco",
            help=f"Mostra {LOTES_NA_TELA} lotes seguidos a partir deste. Apenas para consulta: não altera o conjunto nem a conferência.",
        )
        inicio = int(inicio)
        lotes_tela = np.arange(inicio - 1, inicio - 1 + LOTES_NA_TELA)
        colunas, jogos = cat.gerar_lotes(lotes_tela)
        st.markdown(
            f"**Lotes {inicio:07d} a {inicio + LOTES_NA_TELA - 1:07d}**: {LOTES_NA_TELA} lotes de {n.JOGOS_POR_LOTE} jogos"
        )
        st.caption(
            "Cada lote tem 5 jogos, todos diferentes entre si e do resto do conjunto. "
            "Cada jogo tem 6 dezenas em "
            "ordem crescente (menor à esquerda); passe o mouse sobre uma dezena para ver a coluna de origem (N1 a N30)."
        )
        for linha in range(0, LOTES_NA_TELA, COLUNAS_NA_TELA):
            for coluna_st, i in zip(st.columns(COLUNAS_NA_TELA), range(linha, linha + COLUNAS_NA_TELA)):
                with coluna_st:
                    st.markdown(f"**Lote {inicio + i:07d}**")
                    st.markdown(html_bloco(colunas[i], jogos[i]), unsafe_allow_html=True)

    with aba_pesquisa:
        mostrar_pesquisa(cat, res["id"])

    with aba_arquivos:
        st.write(
            f"O conjunto tem {milhar(cat.total_jogos)} jogos, divididos em **{cat.total_arquivos} arquivos CSV** de até "
            f"{milhar(n.LOTES_POR_ARQUIVO * n.JOGOS_POR_LOTE)} jogos (cabem em uma planilha do Excel). "
            "Colunas: Lote, Jogo e D1 a D6 (as 6 dezenas do jogo, em ordem crescente)."
        )
        formato = st.radio(
            "Como baixar",
            [f"ZIP com {n.ARQUIVOS_POR_ZIP} arquivos (recomendado)", "Um arquivo CSV"],
            horizontal=True,
            key="formato_download",
        )
        prefixo = f"senamatch_{res['codigo']}_{res['id']}"

        if formato == "Um arquivo CSV":

            def rotulo(num: int) -> str:
                ini, fim = cat.intervalo_do_arquivo(num)
                return f"Arquivo {num:02d} de {cat.total_arquivos} — lotes {milhar(ini + 1)} a {milhar(fim)}"

            numero = st.selectbox("Arquivo", range(1, cat.total_arquivos + 1), format_func=rotulo, key="arquivo_escolhido")
            chave = (res["id"], "csv", numero)
            nome = f"{prefixo}_parte{numero:02d}de{cat.total_arquivos}.csv"
            mime = "text/csv"
        else:

            def rotulo(num: int) -> str:
                arquivos = cat.arquivos_do_zip(num)
                return f"Pacote {num} de {cat.total_zips} — arquivos {arquivos[0]:02d} a {arquivos[-1]:02d}"

            numero = st.selectbox("Pacote", range(1, cat.total_zips + 1), format_func=rotulo, key="zip_escolhido")
            chave = (res["id"], "zip", numero)
            nome = f"{prefixo}_pacote{numero}de{cat.total_zips}.zip"
            mime = "application/zip"
            st.caption(
                f"Cada pacote leva cerca de 10 segundos para ser preparado. "
                f"Baixe os {cat.total_zips} pacotes para ter o conjunto completo."
            )

        if st.button("Preparar download", key="btn_preparar"):
            if formato == "Um arquivo CSV":
                with st.spinner("Gerando o arquivo..."):
                    dados = cat.gerar_csv(numero)
            else:
                barra = st.progress(0.0, text="Gerando o pacote...")
                dados = cat.gerar_zip(
                    numero,
                    prefixo,
                    lambda feitos, total: barra.progress(feitos / total, text=f"Arquivo {feitos} de {total} do pacote"),
                )
                barra.empty()
            st.session_state["arquivo"] = {"chave": chave, "dados": dados, "nome": nome, "mime": mime}
        pronto = st.session_state.get("arquivo")
        if pronto and pronto["chave"] == chave:
            st.download_button(
                f"⬇️ Baixar {pronto['nome']} ({len(pronto['dados']) / 1e6:.1f} MB)",
                data=pronto["dados"],
                file_name=pronto["nome"],
                mime=pronto["mime"],
                key="btn_download",
            )


@st.cache_data(show_spinner=False, max_entries=4)
def resumir_sorteios(ancoras: list[list[int]], semente: int, sorteios: list[tuple[int, ...]]) -> list[dict]:
    """Contagem por faixa e melhor resultado de cada sorteio (sem guardar a lista de jogos)."""
    cat = obter_catalogo(tuple(tuple(par) for par in ancoras), semente)
    return [cat.resumir_sorteio(sorteio) for sorteio in sorteios]


@st.cache_data(show_spinner=False, max_entries=8)
def detalhar_sorteio(ancoras: list[list[int]], semente: int, sorteio: tuple[int, ...]) -> dict:
    """Jogos premiados do conjunto inteiro (em cache: mexer nos filtros não refaz a conferência)."""
    return obter_catalogo(tuple(tuple(par) for par in ancoras), semente).conferir_sorteio(sorteio)


@st.cache_data(show_spinner="Conferindo os lotes escolhidos...", max_entries=2)
def detalhar_lotes(ancoras: list[list[int]], semente: int, lotes: np.ndarray, sorteios: list[tuple[int, ...]]) -> list[dict]:
    cat = obter_catalogo(tuple(tuple(par) for par in ancoras), semente)
    return n.conferir_lotes(ancoras, semente, lotes, sorteios, catalogo=cat)


def tabela_premiados(r: dict) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Faixa": [FAIXAS[int(a)] for a in r["acertos"]],
            "Acertos": r["acertos"],
            "Lote": r["blocos"],
            "Jogo": r["jogos"],
            **{f"D{c + 1}": r["dezenas"][:, c] for c in range(6)},
        }
    )


def csv_bytes(tabela: pd.DataFrame, indice: bool = False) -> bytes:
    return tabela.to_csv(sep=";", index=indice).encode("utf-8-sig")


def limpar_filtros() -> None:
    st.session_state.update(FILTROS_PADRAO)


def escolher_filtros(total_lotes: int) -> dict:
    """Filtros únicos da lista de jogos premiados, valem para todos os sorteios mostrados."""
    for chave, valor in FILTROS_PADRAO.items():
        st.session_state.setdefault(chave, valor)
    st.markdown("**🔍 Filtrar jogos premiados**")
    col_faixas, col_lotes, col_jogo, col_limpar = st.columns([2.2, 1.6, 1, 1], vertical_alignment="bottom")
    faixas = col_faixas.multiselect(
        "Faixas", options=list(FAIXAS), format_func=lambda acertos: FAIXAS[acertos], key="filtro_faixas"
    )
    texto_lotes = col_lotes.text_input(
        "Lotes (opcional)",
        placeholder="Ex.: 25, 100-200",
        key="filtro_lotes",
        help="Um lote, vários separados por vírgula ou faixas como 100-200.",
    )
    jogo = col_jogo.selectbox("Jogo", ["Todos", *range(1, n.JOGOS_POR_LOTE + 1)], key="filtro_jogo")
    col_limpar.button("Limpar filtros", key="btn_limpar_filtros", on_click=limpar_filtros, width="stretch")
    lotes, erros = n.interpretar_lotes(texto_lotes, total_lotes)
    for erro in erros:
        st.error(f"Filtro de lotes ignorado: {erro}")
    filtro = {
        "faixas": tuple(faixas),
        "lotes": lotes,
        "jogos": None if jogo == "Todos" else (int(jogo),),
    }
    filtro["ativo"] = set(faixas) != set(FAIXAS) or lotes is not None or filtro["jogos"] is not None
    st.caption("Os filtros valem para a lista exibida, o ranking e o CSV filtrado; o CSV completo continua disponível.")
    return filtro


def mostrar_detalhes(indice: int, rotulo: str, sorteio: tuple[int, ...], r: dict, filtro: dict, escopo: str) -> None:
    st.subheader(f"{rotulo} — {' '.join(f'{d:02d}' for d in sorteio)}")
    total_sorteio = len(r["acertos"])
    if not total_sorteio:
        st.write(f"Sem jogos premiados. Melhor resultado {escopo}: {r['melhor']} acerto(s).")
        return

    filtrados = n.filtrar_premiados(r, faixas=filtro["faixas"], lotes=filtro["lotes"], jogos=filtro["jogos"])
    total_filtrado = len(filtrados["acertos"])
    nome = n.nome_de_arquivo(rotulo)
    aba_jogos, aba_ranking = st.tabs(["🎯 Jogos premiados", "🏅 Ranking de lotes"])

    with aba_jogos:
        if not total_filtrado:
            st.info("Nenhum jogo premiado corresponde aos filtros selecionados.")
        exibir = min(total_filtrado, MAX_JOGOS_EXIBIDOS)
        if exibir:
            st.caption("Dezenas acertadas em destaque (bolinha cheia com brilho); as demais ficam apagadas.")
            st.markdown(
                "".join(
                    html_jogo_conferido(
                        int(filtrados["blocos"][k]), int(filtrados["jogos"][k]), filtrados["dezenas"][k], sorteio
                    )
                    for k in range(exibir)
                ),
                unsafe_allow_html=True,
            )
        if total_filtrado > exibir:
            st.caption(f"Mostrando os {exibir} melhores de {milhar(total_filtrado)} jogos que correspondem aos filtros.")
        st.download_button(
            f"⬇️ Baixar os {milhar(total_sorteio)} jogos premiados (CSV)",
            data=csv_bytes(tabela_premiados(r)),
            file_name=f"premiados_{nome}.csv",
            mime="text/csv",
            key=f"btn_premiados_{indice}",
        )
        if total_filtrado and filtro["ativo"]:
            st.download_button(
                f"⬇️ Baixar os {milhar(total_filtrado)} jogos filtrados (CSV)",
                data=csv_bytes(tabela_premiados(filtrados)),
                file_name=f"premiados_filtrados_{nome}.csv",
                mime="text/csv",
                key=f"btn_premiados_filtrados_{indice}",
            )

    with aba_ranking:
        ranking = n.ranking_por_lote(filtrados)
        if not len(ranking["lote"]):
            st.info("Nenhum lote premiado corresponde aos filtros selecionados.")
        else:
            tabela = pd.DataFrame(
                {
                    "Lote": ranking["lote"],
                    FAIXAS[6]: ranking["sena"],
                    FAIXAS[5]: ranking["quina"],
                    FAIXAS[4]: ranking["quadra"],
                    "Melhor resultado": ranking["melhor"],
                }
            )
            st.caption(
                f"{milhar(len(tabela))} lote(s) com jogos premiados, do que mais pontuou ao que menos "
                f"(Sena, depois Quina, depois Quadra). Mostrando os {min(len(tabela), MAX_RANKING)} primeiros."
            )
            st.dataframe(
                tabela.head(MAX_RANKING),
                hide_index=True,
                height=min(35 * min(len(tabela), MAX_RANKING) + 38, 420),
                column_config={"Lote": st.column_config.NumberColumn(format="%07d")},
            )
            st.download_button(
                f"⬇️ Baixar o ranking dos {milhar(len(tabela))} lotes (CSV)",
                data=csv_bytes(tabela),
                file_name=f"ranking_lotes_{nome}.csv",
                mime="text/csv",
                key=f"btn_ranking_{indice}",
            )


def buscar_concursos_caixa() -> None:
    """Preenche a caixa de sorteios com os últimos concursos da Caixa e guarda os prêmios por ganhador."""
    col_qtd, col_botao, _ = st.columns([1, 1.4, 3], vertical_alignment="bottom")
    quantidade = col_qtd.number_input(
        "Últimos concursos", min_value=1, max_value=caixa.MAX_CONCURSOS, value=5, step=1, key="qtd_caixa"
    )
    if not col_botao.button(
        "📥 Buscar da Caixa",
        key="btn_caixa",
        help="Consulta os resultados oficiais da Mega-Sena e preenche a caixa abaixo (substitui o texto atual). Depois, clique em Conferir.",
    ):
        return
    with st.spinner("Consultando a Caixa..."):
        concursos, falhas = caixa.buscar_ultimos(int(quantidade))
    if not concursos:
        st.error("Não foi possível consultar a Caixa agora. Digite os sorteios manualmente.")
        st.caption("Detalhe técnico: " + "; ".join(caixa.diagnosticar()))
        return
    linhas, premios = [], {}
    for c in reversed(concursos):
        rotulo = f"Concurso {c['numero']}" + (f" ({c['data']})" if c["data"] else "")
        linhas.append(f"{rotulo}: {' '.join(f'{d:02d}' for d in c['dezenas'])}")
        premios[rotulo] = c["premios"]
    st.session_state["texto_sorteios"] = "\n".join(linhas)
    st.session_state["premios_caixa"] = premios
    st.session_state.pop("texto_conferido", None)
    if falhas:
        st.warning(f"{falhas} concurso(s) não puderam ser lidos e ficaram de fora.")


def escolher_lotes(total_lotes: int) -> tuple[np.ndarray | None, bool]:
    """Escopo da conferência: (lotes 0-based ou None para o conjunto inteiro, se já pode conferir)."""
    escopo = st.radio(
        "O que conferir",
        ["Conjunto inteiro", "Só os lotes que eu joguei"],
        horizontal=True,
        key="escopo_conferencia",
    )
    if escopo == "Conjunto inteiro":
        return None, True
    texto = st.text_input(
        "Lotes que você jogou",
        placeholder="Ex.: 25, 100-200, 1.000",
        key="lotes_jogados",
        help=f"Lotes avulsos separados por vírgula e faixas como 100-200 (até {milhar(n.MAX_LOTES_SELECIONADOS)} lotes).",
    )
    lotes, erros = n.interpretar_lotes(texto, total_lotes)
    for erro in erros:
        st.error(erro)
    if lotes is None:
        if not erros:
            st.info("Informe os lotes que você jogou para conferi-los.")
        return None, False
    st.caption(f"{milhar(len(lotes))} lote(s) selecionado(s), {milhar(len(lotes) * n.JOGOS_POR_LOTE)} jogos.")
    return lotes, True


def mostrar_conferidor(res: dict) -> None:
    st.divider()
    st.header("✅ Conferidor de Resultados")
    st.caption(
        "Digite os sorteios da Sena, um por linha (6 dezenas, separadas por espaço, vírgula ou hífen), "
        "ou busque os últimos concursos da Caixa. Opcionalmente, identifique o concurso antes de dois-pontos, "
        "ex.: Concurso 2800: 04 11 25 38 47 59. Clique em **Conferir** (ou use Ctrl+Enter) para ver o resultado. "
        "A conferência considera **o conjunto inteiro**, "
        "independentemente do lote que você estiver visualizando, ou só os lotes que você jogou. "
        f"Limite: {MAX_SORTEIOS} sorteios por vez."
    )
    cat = catalogo_de(res)
    lotes, pronto = escolher_lotes(cat.total_lotes)
    buscar_concursos_caixa()
    with st.form("form_sorteios", border=False):
        texto = st.text_area(
            "Resultados dos sorteios",
            height=140,
            placeholder="Concurso 2800: 04 11 25 38 47 59\n05 17 23 31 42 60",
            key="texto_sorteios",
        )
        if st.form_submit_button("✅ Conferir", type="primary", key="btn_conferir"):
            st.session_state["texto_conferido"] = texto
    texto_conferido = st.session_state.get("texto_conferido")
    if texto_conferido is None:
        st.info("Preencha os sorteios e clique em **Conferir** para ver o resultado.")
        return
    sorteios, erros = n.interpretar_sorteios(texto_conferido)
    for erro in erros:
        st.error(erro)
    if not sorteios:
        if not erros:
            st.info("Aguardando o resultado dos sorteios.")
        return
    if texto != texto_conferido:
        st.caption("⚠️ O texto foi alterado desde a última conferência; clique em **Conferir** para atualizar.")
    sorteios, repetidos = n.rotulos_unicos(sorteios)
    if repetidos:
        st.warning(f"Rótulos repetidos ({', '.join(repetidos)}): numerei os repetidos para diferenciá-los.")
    if len(sorteios) > MAX_SORTEIOS:
        st.warning(f"Foram informados {len(sorteios)} sorteios; conferindo apenas os {MAX_SORTEIOS} primeiros.")
        sorteios = sorteios[:MAX_SORTEIOS]
    st.caption(f"{len(sorteios)} sorteio(s) válido(s).")
    if not pronto:
        return

    ancoras, semente = res["ancoras"], res["semente"]
    dezenas = [s for _, s in sorteios]
    resumos = resumir_sorteios(ancoras, semente, dezenas)
    if lotes is None:
        detalhes_lotes = None
        contagens = [r["contagem"] for r in resumos]
        melhores = [r["melhor"] for r in resumos]
        jogos_conferidos, escopo = cat.total_jogos, "do conjunto"
    else:
        detalhes_lotes = detalhar_lotes(ancoras, semente, lotes, dezenas)
        contagens = [d["contagem"] for d in detalhes_lotes]
        melhores = [d["melhor"] for d in detalhes_lotes]
        jogos_conferidos, escopo = len(lotes) * n.JOGOS_POR_LOTE, "dos lotes escolhidos"
    totais = [sum(c.values()) for c in contagens]
    total = sum(totais)

    if total:
        st.success(f"🎉 {milhar(total)} jogo(s) premiado(s) em {len(sorteios)} sorteio(s) conferido(s)!")
    else:
        st.warning(f"Nenhum jogo premiado (Quadra ou mais) em {len(sorteios)} sorteio(s) conferido(s).")

    avisar_sorteios_excluidos(sorteios)

    colunas_resumo = st.columns(4)
    for coluna, faixa in zip(colunas_resumo, FAIXAS):
        coluna.metric(FAIXAS[faixa], milhar(sum(c[faixa] for c in contagens)))
    if total and len(sorteios) > 1:
        melhor_i = max(range(len(sorteios)), key=lambda i: (contagens[i][6], contagens[i][5], contagens[i][4]))
        colunas_resumo[3].metric(
            "Melhor sorteio", sorteios[melhor_i][0], help="O sorteio com mais Senas, depois Quinas, depois Quadras."
        )

    retornos = mostrar_retorno_financeiro(sorteios, contagens, jogos_conferidos)

    tabela_resumo = pd.DataFrame(
        [
            {
                "Sorteio": rotulo,
                "Dezenas": " ".join(f"{d:02d}" for d in sorteio),
                **{FAIXAS[k]: contagens[i][k] for k in FAIXAS},
                "Melhor resultado": f"{melhores[i]} acertos",
                "Pares na mesma coluna": resumos[i]["cobertura"]["duplos"],
                **(
                    {"Prêmio": reais(retornos[i]["premio"]), "Saldo": reais(retornos[i]["saldo"])}
                    if retornos[i]
                    else ({"Prêmio": "—", "Saldo": "—"} if any(retornos) else {})
                ),
            }
            for i, (rotulo, sorteio) in enumerate(sorteios)
        ]
    ).set_index("Sorteio")
    if len(sorteios) <= MAX_DETALHES:
        st.table(tabela_resumo)
    else:
        st.dataframe(tabela_resumo, height=min(35 * len(sorteios) + 38, 420))
        st.download_button(
            "⬇️ Baixar o resumo dos sorteios (CSV)",
            data=csv_bytes(tabela_resumo, indice=True),
            file_name="resumo_sorteios.csv",
            mime="text/csv",
            key="btn_resumo",
        )
    st.caption(
        "**Pares na mesma coluna:** duas dezenas sorteadas na mesma coluna nunca aparecem juntas em um jogo. "
        "No conjunto completo (antes da exclusão), 0 pares garantem uma Sena e cada par reduz em 1 o melhor resultado "
        "possível (6 − pares). No catálogo, o jogo premiado pode ter sido excluído; as colunas de faixas e o "
        "melhor resultado já consideram só os jogos do catálogo."
    )

    if total and len(sorteios) > 1:
        with st.expander("📊 Gráfico por sorteio", expanded=True):
            faixa = st.radio(
                "Faixa do gráfico",
                list(FAIXAS)[::-1],
                index=1,
                format_func=lambda acertos: FAIXAS[acertos],
                horizontal=True,
                key="faixa_grafico",
            )
            st.bar_chart(
                pd.DataFrame({FAIXAS[faixa]: [c[faixa] for c in contagens]}, index=[r for r, _ in sorteios]),
                sort=False,
            )

    com_premio = [i for i, t in enumerate(totais) if t]
    if not com_premio:
        if len(sorteios) <= MAX_DETALHES:
            for i, (rotulo, sorteio) in enumerate(sorteios):
                st.write(f"**{rotulo}** — sem jogos premiados. Melhor resultado {escopo}: {melhores[i]} acerto(s).")
        return

    def detalhe_de(i: int) -> dict:
        return detalhar_sorteio(ancoras, semente, sorteios[i][1]) if lotes is None else detalhes_lotes[i]

    filtro = escolher_filtros(cat.total_lotes)
    if len(sorteios) <= MAX_DETALHES:
        for i, (rotulo, sorteio) in enumerate(sorteios):
            mostrar_detalhes(i, rotulo, sorteio, detalhe_de(i), filtro, escopo)
        return

    st.caption(f"Com mais de {MAX_DETALHES} sorteios, os jogos premiados são mostrados um sorteio por vez.")
    escolhido = st.selectbox(
        "Ver os jogos premiados de",
        com_premio,
        format_func=lambda i: f"{sorteios[i][0]} — {' '.join(f'{d:02d}' for d in sorteios[i][1])} ({milhar(totais[i])} jogos)",
        key="sorteio_detalhe",
    )
    mostrar_detalhes(escolhido, sorteios[escolhido][0], sorteios[escolhido][1], detalhe_de(escolhido), filtro, escopo)


def mostrar_retorno_financeiro(
    sorteios: list[tuple[str, tuple[int, ...]]], contagens: list[dict], jogos: int
) -> list[dict | None]:
    """Prêmio, investimento e saldo por sorteio (None onde não há valores de prêmio) e o total geral."""
    with st.expander("💰 Retorno financeiro (opcional)"):
        valor_aposta = st.number_input(
            "Valor de cada jogo (R$)", min_value=0.0, value=VALOR_APOSTA_PADRAO, step=0.5, format="%.2f", key="valor_aposta"
        )
        st.caption(
            "Os concursos buscados da Caixa já trazem o prêmio por ganhador. Para os sorteios digitados à mão, "
            "informe abaixo os valores (deixe 0 para ignorar)."
        )
        col6, col5, col4 = st.columns(3)
        manuais = {
            faixa: coluna.number_input(
                f"{FAIXAS[faixa]} (R$ por ganhador)", min_value=0.0, value=0.0, step=100.0, format="%.2f", key=f"premio_{faixa}"
            )
            for faixa, coluna in zip(FAIXAS, (col6, col5, col4))
        }
        da_caixa = st.session_state.get("premios_caixa", {})
        retornos: list[dict | None] = []
        for (rotulo, _), contagem in zip(sorteios, contagens):
            premios = da_caixa.get(rotulo) or (manuais if any(manuais.values()) else None)
            retornos.append(n.calcular_retorno(contagem, premios, jogos, valor_aposta) if premios else None)
        validos = [r for r in retornos if r]
        if not validos:
            return retornos
        premio = sum(r["premio"] for r in validos)
        investido = sum(r["investido"] for r in validos)
        saldo = premio - investido
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Prêmio total", reais(premio))
        c2.metric("Investido", reais(investido), help=f"{milhar(jogos)} jogo(s) por sorteio.")
        c3.metric("Saldo", reais(saldo))
        c4.metric("Retorno", f"{saldo / investido * 100:+.1f}%" if investido else "—")
        st.caption(
            f"Considera {len(validos)} de {len(sorteios)} sorteio(s) com prêmios conhecidos. Valores por ganhador: "
            "se o concurso acumulou (sem ganhador da Sena), a faixa vem zerada e o rateio real mudaria com os seus jogos. "
            "No conjunto inteiro o investimento é enorme; o retorno faz mais sentido conferindo só os lotes que você jogou."
        )
    return retornos


# ----------------------------------------------------------------------
# Interface
# ----------------------------------------------------------------------
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logo.png")
st.set_page_config(
    page_title="SenaMatch",
    page_icon=LOGO if os.path.exists(LOGO) else "🎯",
    layout="wide",
)

# Streamlit renderiza no body; os navegadores costumam ignorar estas tags fora do <head>,
# então o nome/ícone do atalho depende principalmente de page_title e page_icon acima.
st.markdown(
    """
    <meta name="mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-title" content="SenaMatch">
    <link rel="icon" href="app/static/logo.png">
    """,
    unsafe_allow_html=True,
)

segredo, segredo_seguro = obter_segredo()

with st.sidebar:
    st.title("Identificação")
    codigo_apostador = st.text_input("Código do Apostador Base", value="593775", key="codigo_apostador")
    if not segredo_seguro:
        st.warning(
            "Modo de desenvolvimento (SENAMATCH_DEV=1): defina SENAMATCH_SECRET para que os conjuntos "
            "sejam exclusivos e não reproduzíveis por terceiros."
        )

st.title("🎯 SenaMatch - Simulador de Lotes")
st.write(
    "Gerador exclusivo de jogos da Sena para o apostador base, a partir de 30 colunas "
    "com 2 dezenas âncora cada."
)
with st.expander("ℹ️ Como funciona: jogo, lote e conjunto", expanded=True):
    st.markdown(
        "- **Jogo:** 6 dezenas, uma de cada uma de 6 colunas diferentes, exibidas em ordem crescente "
        "(menor à esquerda), como o resultado do sorteio.\n"
        f"- **Lote:** **{n.JOGOS_POR_LOTE} jogos**. É a unidade que você consulta e joga.\n"
        "- **Conjunto:** todos os lotes do apostador, sem nenhum jogo repetido. Os jogos que se enquadram nas "
        f"regras de exclusão (ver abaixo, regras {n.REGRAS_VERSAO}) ficam de fora e os lotes são formados só com os "
        "jogos aprovados. É o que você gera, baixa e confere.\n"
        "- O **código do apostador** e as **âncoras** definem a ordem dos lotes e dos jogos: "
        "mesmo código e mesmas âncoras sempre geram o mesmo conjunto."
    )
    st.caption(
        f"Bastidores: cada escolha de 6 colunas entre as 30 é um bloco de {n.JOGOS_POR_BLOCO} jogos. "
        f"Os blocos são agrupados de 5 em 5 ({n.JOGOS_POR_BLOCO * 5} jogos por grupo) e cada grupo é redistribuído "
        f"em {n.LOTES_POR_GRUPO} lotes de {n.JOGOS_POR_LOTE} jogos: o 1º jogo do lote vem do próprio grupo "
        "e cada um dos outros 4 é herdado de um grupo diferente, por um deslocamento fixo."
    )

st.subheader("Configuração das Âncoras (30 Colunas / 2 Dezenas por Coluna)")
st.caption(
    "As 60 dezenas (01 a 60) devem ser todas diferentes, em qualquer ordem. Cada jogo usa 6 colunas, "
    "com 1 dezena de cada uma. "
    "Edite as células da tabela para definir as âncoras: use **Limpar** para começar do zero e "
    "preencher as 60 dezenas. Com as 60 dezenas válidas, **Definir como padrão** as guarda como o padrão do app; "
    "ao recarregar a página, a tabela volta ao padrão atual."
)

if "versao_ancoras" not in st.session_state:
    st.session_state["versao_ancoras"] = 0
    st.session_state["ancoras_vazias"] = False


def limpar_ancoras() -> None:
    """Descarta as edições e recarrega a tabela vazia, para o usuário preencher as 60 dezenas."""
    st.session_state["ancoras_vazias"] = True
    st.session_state["versao_ancoras"] += 1


ancoras_padrao = n.carregar_ancoras_padrao()
padrao_personalizado = ancoras_padrao != n.PADRAO_ANCORAS
base = ancoras_padrao if not st.session_state["ancoras_vazias"] else [[None, None]] * n.NUM_COLUNAS
if aviso := st.session_state.pop("aviso_padrao", None):
    st.success(aviso)
padrao = pd.DataFrame(
    base,
    index=[f"N{c + 1}" for c in range(n.NUM_COLUNAS)],
    columns=["Dezena 1", "Dezena 2"],
).T.astype("Int64")
editado = st.data_editor(
    padrao,
    num_rows="fixed",
    width="stretch",
    column_config={
        f"N{c + 1}": st.column_config.NumberColumn(
            f"N{c + 1}", min_value=n.DEZENA_MIN, max_value=n.DEZENA_MAX, step=1, format="%02d", width=62
        )
        for c in range(n.NUM_COLUNAS)
    },
    key=f"ancoras_{st.session_state['versao_ancoras']}",
)

colunas_cfg = [
    [None if pd.isna(editado.iloc[j, c]) else int(editado.iloc[j, c]) for j in range(n.DEZENAS_POR_COLUNA)]
    for c in range(n.NUM_COLUNAS)
]
problemas = n.validar_ancoras(colunas_cfg)
preenchidas = sum(d is not None for col in colunas_cfg for d in col)
if preenchidas < n.NUM_COLUNAS * n.DEZENAS_POR_COLUNA:
    st.caption(f"Dezenas preenchidas: {preenchidas} de {n.NUM_COLUNAS * n.DEZENAS_POR_COLUNA}.")
for problema in problemas:
    st.error(problema)

botao_definir, botao_limpar, botao_original = st.columns([1, 1, 1.6])
botao_limpar.button("Limpar", key="btn_limpar", on_click=limpar_ancoras, width="stretch")
if botao_definir.button(
    "Definir como padrão",
    key="btn_definir_padrao",
    disabled=bool(problemas),
    width="stretch",
    help="Guarda as âncoras da tabela como o padrão do app (vale para todos os usuários).",
):
    try:
        n.salvar_ancoras_padrao(colunas_cfg)
    except OSError:
        st.error("Não foi possível gravar o padrão no servidor.")
    else:
        st.session_state["ancoras_vazias"] = False
        st.session_state["versao_ancoras"] += 1
        st.session_state["aviso_padrao"] = "✅ Âncoras definidas como o novo padrão."
        st.rerun()
if padrao_personalizado and botao_original.button(
    "Voltar ao padrão do cliente", key="btn_padrao_original", width="stretch"
):
    try:
        n.remover_ancoras_padrao()
    except OSError:
        st.error("Não foi possível remover o padrão personalizado.")
    else:
        st.session_state["ancoras_vazias"] = False
        st.session_state["versao_ancoras"] += 1
        st.session_state["aviso_padrao"] = "✅ Padrão do cliente restaurado."
        st.rerun()

st.divider()

if st.button(
    "🚀 Gerar o Conjunto",
    type="primary",
    key="btn_gerar",
    disabled=bool(problemas),
):
    codigo = codigo_apostador.strip()
    if not codigo:
        st.error("Informe o Código do Apostador Base na barra lateral.")
    else:
        semente = n.criar_semente(segredo, codigo, colunas_cfg)
        # Guarda só a configuração: os jogos são gerados sob demanda a partir dela
        st.session_state["resultado"] = {
            "codigo": codigo,
            "ancoras": [list(c) for c in colunas_cfg],
            "semente": semente,
            "id": n.criar_id_lote(semente),
        }
        st.session_state.pop("arquivo", None)
        with st.spinner("Formando os lotes só com jogos aprovados. Leva cerca de 20 a 40 segundos..."):
            divergente = motivo_da_divergencia(st.session_state["resultado"]) is not None
            if not divergente:
                cat = catalogo_de(st.session_state["resultado"])
        if not divergente:
            st.success(
                f"✅ Conjunto gerado para o apostador {codigo}: {milhar(cat.total_lotes)} lotes, "
                f"{milhar(cat.total_jogos)} jogos. Use as abas abaixo para ver um lote ou baixar os jogos."
            )

resultado = st.session_state.get("resultado")
if resultado:
    if resultado["codigo"] != codigo_apostador.strip() or resultado["ancoras"] != colunas_cfg:
        st.info("As âncoras ou o código foram alterados. Clique em gerar para criar o novo conjunto.")
    if not id_divergente(resultado):
        mostrar_resultado(resultado)
        mostrar_conferidor(resultado)

st.divider()
with st.expander("🧪 Catálogo filtrado experimental", expanded=False):
    st.warning(
        "Somente para testes: não use estes jogos para venda ou entrega. "
        "O catálogo tem numeração própria e usa um segredo fictício."
    )
    st.caption(
        "Exclui jogos com cinco ou mais dezenas da mesma paridade, quatro ou mais consecutivas "
        "ou uma progressão aritmética. A filtragem não aumenta a chance de uma combinação."
    )
    texto_experimental = st.text_area(
        "Âncoras para o experimento",
        key="ancoras_experimentais",
        placeholder="N1: 07, 12; N2: 11, 27; ... até N30",
        help="Cole os 30 pares na ordem N1 a N30, separados por ponto e vírgula ou por linha.",
    )
    if st.session_state.get("experimental_texto") != texto_experimental:
        st.session_state.pop("catalogo_experimental", None)
        st.session_state.pop("experimental_texto", None)

    if st.button("Gerar catálogo experimental", key="gerar_experimental"):
        st.session_state.pop("catalogo_experimental", None)
        st.session_state.pop("experimental_texto", None)
        try:
            ancoras_teste = cf.interpretar_ancoras(texto_experimental)
            semente_teste = n.criar_semente("segredo-ficticio-experimental", "experimento", ancoras_teste)
            with st.spinner("Filtrando os jogos e organizando lotes. Isso pode levar alguns minutos..."):
                catalogo = cf.criar_catalogo(ancoras_teste, semente_teste)
        except ValueError as erro:
            st.error(f"Não foi possível gerar o catálogo experimental: {erro}")
        else:
            st.session_state["catalogo_experimental"] = catalogo
            st.session_state["experimental_texto"] = texto_experimental
            st.session_state.pop("numero_lote_experimental", None)

    catalogo = st.session_state.get("catalogo_experimental")
    if catalogo is not None:
        aprovados = len(catalogo.indice)
        st.write(
            f"Catálogo original: **{milhar(n.TOTAL_JOGOS)} jogos** · "
            f"Excluídos: **{milhar(n.TOTAL_JOGOS - aprovados)}** · "
            f"Aprovados: **{milhar(aprovados)}** · "
            f"Lotes experimentais: **{milhar(catalogo.total_lotes)}**"
        )
        st.caption("A numeração experimental não corresponde à do catálogo original.")
        if catalogo.total_lotes:
            numero = st.number_input(
                "Número do lote experimental",
                min_value=1,
                max_value=catalogo.total_lotes,
                value=1,
                step=1,
                key="numero_lote_experimental",
            )
            jogos_experimentais = catalogo.gerar_lotes(np.array([numero - 1]))[0]
            tabela = pd.DataFrame(
                jogos_experimentais,
                index=[f"Jogo {i}" for i in range(1, n.JOGOS_POR_LOTE + 1)],
                columns=[f"D{i}" for i in range(1, 7)],
            )
            st.dataframe(tabela, width="stretch")
        else:
            st.info("Nenhum lote completo foi encontrado com essas âncoras.")
        if st.button("Liberar catálogo experimental da memória", key="limpar_experimental"):
            st.session_state.pop("catalogo_experimental", None)
            st.session_state.pop("experimental_texto", None)
            st.rerun()