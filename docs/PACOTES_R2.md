# Pacotes ZIP v5 no Cloudflare R2

> **Pendente de substituição.** Estes pacotes são do catálogo `F00C-3C48`, que **não é** o do app (`7FBF-C752`). Regere com `tools/gerar_pacotes_r2.py` (ver README, "Fluxo oficial de carga"), envie os novos, apague estes e atualize a tabela.

Bucket privado `senamatch-pacotes` (sem acesso público: r2.dev desativado e nenhum domínio conectado). Catálogo v5, código global `593775`, ID `F00C-3C48`: 4.176.479 lotes, 20.882.395 jogos, 3 jogos descartados. Os pacotes contêm todos os jogos do produto: não os torne públicos.

Enviados em 04/12/2026 com `npx wrangler r2 object put senamatch-pacotes/<arquivo> --file <arquivo> --remote`. Cada objeto foi baixado de volta e conferido com o SHA-256 abaixo.

| Arquivo | Bytes | SHA-256 |
|---|---|---|
| `senamatch_593775_F00C-3C48_pacote01de5.zip` | 36.181.327 | `106765dbbc748224feaf37759fedb42faa5d0b938a1fa6d652ef014e61c1e0b1` |
| `senamatch_593775_F00C-3C48_pacote02de5.zip` | 36.183.235 | `90f7580d13571da926baac2b4f72f5e051daf49772f154fed034b48882b5c50e` |
| `senamatch_593775_F00C-3C48_pacote03de5.zip` | 36.181.846 | `ba9a2da792245b6d729f35acd90c3267ad6c32b01f19ec3cb94529f522cd0770` |
| `senamatch_593775_F00C-3C48_pacote04de5.zip` | 36.179.636 | `dd9d9674ffe2d7a8f376d8047dea1c2be4ee46752455ad65221aa4df35243c44` |
| `senamatch_593775_F00C-3C48_pacote05de5.zip` | 12.681.439 | `4d6f8bc8534d28c749501ea86a4f5d416ab072583d71933f9d6d02234f7309f0` |

Regerar um ZIP muda o checksum (o `zipfile` grava a data atual), mesmo com o mesmo conteúdo. Se regerar, reenvie e atualize esta tabela.
