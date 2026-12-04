// Executa o JavaScript real de site/index.html (seção #conferidor) em jsdom, com /api/sorteios simulada.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import { JSDOM } from 'jsdom';

const HTML = readFileSync(new URL('../site/index.html', import.meta.url), 'utf8');
const SORTEIOS = {
  3094: [1, 9, 17, 22, 28, 53],
  3093: [9, 11, 20, 32, 40, 49],
  3092: [3, 29, 30, 39, 44, 51],
  3001: [1, 13, 32, 36, 43, 60],
  3000: [22, 23, 36, 40, 52, 60],
};
// Datas de apuração reais (Loterias CAIXA) de cada concurso acima
const DATAS = {
  3094: '03/12/2026', 3093: '01/12/2026', 3092: '29/11/2026',
  3001: '28/04/2026', 3000: '25/04/2026',
};
const ULTIMOS = [3094, 3093, 3092];
const MSG_INICIAL = 'Preencha as 6 dezenas e toque em “Conferir agora” para ver seus acertos.';

const sorteio = (n, datas = DATAS) => ({ numero: n, data: datas[n], dezenas: SORTEIOS[n] });
const ok = (n) => new Response(JSON.stringify({ sorteios: [sorteio(n)] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function esperar(cond, ms = 2000) {
  const limite = Date.now() + ms;
  while (!cond()) {
    if (Date.now() > limite) throw new Error('tempo esgotado esperando a condição');
    await tick(5);
  }
}

// `pendentes[N]` (deferred) segura a resposta de /api/sorteios?concurso=N até o teste resolvê-la
async function abrir(pendentes = {}, { datas = DATAS } = {}) {
  const chamadas = [];
  const rolagens = [];
  const dom = new JSDOM(HTML, {
    url: 'http://localhost/index.html',
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    beforeParse(w) {
      w.fetch = (url) => {
        chamadas.push(String(url));
        const u = new URL(url, 'http://localhost');
        const c = u.searchParams.get('concurso');
        if (u.pathname !== '/api/sorteios') return Promise.resolve(new Response('', { status: 404 }));
        if (!c) return Promise.resolve(new Response(JSON.stringify({ sorteios: ULTIMOS.map((n) => sorteio(n, datas)) }), { status: 200 }));
        if (pendentes[c]) return pendentes[c].promise;
        return Promise.resolve(SORTEIOS[c] ? ok(Number(c)) : new Response('', { status: 404 }));
      };
      w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
      w.IntersectionObserver = class { observe() {} };
      w.Element.prototype.scrollIntoView = function rolar() { rolagens.push(this.id); };
    },
  });
  const { document } = dom.window;
  const $ = (s) => document.querySelector(s);
  await esperar(() => $('#data-status').textContent.includes('automaticamente'));

  const dezenas = [...document.querySelectorAll('.num-input')];
  let envios = 0;
  $('#form-conferidor').addEventListener('submit', () => { envios++; });
  return {
    window: dom.window, document, $, dezenas, chamadas, rolagens,
    envios: () => envios,
    concursosBuscados: () => chamadas.filter((c) => c.includes('concurso=')),
    preencher: (nums) => nums.forEach((n, i) => { dezenas[i].value = n === '' ? '' : String(n); }),
    cabecalhos: () => [...document.querySelectorAll('#lista-resultados .draw')].map((li) => [...li.querySelector('.draw-head').children].map((c) => c.textContent).join(' ')),
    digitarConcurso: (n) => { $('#conf-concurso').value = String(n); $('#conf-concurso').dispatchEvent(new dom.window.Event('input', { bubbles: true })); },
    botoesSorteio: () => [...document.querySelectorAll('#lista-resultados .btn')],
    resultado: () => $('#conf-resultado').textContent.trim().replace(/\s+/g, ' '),
    fechar: () => dom.window.close(),
  };
}

describe('#conferidor — "Conferir com minhas dezenas"', () => {
  it('com 6 dezenas válidas, atualiza o concurso, move o foco e confere sem segundo clique', async () => {
    const p = await abrir();
    p.preencher([3, 29, 30, 39, 44, 51]);
    p.botoesSorteio()[2].click();   // concurso 3092
    await esperar(() => p.resultado().startsWith('Sena!'));

    assert.equal(p.$('#conf-concurso').value, '3092');
    assert.ok(p.rolagens.includes('titulo-bloco-a'), 'rola até o conferidor');
    assert.equal(p.document.activeElement.id, 'conf-resultado', 'foco no resultado do conferidor');
    assert.equal(p.envios(), 1, 'uma única conferência, disparada pelo próprio botão do sorteio');
    assert.match(p.resultado(), /Concurso 3092/);
    assert.equal(p.concursosBuscados().length, 0, 'sorteio já carregado: sem nova chamada de rede');
    p.fechar();
  });

  it('com dezenas incompletas, só seleciona o concurso e foca a primeira dezena vazia', async () => {
    const p = await abrir();
    p.preencher([1, 2, '', '', '', '']);
    p.botoesSorteio()[1].click();   // concurso 3093
    await tick(20);

    assert.equal(p.$('#conf-concurso').value, '3093');
    assert.equal(p.document.activeElement.name, 'd3');
    assert.equal(p.envios(), 0);
    assert.match(p.resultado(), /^Concurso 3093 selecionado/);
    p.fechar();
  });
});

describe('#conferidor — concurso fora dos 5 últimos e cache', () => {
  it('busca /api/sorteios?concurso=N, mostra "Conferindo…" e reutiliza o cache na segunda consulta', async () => {
    const pendente = deferred();
    const p = await abrir({ 3000: pendente });
    const botao = p.$('#conf-enviar');
    p.preencher([22, 23, 36, 40, 52, 1]);
    p.digitarConcurso(3000);

    botao.click();
    await tick();
    assert.deepEqual(p.concursosBuscados(), ['/api/sorteios?concurso=3000']);
    assert.equal(botao.textContent, 'Conferindo…');
    assert.equal(botao.disabled, true);

    pendente.resolve(ok(3000));
    await esperar(() => p.resultado().includes('Concurso 3000'));
    assert.match(p.resultado(), /^Quina! 5 acertos.*25\/04\/2026/);
    assert.equal(botao.textContent, 'Conferir agora');
    assert.equal(botao.disabled, false);

    botao.click();
    assert.equal(botao.textContent, 'Conferir agora', 'cache: não entra em estado de busca');
    await tick(20);
    assert.equal(p.concursosBuscados().length, 1, 'segunda consulta não dispara nova chamada de rede');
    assert.match(p.resultado(), /Concurso 3000/);
    p.fechar();
  });
});

describe('#conferidor — Limpar com requisição pendente', () => {
  it('zera os campos, foca a dezena 1 e descarta a resposta atrasada', async () => {
    const pendente = deferred();
    const p = await abrir({ 3000: pendente });
    const botao = p.$('#conf-enviar');
    p.preencher([1, 2, 3, 4, 5, 60]);
    p.digitarConcurso(3000);
    botao.click();
    await tick();
    assert.equal(botao.disabled, true);

    p.$('#conf-limpar').click();
    assert.deepEqual(p.dezenas.map((d) => d.value), ['', '', '', '', '', '']);
    assert.equal(p.document.activeElement, p.dezenas[0]);
    assert.equal(p.resultado(), MSG_INICIAL);
    assert.equal(botao.disabled, false);
    assert.equal(botao.textContent, 'Conferir agora');

    pendente.resolve(ok(3000));   // resposta atrasada da consulta anterior
    await tick(30);
    assert.equal(p.resultado(), MSG_INICIAL, 'a resposta atrasada não sobrescreve a tela');
    assert.equal(p.document.activeElement, p.dezenas[0]);
    assert.deepEqual(p.dezenas.map((d) => d.value), ['', '', '', '', '', '']);
    p.fechar();
  });

  it('uma nova consulta feita depois de Limpar não é sobrescrita pela resposta antiga', async () => {
    const antiga = deferred();
    const p = await abrir({ 3000: antiga });
    p.preencher([1, 2, 3, 4, 5, 60]);
    p.digitarConcurso(3000);
    p.$('#conf-enviar').click();
    await tick();
    p.$('#conf-limpar').click();

    p.preencher([1, 13, 32, 36, 43, 60]);
    p.digitarConcurso(3001);
    p.$('#conf-enviar').click();
    await esperar(() => p.resultado().includes('Concurso 3001'));
    assert.match(p.resultado(), /^Sena! 6 acertos/);

    antiga.resolve(ok(3000));
    await tick(30);
    assert.match(p.resultado(), /Concurso 3001/);
    assert.doesNotMatch(p.resultado(), /Concurso 3000/);
    assert.equal(p.$('#conf-enviar').disabled, false);
    p.fechar();
  });
});

describe('#conferidor — campo "Número do concurso"', () => {
  it('é um campo numérico simples, sem datalist, com o concurso mais recente preenchido', async () => {
    const p = await abrir();
    const campo = p.$('#conf-concurso');
    assert.equal(p.document.querySelector('datalist'), null);
    assert.equal(campo.hasAttribute('list'), false);
    assert.equal(campo.getAttribute('inputmode'), 'numeric');
    assert.equal(campo.value, '3094');
    p.fechar();
  });

  it('Limpar zera dezenas e mensagem, mas mantém o número do concurso digitado', async () => {
    const p = await abrir();
    p.preencher([22, 23, 36, 40, 52, 1]);
    p.digitarConcurso(3000);
    p.$('#conf-enviar').click();
    await esperar(() => p.resultado().startsWith('Quina!'));

    p.$('#conf-limpar').click();
    assert.deepEqual(p.dezenas.map((d) => d.value), ['', '', '', '', '', '']);
    assert.equal(p.resultado(), MSG_INICIAL);
    assert.equal(p.$('#conf-concurso').value, '3000');
    assert.equal(p.document.activeElement, p.dezenas[0]);
    p.fechar();
  });

  it('recusa números que não sejam inteiros positivos', async () => {
    const p = await abrir();
    p.preencher([1, 2, 3, 4, 5, 6]);
    for (const invalido of ['0', '-5', '1.5', '123456', '']) {
      p.digitarConcurso(invalido);
      p.$('#conf-enviar').click();
      await tick(10);
      assert.match(p.resultado(), /^Informe o número de um concurso/, `valor ${JSON.stringify(invalido)}`);
    }
    assert.equal(p.concursosBuscados().length, 0);
    p.fechar();
  });
});

describe('#conferidor — Bloco B (últimos 3 sorteios)', () => {
  it('pede 3 concursos à API e exibe só os 3 mais recentes, do mais novo ao mais antigo, cada um com seu botão', async () => {
    const p = await abrir();
    assert.ok(p.chamadas.includes('/api/sorteios?n=3'));
    assert.equal(p.$('#titulo-bloco-b').textContent, 'Últimos 3 sorteios');
    assert.equal(p.document.querySelectorAll('#lista-resultados .draw').length, 3);
    assert.equal(p.document.querySelectorAll('#lista-resultados .draw .ball').length, 18);
    assert.equal(p.botoesSorteio().length, 3);
    assert.deepEqual(p.cabecalhos().map((c) => c.split(' ')[1]), ['3094', '3093', '3092']);
    p.fechar();
  });
});

describe('#conferidor — datas dos sorteios', () => {
  it('exibe no Bloco B a data real de cada concurso, vinda da API', async () => {
    const p = await abrir();
    assert.deepEqual(p.cabecalhos(), ULTIMOS.map((n) => `Concurso ${n} ${DATAS[n]}`));
    assert.equal(p.document.querySelector('#lista-resultados time').getAttribute('datetime'), '2026-12-03');
    p.fechar();
  });

  it('não exibe datas inexistentes ou fora do formato dd/mm/aaaa', async () => {
    const p = await abrir({}, { datas: { ...DATAS, 3093: '31/02/2026', 3092: '2026-11-29' } });
    assert.deepEqual(p.cabecalhos(), ['Concurso 3094 03/12/2026', 'Concurso 3093', 'Concurso 3092']);
    p.fechar();
  });

  it('o JSON estático de reserva tem 3 concursos consecutivos, com datas reais e decrescentes', () => {
    const bruto = /<script type="application\/json" id="dados-resultados">([\s\S]*?)<\/script>/.exec(HTML)[1];
    const { concursos } = JSON.parse(bruto);
    assert.equal(concursos.length, 3);
    const ms = concursos.map((c) => {
      const [, d, m, a] = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(c.data);
      const t = Date.UTC(Number(a), Number(m) - 1, Number(d));
      assert.equal(new Date(t).getUTCDate(), Number(d), `data inexistente: ${c.data}`);
      return t;
    });
    concursos.forEach((c, i) => {
      if (i) assert.equal(c.concurso, concursos[i - 1].concurso - 1, 'concursos consecutivos');
      if (i) assert.ok(ms[i] < ms[i - 1], 'datas em ordem decrescente');
      if (i) assert.ok(ms[i - 1] - ms[i] <= 4 * 86400000, 'Mega-Sena sorteia ao menos 2 vezes por semana');
      assert.equal(new Set(c.dezenas).size, 6);
    });
  });
});
