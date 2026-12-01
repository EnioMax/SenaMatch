import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { onRequest, onRequestGet } from '../functions/api/conferir.js';
import privado from '../functions/_data/lotes_catalogo.js';
import { criarD1 } from './d1-mock.mjs';

const lote = (numero, jogos, status = 'disponivel') => ({
  numero,
  jogos,
  status,
  dezenas_unicas: [...new Set(jogos.flat())].sort((a, b) => a - b),
  hash_sha256: 'h',
});
// 5 jogos sem relação com o sorteio usado nos testes (01-02-03-04-05-06 não aparece em nenhum)
const NEUTRO = [[10, 20, 30, 40, 50, 60], [11, 21, 31, 41, 51, 59], [12, 22, 32, 42, 52, 58], [13, 23, 33, 43, 53, 57], [14, 24, 34, 44, 54, 56]];
const SORTEIO = [1, 2, 3, 4, 5, 6];

const chamar = async (consulta, env, buscador) => {
  const r = await onRequestGet({ request: new Request(`https://site.test/api/conferir${consulta}`), env }, buscador);
  const texto = await r.text();
  return { status: r.status, corpo: JSON.parse(texto), texto };
};
const caixa = (numero, dezenas = SORTEIO) => async (url) => {
  if (!url.endsWith(`/${numero}`)) return new Response('{}', { status: 404 });
  return Response.json({ numero, dataApuracao: '08/11/2026', listaDezenas: dezenas.map((d) => String(d).padStart(2, '0')), listaRateioPremio: [] });
};

// Conferência de referência, jogo a jogo, no catálogo inteiro
function esperado(lotes, sorteio) {
  const faixas = { 4: { lotes: [], jogos_premiados: 0 }, 5: { lotes: [], jogos_premiados: 0 }, 6: { lotes: [], jogos_premiados: 0 } };
  for (const l of lotes.filter((x) => (x.status ?? 'disponivel') === 'disponivel')) {
    const acertos = l.jogos.map((j) => j.filter((d) => sorteio.includes(d)).length).filter((a) => a >= 4);
    for (const a of acertos) faixas[a].jogos_premiados++;
    if (acertos.length) faixas[Math.max(...acertos)].lotes.push(l.numero);
  }
  return faixas;
}

