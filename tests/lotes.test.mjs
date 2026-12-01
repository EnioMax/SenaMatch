import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import { lerDezenas, onRequest, onRequestGet } from '../functions/api/lotes.js';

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
  it('aceita até 10 dezenas de 01 a 60, sem repetição', () => {
    assert.deepEqual(lerDezenas('12, 05,23,05'), [5, 12, 23]);
    assert.equal(lerDezenas('01,02,03,04,05,06,07,08,09,10,11'), null);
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
  it('?dezenas filtra os lotes que contêm todas, sem expor jogos', async () => {
    const alvo = privado[0];
    const dez = alvo.dezenas_unicas.slice(0, 3).map((d) => String(d).padStart(2, '0')).join(',');
    const esperado = privado.filter((l) => alvo.dezenas_unicas.slice(0, 3).every((d) => l.dezenas_unicas.includes(d))).map((l) => l.numero);
    const { status, corpo, texto } = await chamar(`?dezenas=${dez}`);
    assert.equal(status, 200);
    assert.equal(corpo.total, esperado.length);
    assert.deepEqual(corpo.lotes, esperado);
    assert.ok(corpo.lotes.includes(alvo.numero));
    assert.equal(texto.includes('jogos'), false);
  });
  it('?dezenas sem lote compatível dá 404; inválidas dão 400', async () => {
    const { status, corpo } = await chamar('?dezenas=01,02,03,04,05,06,07,08,09,10');
    assert.equal(status, 404);
    assert.equal(corpo.ok, false);
    for (const q of ['?dezenas=', '?dezenas=99', '?dezenas=01,02,03,04,05,06,07,08,09,10,11']) assert.equal((await chamar(q)).status, 400, q);
  });
  it('recusa métodos diferentes de GET', async () => {
    const r = await onRequest({ request: new Request('https://site.test/api/lotes?numero=1', { method: 'POST' }) });
    assert.equal(r.status, 405);
  });
});
