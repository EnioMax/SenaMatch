import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { onRequest, onRequestGet } from '../functions/api/catalogo.js';

const bancoComSchema = () => {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(readFileSync(new URL('../schema.sql', import.meta.url), 'utf8'));
  const db = { prepare: (sql) => ({ first: async () => sqlite.prepare(sql).get() ?? null }) };
  return { sqlite, db };
};

describe('GET /api/catalogo', () => {
  it('devolve o ID e os totais gravados em catalogo_meta, sem jogos', async () => {
    const { sqlite, db } = bancoComSchema();
    sqlite.exec(
      "INSERT INTO catalogo_meta VALUES (1, 'F00C-3C48', 'v5', 4176479, 20882395, 1, 'abc', '2026-12-10T10:00:00Z')",
    );
    const r = await onRequestGet({ env: { DB: db } });
    const corpo = await r.json();
    assert.equal(r.status, 200);
    assert.deepEqual(corpo, {
      ok: true,
      id_catalogo: 'F00C-3C48',
      regras_versao: 'v5',
      total_lotes: 4176479,
      total_jogos: 20882395,
      completa: true,
      amostra_sha256: 'abc',
      carregado_em: '2026-12-10T10:00:00Z',
    });
    assert.equal(r.headers.get('Cache-Control'), 'no-store');
  });

  it('carga parcial aparece como completa: false', async () => {
    const { sqlite, db } = bancoComSchema();
    sqlite.exec("INSERT INTO catalogo_meta VALUES (1, 'F00C-3C48', 'v5', 10, 50, 0, 'abc', '2026-12-10T10:00:00Z')");
    assert.equal((await (await onRequestGet({ env: { DB: db } })).json()).completa, false);
  });

  it('responde 503 sem D1, sem a linha de metadados ou sem a tabela (nunca usa o catálogo demo)', async () => {
    assert.equal((await onRequestGet({ env: {} })).status, 503);
    assert.equal((await onRequestGet({ env: { DB: bancoComSchema().db } })).status, 503);
    const semTabela = { prepare: () => ({ first: async () => { throw new Error('no such table'); } }) };
    assert.equal((await onRequestGet({ env: { DB: semTabela } })).status, 503);
  });

  it('recusa métodos diferentes de GET', async () => {
    const r = await onRequest({ request: new Request('https://site.test/api/catalogo', { method: 'POST' }), env: {} });
    assert.equal(r.status, 405);
    assert.equal(r.headers.get('Allow'), 'GET');
  });
});
