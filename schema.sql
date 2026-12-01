CREATE TABLE IF NOT EXISTS lotes (
  numero INTEGER PRIMARY KEY,
  dezenas_unicas TEXT NOT NULL,
  mascara_bits INTEGER NOT NULL,
  hash_sha256 TEXT NOT NULL,
  jogos TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'disponivel'
);

CREATE INDEX IF NOT EXISTS idx_lotes_status_mascara ON lotes(status, mascara_bits);