describe('GET /api/conferir com D1', () => {
  it('confere o catálogo inteiro e bate com a contagem jogo a jogo, sem expor jogos', async () => {
    const sorteio = privado[7].jogos[2]; // garante ao menos uma sena
    const ref = esperado(privado, sorteio);
    assert.ok(ref[6].lotes.length >= 1);
    const { status, corpo, texto } = await chamar(`?dezenas=${sorteio.map((d) => String(d).padStart(2, '0')).join(',')}`, { DB: criarD1(privado) });
    assert.equal(status, 200);
    assert.deepEqual([corpo.ok, corpo.origem, corpo.concurso, corpo.dezenas], [true, 'dezenas', null, sorteio]);
    assert.deepEqual(corpo.placar.map((f) => [f.acertos, f.nome]), [[6, 'Sena'], [5, 'Quina'], [4, 'Quadra']]);
    for (const f of corpo.placar) {
      assert.equal(f.lotes, ref[f.acertos].lotes.length, f.nome);
      assert.equal(f.jogos_premiados, ref[f.acertos].jogos_premiados, f.nome);
      assert.deepEqual(f.amostra, ref[f.acertos].lotes.slice(0, 5), f.nome);
      assert.deepEqual(Object.keys(f).sort(), ['acertos', 'amostra', 'jogos_premiados', 'lotes', 'nome']);
    }
    assert.equal(texto.includes('"jogos"'), false);
    assert.equal(texto.includes('hash'), false);
  });

  it('cada lote conta uma vez, na faixa do seu melhor jogo, e a amostra tem no máximo 5 em ordem crescente', async () => {
    const lotes = [
      lote(1, [[1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 10, 11], ...NEUTRO.slice(2)]), // sena + quadra: só Sena
      ...Array.from({ length: 8 }, (_, i) => lote(100 - i, [[1, 2, 3, 4, 20 + i, 40], ...NEUTRO.slice(1)])), // 8 quadras
    ];
    const { corpo } = await chamar('?dezenas=06,05,04,03,02,01', { DB: criarD1(lotes) });
    const [sena, quina, quadra] = corpo.placar;
    assert.deepEqual([sena.lotes, sena.jogos_premiados, sena.amostra], [1, 1, [1]]);
    assert.deepEqual([quina.lotes, quina.jogos_premiados, quina.amostra], [0, 0, []]);
    assert.deepEqual([quadra.lotes, quadra.jogos_premiados], [8, 9]); // o lote da sena também tem uma quadra
    assert.deepEqual(quadra.amostra, [93, 94, 95, 96, 97]);
  });

  it('faz uma única consulta ao D1, filtrando pelas 15 máscaras de 4 dezenas (sem varrer o catálogo em faixas)', async () => {
    const db = criarD1([lote(1, [SORTEIO, ...NEUTRO.slice(1)]), lote(2, NEUTRO)]);
    await chamar('?dezenas=01,02,03,04,05,06', { DB: db });
    assert.equal(db.consultas.length, 1);
    const { sql, args } = db.consultas[0];
    assert.match(sql, /^SELECT numero, jogos FROM lotes WHERE status = 'disponivel' AND \(/);
    assert.equal((sql.match(/\(mascara_bits & CAST\(\?\d+ AS INTEGER\)\) = CAST\(\?\d+ AS INTEGER\)/g) || []).length, 15);
    assert.equal((sql.match(/\bOR\b/g) || []).length, 14);
    assert.equal(args.length, 15); // C(6,4) = 15 combinações de 4 dezenas, cada máscara ligada uma única vez
  });

  it('só considera lotes disponíveis e soma lotes com números de catálogo bem distantes entre si', async () => {
    const premiado = [SORTEIO, ...NEUTRO.slice(1)];
    const lotes = [lote(7, premiado), lote(499_999, premiado), lote(500_000, premiado), lote(500_001, premiado), lote(1_700_000, premiado), lote(8, premiado, 'vendido')];
    const { corpo } = await chamar('?dezenas=01,02,03,04,05,06', { DB: criarD1(lotes) });
    assert.equal(corpo.placar[0].lotes, 5);
    assert.deepEqual(corpo.placar[0].amostra, [7, 499_999, 500_000, 500_001, 1_700_000]);
  });

  it('catálogo sem prêmios devolve placar zerado', async () => {
    const { status, corpo } = await chamar('?dezenas=01,02,03,04,05,06', { DB: criarD1([lote(1, NEUTRO)]) });
    assert.equal(status, 200);
    assert.ok(corpo.placar.every((f) => f.lotes === 0 && f.jogos_premiados === 0 && f.amostra.length === 0));
    assert.equal((await chamar('?dezenas=01,02,03,04,05,06', { DB: criarD1([]) })).status, 200);
  });

  it('?concurso usa as dezenas oficiais da Caixa', async () => {
    const db = criarD1([lote(3, [SORTEIO, ...NEUTRO.slice(1)])]);
    const { status, corpo } = await chamar('?concurso=3083', { DB: db }, caixa(3083, [6, 5, 4, 3, 2, 1]));
    assert.equal(status, 200);
    assert.deepEqual([corpo.origem, corpo.concurso, corpo.dezenas], ['concurso', { numero: 3083, data: '08/11/2026' }, SORTEIO]);
    assert.deepEqual(corpo.placar[0].amostra, [3]);
  });

  it('valida a entrada (400), concurso inexistente (404) e falha da Caixa (502)', async () => {
    const env = { DB: criarD1([]) };
    for (const q of ['', '?concurso=1&dezenas=01,02,03,04,05,06', '?concurso=abc', '?concurso=0', '?concurso=123456',
      '?dezenas=', '?dezenas=01,02,03,04,05', '?dezenas=01,01,02,03,04,05', '?dezenas=01,02,03,04,05,61', '?dezenas=01,02,03,04,05,06,07']) {
      assert.equal((await chamar(q, env, caixa(1))).status, 400, q);
    }
    assert.equal((await chamar('?concurso=9', env, caixa(1))).status, 404);
    const ultimo = (n) => async (url) => (url.endsWith('/megasena') ? caixa(n)(`/${n}`) : new Response('erro', { status: 500 }));
    assert.equal((await chamar('?concurso=99999', env, ultimo(3092))).status, 404);
    assert.equal((await chamar('?concurso=3000', env, ultimo(3092))).status, 502);
    assert.equal((await chamar('?concurso=9', env, async () => new Response('x', { status: 500 }))).status, 502);
    assert.equal((await chamar('?concurso=9', env, async () => { throw new Error('rede'); })).status, 502);
    assert.equal((await chamar('?concurso=9', env, async () => Response.json({ numero: 9, listaDezenas: ['1'] }))).status, 502);
  });

  it('sem D1 ou com D1 falhando responde 503; só aceita GET', async () => {
    assert.equal((await chamar('?dezenas=01,02,03,04,05,06', {})).status, 503);
    const quebrado = { prepare: () => ({ first: async () => { throw new Error('d1'); } }) };
    assert.equal((await chamar('?dezenas=01,02,03,04,05,06', { DB: quebrado })).status, 503);
    const r = await onRequest({ request: new Request('https://site.test/api/conferir?concurso=1', { method: 'POST' }), env: {} });
    assert.equal(r.status, 405);
  });
});
