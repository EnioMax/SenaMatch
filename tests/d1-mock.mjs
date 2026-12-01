import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { mascaraDeDezenas } from '../functions/_lib/dezenas.js';

// Mock de D1 sobre SQLite real, com o schema.sql do projeto, para validar também o SQL das consultas.
export function criarD1(lotes) {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(readFileSync(new URL('../schema.sql', import.meta.url), 'utf8'));
  const inserir = sqlite.prepare('INSERT INTO lotes (numero, dezenas_unicas, mascara_bits, hash_sha256, jogos, status) VALUES (?, ?, ?, ?, ?, ?)');
  for (const l of lotes) {
    inserir.run(l.numero, l.dezenas_unicas.map((d) => String(d).padStart(2, '0')).join(','), mascaraDeDezenas(l.dezenas_unicas), l.hash_sha256, JSON.stringify(l.jogos), l.status ?? 'disponivel');
  }
  const consultas = [];
  const db = {
    consultas,
    // Repassa o SQL direto para o SQLite real: cláusulas com (mascara_bits & CAST(?N AS INTEGER)) = CAST(?N AS
    // INTEGER) encadeadas em OR, como as 15 máscaras de 4 dezenas de /api/conferir, já funcionam sem tratamento
    // especial aqui, pois `?N` referenciado mais de uma vez reaproveita o mesmo valor ligado por bind().
    prepare(sql) {
      const stmt = sqlite.prepare(sql);
      let args = [];
      const api = {
        bind(...a) {
          args = a;
          consultas.push({ sql, args });
          return api;
        },
        first: async () => stmt.get(...args) ?? null,
        all: async () => ({ results: stmt.all(...args) }),
      };
      return api;
    },
  };
  return db;
}
