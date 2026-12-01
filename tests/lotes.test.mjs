import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import { DatabaseSync } from 'node:sqlite';
import { consultar, lerDezenas, mascaraDeDezenas, onRequest, onRequestGet } from '../functions/api/lotes.js';

const privado = JSON.parse(readFileSync(new URL('../functions/_data/lotes_catalogo.json', import.meta.url), 'utf8'));
const chamar = async (consulta) => {
  const r = await onRequestGet({ request: new Request(`https://site.test/api/lotes${consulta}`) });
  const texto = await r.text();
  return { status: r.status, corpo: JSON.parse(texto), texto };
};

describe('catálogo privado', () => {
  it('tem 500 lotes de 5 jogos coerentes com dezenas_unicas e hash', async () => {
    const { createHash } = await import('node:crypto');
    assert.equal(privado.length, 500);
    for (const l of privado) {
      assert.equal(l.jogos.length, 5);
      assert.deepEqual(l.dezenas_unicas, [...new Set(l.jogos.flat())].sort((a, b) => a - b));
      assert.equal(l.hash_sha256, createHash('sha256').update(JSON.stringify(l.jogos)).digest('hex'));
    }
  });
});

describe('lerDezenas', () => {
  it('aceita até 6 dezenas de 01 a 60, sem repetição', () => {
    assert.deepEqual(lerDezenas('12, 05,23,05'), [5, 12, 23]);
    assert.deepEqual(lerDezenas('01,02,03,04,05,06'), [1, 2, 3, 4, 5, 6]);
    assert.equal(lerDezenas('01,02,03,04,05,06,07'), null);
    assert.equal(lerDezenas('00'), null);
    assert.equal(lerDezenas('61'), null);
    assert.equal(lerDezenas('5,,7'), null);
    assert.equal(lerDezenas('a'), null);
  });
});

describe('GET /api/lotes', () => {
  it('?numero devolve só numero, dezenas_unicas e hash_sha256, nunca os jogos', async () => {
    const alvo = privado[0];
    const { status, corpo } = await chamar(`?numero=${alvo.numero}`);
    assert.equal(status, 200);
    assert.deepEqual(corpo, { ok: true, lote: { numero: alvo.numero, dezenas_unicas: alvo.dezenas_unicas, hash_sha256: alvo.hash_sha256 } });
    assert.equal('jogos' in corpo.lote, false);
  });
  it('?numero inexistente dá 404 e inválido dá 400', async () => {
    assert.equal((await chamar('?numero=1')).status, 404);
    for (const q of ['?numero=abc', '?numero=0', '?numero=-3', '?numero=1.5', '']) assert.equal((await chamar(q)).status, 400, q);
    assert.equal((await chamar('?numero=1&dezenas=05')).status, 400);
  });
  it('?dezenas com match exato lista só os lotes que contêm todas, sem expor jogos', async () => {
    const alvo = privado[0];
    const pedidas = alvo.dezenas_unicas.slice(0, 3);
    const dez = pedidas.map((d) => String(d).padStart(2, '0')).join(',');
    const esperado = privado.filter((l) => pedidas.every((d) => l.dezenas_unicas.includes(d))).map((l) => l.numero);
    const { status, corpo, texto } = await chamar(`?dezenas=${dez}`);
    assert.equal(status, 200);
    assert.equal(corpo.match_exato, true);
    assert.equal(corpo.total, esperado.length);
    assert.deepEqual(corpo.lotes.map((l) => l.numero), esperado);
    assert.ok(corpo.lotes.every((l) => l.acertos === 3 && l.total_pedidas === 3));
    assert.ok(corpo.lotes.some((l) => l.numero === alvo.numero));
    assert.equal(texto.includes('jogos'), false);
  });
  it('?dezenas sem match exato devolve o Top 10 por afinidade, do maior acerto para o menor', async () => {
    const dez = '01,07,10,13,30,36';
    const pedidas = [1, 7, 10, 13, 30, 36];
    assert.equal(privado.some((l) => pedidas.every((d) => l.dezenas_unicas.includes(d))), false);
    const { status, corpo, texto } = await chamar(`?dezenas=${dez}`);
    assert.equal(status, 200);
    assert.equal(corpo.match_exato, false);
    assert.equal(corpo.lotes.length, 10);
    assert.equal(corpo.total, corpo.lotes.length);
    const conta = (l) => pedidas.filter((d) => l.dezenas_unicas.includes(d)).length;
    const melhor = Math.max(...privado.map(conta));
    assert.equal(corpo.lotes[0].acertos, melhor);
    for (const [i, l] of corpo.lotes.entries()) {
      assert.deepEqual(Object.keys(l).sort(), ['acertos', 'numero', 'total_pedidas']);
      assert.equal(l.total_pedidas, 6);
      assert.ok(l.acertos > 0 && l.acertos < 6);
      assert.equal(l.acertos, conta(privado.find((p) => p.numero === l.numero)));
      if (i > 0) assert.ok(corpo.lotes[i - 1].acertos >= l.acertos);
    }
    assert.equal(texto.includes('jogos'), false);
  });
  it('consultar: sem nenhuma dezena em comum dá 404; mais de 6 ou inválidas dão 400', async () => {
    const r = consultar([{ numero: 7, dezenas_unicas: [10, 20], hash_sha256: 'x' }], new URLSearchParams('dezenas=01,02'));
    assert.equal(r.status, 404);
    for (const q of ['?dezenas=', '?dezenas=99', '?dezenas=01,02,03,04,05,06,07']) assert.equal((await chamar(q)).status, 400, q);
  });
  it('recusa métodos diferentes de GET', async () => {
    const r = await onRequest({ request: new Request('https://site.test/api/lotes?numero=1', { method: 'POST' }) });
    assert.equal(r.status, 405);
  });
});

