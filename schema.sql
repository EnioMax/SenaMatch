CREATE TABLE IF NOT EXISTS lotes (
  numero INTEGER PRIMARY KEY,
  dezenas_unicas TEXT NOT NULL,
  mascara_bits INTEGER NOT NULL,
  hash_sha256 TEXT NOT NULL,
  jogos TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'disponivel'
);

CREATE INDEX IF NOT EXISTS idx_lotes_status_mascara ON lotes(status, mascara_bits);

-- Identifica o catálogo carregado em `lotes` (uma linha, gravada no fim da última carga; lida por GET /api/catalogo).
CREATE TABLE IF NOT EXISTS catalogo_meta (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  id_catalogo TEXT NOT NULL,
  regras_versao TEXT NOT NULL,
  total_lotes INTEGER NOT NULL,
  total_jogos INTEGER NOT NULL,
  completa INTEGER NOT NULL,
  amostra_sha256 TEXT NOT NULL,
  carregado_em TEXT NOT NULL
);
