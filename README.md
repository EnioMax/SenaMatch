# SenaMatch

O repositório tem duas partes: o programa que gera os jogos e o site que vende os lotes.

| Pasta | O que é | Tecnologia | Como rodar |
|---|---|---|---|
| [`streamlit/`](streamlit) | **Programa**: gerador e conferidor de jogos (núcleo de cálculo, integração com a Caixa, interface) | Python, NumPy, Streamlit | `cd streamlit && SENAMATCH_SECRET=... streamlit run app.py` |
| [`site/`](site) | **Site**: landing de captação, página do lote e painel do gestor (protótipo) | HTML, JS, Tailwind (CDN) | `npx wrangler pages dev` (com a função de leads) ou `python3 -m http.server -d site` (só páginas) |
| [`functions/`](functions) | **Função de leads** (`POST /api/leads`): grava o lead como cartão no Trello | Cloudflare Pages Functions | `npm test` |
| [`tools/`](tools) | Gerador dos lotes de demonstração do site e exportador do catálogo v5 para o D1 | Python (usa `streamlit/nucleo.py`) | `streamlit/.venv/bin/python tools/gerar_lotes_demo.py` e `tools/exportar_lotes_d1.py` (ver [Exportação do catálogo v5 para D1](#exportação-do-catálogo-v5-para-d1)) |
| [`docs/`](docs) | Regras de negócio e checklist de desenvolvimento | Markdown | |

## Programa (`streamlit/`)

- Variáveis de ambiente: `SENAMATCH_SECRET` (obrigatória; também aceita `st.secrets`) e `SENAMATCH_DEV=1` (só desenvolvimento, usa um segredo fictício).
- `SENAMATCH_ID_CATALOGO` (recomendada em produção, também aceita `st.secrets`): ID do catálogo carregado no D1 (hoje `F00C-3C48`). Se o ID do conjunto gerado for outro, o app recusa mostrar lotes e jogos e explica o motivo, em vez de exibir lotes que não existem no site.
- Testes: `cd streamlit && python3 test_nucleo.py` (ou `pytest`).
- O CI em `.github/workflows/ci.yml` roda o Ruff e o `pytest` desta pasta (incluindo o teste do exportador de `tools/`) e, em outro job, `npm test` (funções em `functions/`).

## Site (`site/`)

- O lote é de **5 jogos**, como no programa. A página do lote (`/meu-lote`) e o painel leem [`site/data/lotes_demo.js`](site/data/lotes_demo.js), gerado pelo núcleo com um **segredo fictício**: são jogos de demonstração, não os da venda. Regere com `tools/gerar_lotes_demo.py`.
- O painel do gestor guarda dados no `localStorage` do navegador, sem autenticação: não use com dados reais.
- Os resultados da página do lote são **oficiais**, vindos da API da Caixa por `/api/sorteios` (com cache de 10 min). O painel ainda usa concursos fictícios.
- O **Conferidor no catálogo** (aba Conferidor de `meu-lote.html`) usa `GET /api/conferir?concurso=N` ou `?dezenas=01,02,03,04,05,06` ([`functions/api/conferir.js`](functions/api/conferir.js)): lê a tabela `lotes` do D1 (binding `DB`) em faixas de número, conta quadras, quinas e senas jogo a jogo e devolve só contagens e uma amostra de números de lotes, nunca os jogos. Sem o D1 responde 503. O resultado fica em cache por 5 min.

### Exportação do catálogo v5 para D1

O exportador [`tools/exportar_lotes_d1.py`](tools/exportar_lotes_d1.py) usa `streamlit/nucleo.py` (`Catalogo`) e as mesmas regras v5 do app. O catálogo completo tem **4.176.479 lotes** (20.882.395 jogos; 3 jogos aprovados ficam fora dos lotes), com o código global `593775`. O SQL preserva a estrutura de [`schema.sql`](schema.sql) e de `functions/api/lotes.js`.

1. Informe o segredo sem deixá-lo no histórico do shell: `read -rs SENAMATCH_SECRET && export SENAMATCH_SECRET`.
2. Exporte: `streamlit/.venv/bin/python tools/exportar_lotes_d1.py --codigo 593775`. O padrão é o catálogo inteiro (`--quantidade 0`); um número positivo gera uma carga **parcial**, só para testes.
3. A saída são `lotes_carga_001.sql` a `lotes_carga_017.sql` e `lotes_carga_manifesto.json` (identificador do catálogo, totais e SHA-256 de cada arquivo; sem jogos nem segredo). Os `.sql` e o manifesto são ignorados pelo Git. Os SQL contêm todos os jogos do produto: não os versione e guarde-os fora do repositório depois da carga.
4. Se já houver saída anterior, o exportador **recusa** continuar. Apague os arquivos ou use `--sobrescrever`. Assim o laço de importação nunca pega um SQL velho.
5. Importe um arquivo por vez: `for f in lotes_carga_*.sql; do npx wrangler d1 execute senamatch-db --remote --yes --file "$f" || break; done`. Cada importação deixa o D1 indisponível por alguns instantes e, se falhar por rede ou token, pode ser repetida (o `INSERT OR REPLACE` é idempotente).

**Só antes das vendas.** O SQL usa `INSERT OR REPLACE` com `status = 'disponivel'`. Depois que houver lotes vendidos, repetir a carga completa os devolveria a `disponivel`. Com vendas em andamento, mude o status só com `UPDATE` ou use `INSERT OR IGNORE`.

**Verificação após a carga** (resultado esperado: 4.176.479 lotes, todos `disponivel`, IDs de 1 a 4.176.479):

```sh
npx wrangler d1 execute senamatch-db --remote --command "SELECT status, COUNT(*) AS total, MIN(numero) AS menor, MAX(numero) AS maior FROM lotes GROUP BY status"
```

O código, as âncoras e o segredo definem a numeração: com outros valores, o catálogo seria outro, sem erro algum. O identificador do catálogo esperado para o código `593775` e as âncoras atuais é **`F00C-3C48`** (aparece no `id_catalogo` do manifesto, no "ID do conjunto" do app e no nome dos ZIPs). Confira-o antes de importar. O `ancoras_padrao.json` não é versionado: faça cópia segura dele junto com o segredo.

Os pacotes ZIP do catálogo ficam no bucket privado `senamatch-pacotes` do Cloudflare R2; nomes, tamanhos e SHA-256 em [`docs/PACOTES_R2.md`](docs/PACOTES_R2.md).

### Exclusão de jogos e catálogo de venda (regras v5)

São excluídos jogos com as 6 dezenas pares, as 6 ímpares, 4 ou mais dezenas consecutivas, ou mais de 3 dezenas em qualquer faixa de dezena (01–10, 11–20, 21–30, 31–40, 41–50 ou 51–60). Também são excluídos os jogos cuja **soma das 6 dezenas** fique fora de **150 a 216** (limites incluídos). O núcleo ([`streamlit/nucleo.py`](streamlit/nucleo.py)) mantém o conjunto completo (`gerar_lotes`) e forma o **catálogo de venda** (`criar_catalogo` → `Catalogo`): os jogos aprovados, na ordem do conjunto completo, agrupados de 5 em 5, com numeração própria. Com as âncoras do cliente são 17.119.202 jogos excluídos, 20.882.398 aprovados e **4.176.479 lotes** (22 arquivos CSV, 5 ZIPs); os últimos 3 jogos aprovados ficam sem lote. As contagens por motivo podem se sobrepor. O catálogo guarda só 1 bit por jogo (~5 MB).

- O app (tela de lotes, arquivos CSV/ZIP, conferidor e simulador) usa o catálogo. O painel **Jogos excluídos do catálogo** mostra os totais por regra.
- Como os jogos excluídos saem, as dezenas deixam de aparecer exatamente o mesmo número de vezes: a soma tira mais jogos com dezenas extremas (a dezena 01 aparece ~9% e a 60 ~6% abaixo da média; a 28 ~5% acima), e a mais frequente aparece ~18% mais que a menos frequente.
- O catálogo demo do site é formado por esse catálogo (`tools/gerar_lotes_demo.py`).
- Isso não aumenta a chance de ganhar. A v5 altera a numeração e a composição dos lotes em relação à v4 (e à v3); não substitua a versão de um catálogo já vendido. Versão das regras em `REGRAS_VERSAO`.

### Catálogo filtrado experimental

> **Não use este catálogo para a carga do D1 nem para a venda.** O D1 usa o catálogo v5 (`nucleo.Catalogo`); o exportador não importa `catalogo_filtrado.py`.

[`streamlit/catalogo_filtrado.py`](streamlit/catalogo_filtrado.py) permite testar, isoladamente, a reorganização de jogos em lotes de cinco após excluir jogos com cinco ou mais dezenas da mesma paridade, quatro ou mais consecutivas ou progressão aritmética. `criar_catalogo(ancoras, semente)` percorre o catálogo original e constrói um índice em memória; `gerar_lotes` usa índices de lotes experimentais começando em zero. Se houver jogos aprovados sobrando, a criação falha explicitamente.

No app Streamlit, abra **Catálogo filtrado experimental**, cole os 30 pares no formato `N1: 07, 12; N2: 11, 27; ...` e clique em **Gerar catálogo experimental**. A construção percorre todos os jogos e pode levar alguns minutos e consumir bastante memória; o índice fica apenas na sessão. Os lotes usam um segredo fictício e uma numeração separada. Alterar o texto descarta o catálogo da sessão; também é possível liberá-lo pelo botão.

Esta área não altera as âncoras padrão nem está conectada ao site ou às vendas. O filtro não garante equilíbrio igual entre dezenas nem aumenta a chance de uma combinação. Antes de usá-lo em produção, é necessário versionar e preservar a configuração, criar armazenamento e alocação segura e validar desempenho e regras de negócio.

### Leads no Trello

O formulário da landing envia para `/api/leads` ([`functions/api/leads.js`](functions/api/leads.js)). Configure como secrets da Cloudflare Pages (ou em `.dev.vars` localmente, a partir de [`.dev.vars.example`](.dev.vars.example)):

- `TRELLO_KEY`, `TRELLO_TOKEN`, `TRELLO_LIST_ID` (obrigatórios) e `ALLOWED_ORIGIN` (opcional).
- Para aceitar ambos os domínios do site, configure `ALLOWED_ORIGIN` como `https://senamatch.pages.dev,https://senamatch.com.br` (origens exatas separadas por vírgula). Publique primeiro o código que aceita a lista, atualize a variável e refaça o deploy. Sem `ALLOWED_ORIGIN`, a checagem de origem fica desativada.
- `WHATSAPP_NUMERO` (DDD + número, só dígitos): usado por `/go/whatsapp` ([`functions/go/whatsapp.js`](functions/go/whatsapp.js)) para os botões de WhatsApp, sem expor o número no repositório.
- `ADMIN_PASSWORD`: senha do painel (`/admin`), exigida por Basic Auth em [`functions/_middleware.js`](functions/_middleware.js) (qualquer usuário). Sem ela, o painel fica bloqueado (503).
- Nunca coloque chave ou token no HTML nem no repositório.
- Campanhas: use links de anúncio como `https://senamatch.com.br/?utm_source=instagram&utm_medium=cpc&utm_campaign=nome-da-campanha`. A landing envia os três valores com o lead e o cartão do Trello mostra `**UTM:** source=… · medium=… · campaign=…`. Os valores são normalizados (minúsculas, só letras, dígitos, `.`, `-`, `_`, `+` e espaço, até 60 caracteres).
- Publicação: Cloudflare Pages com diretório de saída `site` (ver [`wrangler.toml`](wrangler.toml)).

Passo a passo completo: [`docs/CHECKLIST_DESENVOLVIMENTO.md`](docs/CHECKLIST_DESENVOLVIMENTO.md). Regras de negócio: [`docs/REGRAS_DE_NEGOCIO.md`](docs/REGRAS_DE_NEGOCIO.md).

### Teste local de confirmação

Execute `npm run test:confirmacao-demo` na raiz do projeto. O teste simula cadastro, confirmação, expiração, reenvio e entrega de cinco jogos do catálogo fictício, tudo em memória. Não envia e-mail, não acessa o Trello nem altera o site. O link `example.invalid` não é acessível pelo navegador. Isso é apenas uma simulação automatizada, não uma implementação de confirmação ou de acesso seguro para produção.
