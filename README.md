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
- `SENAMATCH_ID_CATALOGO` (recomendada em produção, também aceita `st.secrets`): ID do catálogo carregado no D1. Se não for definida, o app usa o ID do manifesto público [`catalogo_manifesto.json`](catalogo_manifesto.json), quando existir. Se o ID do conjunto gerado for outro, ou se a amostra de lotes do manifesto não bater, o app recusa mostrar lotes e jogos e explica o motivo, em vez de exibir lotes que não existem no site. Em desenvolvimento (`SENAMATCH_DEV=1`) o manifesto é ignorado.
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
2. Exporte: `streamlit/.venv/bin/python tools/exportar_lotes_d1.py --codigo 593775 --id-esperado <ID do app>`. O padrão é o catálogo inteiro (`--quantidade 0`), e então `--id-esperado` (ou `SENAMATCH_ID_CATALOGO`) é **obrigatório**: se o ID gerado for outro, nada é gravado. Um número positivo gera uma carga **parcial**, só para testes.
3. A saída são `lotes_carga_001.sql` a `lotes_carga_017.sql` e `lotes_carga_manifesto.json` (identificador do catálogo, totais e SHA-256 de cada arquivo; sem jogos nem segredo). Os `.sql` e o manifesto são ignorados pelo Git. Os SQL contêm todos os jogos do produto: não os versione e guarde-os fora do repositório depois da carga.
4. Se já houver saída anterior, o exportador **recusa** continuar. Apague os arquivos ou use `--sobrescrever`. Assim o laço de importação nunca pega um SQL velho.
5. Importe um arquivo por vez: `for f in lotes_carga_*.sql; do npx wrangler d1 execute senamatch-db --remote --yes --file "$f" || break; done`. Cada importação deixa o D1 indisponível por alguns instantes e, se falhar por rede ou token, pode ser repetida (o `INSERT OR REPLACE` é idempotente).

**Fluxo oficial de carga (D1 + R2), enquanto não há vendas.** O catálogo oficial é o que o **app Streamlit** gera; o D1, os ZIPs e o site só o publicam. O ID oficial é o "ID do conjunto" que o app mostra com o segredo, o código e as âncoras de produção.

1. **Publique o código** (`git push`): a rota nova `GET /api/catalogo` precisa estar no ar antes da verificação.
2. **Exporte** com o ID do app (acima). Isso gera `lotes_carga_*.sql`, `lotes_carga_manifesto.json` e o **manifesto público** `catalogo_manifesto.json` (ID, regras, totais, hash das âncoras e 200 lotes de amostra; sem segredo nem jogos). Os `.sql` terminam gravando `catalogo_meta`, que diz ao D1 qual catálogo ele guarda.
3. **Confira os arquivos antes de importar:** `python3 tools/verificar_catalogo.py --sql-dir .`. Para amarrar ao app, acrescente o hash de um lote que o app mostra (aba "Pesquisar por número"), por exemplo `--hash-esperado 647=<sha256 do app>`: a conferência falha se o lote dos `.sql` for outro.
4. **Zere o D1** (só sem vendas; as tabelas de venda ainda não existem): `npx wrangler d1 execute senamatch-db --remote --yes --command "DROP TABLE IF EXISTS lotes; DROP TABLE IF EXISTS catalogo_meta"` e depois `npx wrangler d1 execute senamatch-db --remote --yes --file schema.sql`. Assim não sobra linha do catálogo antigo.
5. **Importe** os 17 arquivos, em ordem, com o laço do passo 5 acima (o último grava `catalogo_meta`, então o D1 só se declara completo depois de todos os lotes).
6. **Verifique o site:** `python3 tools/verificar_catalogo.py` (ou `--url http://localhost:8788` no `wrangler pages dev`). Ele confere `/api/catalogo`, as dezenas e o hash dos 200 lotes da amostra (inclui o **Lote 647**) e se a busca por 6 dezenas aponta lotes que, ao serem inspecionados, contêm mesmo essas dezenas. Confira também a contagem com a consulta de verificação acima.
7. **R2:** `streamlit/.venv/bin/python tools/gerar_pacotes_r2.py --codigo 593775 --id-esperado <ID do app> --saida pacotes` gera os 5 ZIPs com o ID no nome e imprime a tabela de SHA-256 e os comandos de envio e de conferência por download. Depois de enviar, apague os pacotes do catálogo antigo (`npx wrangler r2 object delete senamatch-pacotes/<arquivo> --remote`) e atualize [`docs/PACOTES_R2.md`](docs/PACOTES_R2.md).
8. **Streamlit Cloud:** em Secrets, o **mesmo** `SENAMATCH_SECRET`, e `SENAMATCH_ID_CATALOGO = "<ID do app>"`; faça Reboot. Versione o `catalogo_manifesto.json` (`git add catalogo_manifesto.json`).

Depois das vendas, este fluxo **não** se repete sobre o mesmo D1: um catálogo novo entra com outro ID, em paralelo, e nunca sobrescreve lotes vendidos.

**Alternativa sem o segredo: reconstruir a carga dos pacotes do R2.** Se o catálogo oficial já está nos ZIPs do R2 (SHA-256 em [`docs/PACOTES_R2.md`](docs/PACOTES_R2.md)) e o segredo não pode ser reproduzido agora, [`tools/exportar_de_pacotes.py`](tools/exportar_de_pacotes.py) lê os ZIPs baixados para `pacotes/`, confere o SHA-256, a numeração contínua e as regras v5 de cada lote, e grava o mesmo formato do exportador (`lotes_carga_NNN.sql` com `catalogo_meta` no fim, `lotes_carga_manifesto.json` e `catalogo_manifesto.json`, este com `ancoras_sha256` nulo). Os passos 3 em diante do fluxo acima valem igualmente. O app só mostra lotes se o seu ID for o dos pacotes.

**Só antes das vendas.** O SQL usa `INSERT OR REPLACE` com `status = 'disponivel'`. Depois que houver lotes vendidos, repetir a carga completa os devolveria a `disponivel`. Com vendas em andamento, mude o status só com `UPDATE` ou use `INSERT OR IGNORE`.

**Verificação após a carga** (resultado esperado: 4.176.479 lotes, todos `disponivel`, IDs de 1 a 4.176.479):

```sh
npx wrangler d1 execute senamatch-db --remote --command "SELECT status, COUNT(*) AS total, MIN(numero) AS menor, MAX(numero) AS maior FROM lotes GROUP BY status"
```

O código, as âncoras e o segredo definem a numeração: com outros valores, o catálogo seria outro, sem erro algum. O identificador oficial é o "ID do conjunto" que o app mostra com o segredo, o código `593775` e as âncoras de produção; ele fica no `id_catalogo` do `catalogo_manifesto.json`, em `/api/catalogo` e no nome dos ZIPs. O catálogo carregado até 09/12/2026 (ID `F00C-3C48`) **não bate** com o do app (`7FBF-C752` no Streamlit Cloud) e será substituído pela carga oficial. Confira o ID antes de importar. O `ancoras_padrao.json` não é versionado: faça cópia segura dele junto com o segredo.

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