// Mock de D1 sobre SQLite real, com o schema.sql do projeto, para validar também o SQL das consultas.
function criarD1(lotes) {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(readFileSync(new URL('../schema.sql', import.meta.url), 'utf8'));
  const inserir = sqlite.prepare('INSERT INTO lotes (numero, dezenas_unicas, mascara_bits, hash_sha256, jogos, status) VALUES (?, ?, ?, ?, ?, ?)');
  for (const l of lotes) {
    inserir.run(l.numero, l.dezenas_unicas.map((d) => String(d).padStart(2, '0')).join(','), mascaraDeDezenas(l.dezenas_unicas), l.hash_sha256, JSON.stringify(l.jogos), l.status ?? 'disponivel');
  }
  const consultas = [];
  const db = {
    consultas,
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

const chamarD1 = async (db, consulta) => {
  const r = await onRequestGet({ request: new Request(`https://site.test/api/lotes${consulta}`), env: { DB: db } });
  const texto = await r.text();
  return { status: r.status, corpo: JSON.parse(texto), texto };
};

describe('GET /api/lotes com D1 (env.DB)', () => {
  const conta = (l, pedidas) => pedidas.filter((d) => l.dezenas_unicas.includes(d)).length;

  it('mascaraDeDezenas liga o bit d-1 com 60 bits sem perder precisão', () => {
    assert.equal(mascaraDeDezenas([1, 3]), 0b101n);
    assert.equal(mascaraDeDezenas([60]), 1n << 59n);
    assert.equal(mascaraDeDezenas([1, 60]), (1n << 59n) | 1n);
  });

  it('?numero devolve dezenas como inteiros e hash, sem jogos, e ignora lotes indisponíveis', async () => {
    const db = criarD1([...privado, { numero: 9999999, dezenas_unicas: [1, 2], hash_sha256: 'x', jogos: [], status: 'vendido' }]);
    const alvo = privado[0];
    const { status, corpo, texto } = await chamarD1(db, `?numero=${alvo.numero}`);
    assert.equal(status, 200);
    assert.deepEqual(corpo, { ok: true, lote: { numero: alvo.numero, dezenas_unicas: alvo.dezenas_unicas, hash_sha256: alvo.hash_sha256 } });
    assert.equal(texto.includes('jogos'), false);
    assert.equal((await chamarD1(db, '?numero=1')).status, 404);
    assert.equal((await chamarD1(db, '?numero=9999999')).status, 404);
    assert.equal((await chamarD1(db, '?numero=abc')).status, 400);
  });

  it('?dezenas com match exato usa bitmask e devolve o mesmo contrato do catálogo JSON', async () => {
    const db = criarD1(privado);
    const pedidas = privado[0].dezenas_unicas.slice(0, 3);
    const dez = pedidas.map((d) => String(d).padStart(2, '0')).join(',');
    const esperado = privado.filter((l) => conta(l, pedidas) === 3).map((l) => l.numero);
    const { status, corpo, texto } = await chamarD1(db, `?dezenas=${dez}`);
    assert.equal(status, 200);
    assert.equal(corpo.match_exato, true);
    assert.equal(corpo.total, esperado.length);
    assert.deepEqual(corpo.lotes.map((l) => l.numero), esperado);
    assert.ok(corpo.lotes.every((l) => l.acertos === 3 && l.total_pedidas === 3));
    assert.equal(texto.includes('jogos'), false);
    assert.deepEqual(corpo, (await chamar(`?dezenas=${dez}`)).corpo);
    assert.match(db.consultas[0].sql, /status = 'disponivel'/);
    assert.equal(db.consultas[0].args[0], mascaraDeDezenas(pedidas).toString());
  });

  it('?dezenas com dezena 60 (bit 59) casa exato sem perda de precisão', async () => {
    const lote = { numero: 5, dezenas_unicas: [1, 59, 60], hash_sha256: 'h', jogos: [] };
    const outro = { numero: 6, dezenas_unicas: [1, 59], hash_sha256: 'h', jogos: [] };
    const { corpo } = await chamarD1(criarD1([lote, outro]), '?dezenas=59,60');
    assert.deepEqual(corpo.lotes.map((l) => l.numero), [5]);
  });

  it('?dezenas sem match exato devolve o Top 10 por afinidade, igual ao catálogo JSON', async () => {
    const db = criarD1(privado);
    const pedidas = [1, 7, 10, 13, 30, 36];
    const { status, corpo, texto } = await chamarD1(db, '?dezenas=01,07,10,13,30,36');
    assert.equal(status, 200);
    assert.equal(corpo.match_exato, false);
    assert.equal(corpo.lotes.length, 10);
    assert.equal(corpo.total, 10);
    for (const [i, l] of corpo.lotes.entries()) {
      assert.deepEqual(Object.keys(l).sort(), ['acertos', 'numero', 'total_pedidas']);
      assert.equal(l.total_pedidas, 6);
      assert.equal(l.acertos, conta(privado.find((p) => p.numero === l.numero), pedidas));
      if (i > 0) assert.ok(corpo.lotes[i - 1].acertos >= l.acertos);
    }
    assert.equal(texto.includes('jogos'), false);
    assert.deepEqual(corpo, (await chamar('?dezenas=01,07,10,13,30,36')).corpo);
  });

  it('?dezenas sem nenhuma dezena em comum dá 404 e entradas inválidas dão 400', async () => {
    const db = criarD1([{ numero: 7, dezenas_unicas: [10, 20], hash_sha256: 'x', jogos: [] }]);
    assert.equal((await chamarD1(db, '?dezenas=01,02')).status, 404);
    for (const q of ['?dezenas=', '?dezenas=99', '?dezenas=01,02,03,04,05,06,07', '?numero=1&dezenas=05', '']) {
      assert.equal((await chamarD1(db, q)).status, 400, q);
    }
  });
});
