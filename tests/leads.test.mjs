import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, it } from 'node:test';
import { onRequest, onRequestPost, validarLead } from '../functions/api/leads.js';

const ENV = { TRELLO_KEY: 'k', TRELLO_TOKEN: 't', TRELLO_LIST_ID: 'lista1' };
const LEAD = { nome: 'Maria Silva', email: 'Maria@Exemplo.com', whatsapp: '(11) 91234-5678', maior18: true, consentimento: true, origem: 'landing-simulador' };

const pedido = (corpo, headers = {}) =>
  new Request('https://site.test/api/leads', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: typeof corpo === 'string' ? corpo : JSON.stringify(corpo),
  });

describe('validarLead', () => {
  it('normaliza e aceita um lead válido', () => {
    const { lead, erro } = validarLead({ ...LEAD, whatsapp: '+55 (11) 91234-5678' });
    assert.equal(erro, undefined);
    assert.equal(lead.email, 'maria@exemplo.com');
    assert.equal(lead.whatsapp, '11912345678');
  });
  it('recusa campos inválidos, menores de idade e consentimento que não seja booleano', () => {
    assert.equal(validarLead({ ...LEAD, nome: ' ' }).erro, 'nome');
    assert.equal(validarLead({ ...LEAD, email: 'x@y' }).erro, 'email');
    assert.equal(validarLead({ ...LEAD, whatsapp: '123' }).erro, 'whatsapp');
    assert.equal(validarLead({ ...LEAD, maior18: false }).erro, 'maior18');
    assert.equal(validarLead({ ...LEAD, consentimento: 'true' }).erro, 'consentimento');
    assert.equal(validarLead(null).erro, 'nome');
  });
  it('trata o consentimento de comunicações como opcional', () => {
    assert.equal(validarLead({ ...LEAD, consentimento: false }).lead.consentimento, false);
    assert.equal(validarLead({ ...LEAD, consentimento: undefined }).lead.consentimento, false);
    assert.equal(validarLead(LEAD).lead.consentimento, true);
  });
  it('tira quebras de linha para não injetar Markdown no cartão', () => {
    assert.equal(validarLead({ ...LEAD, nome: 'Ana\n**Status:** pago' }).lead.nome, 'Ana **Status:** pago');
  });
  it('normaliza o UTM e descarta caracteres que injetariam Markdown ou e-mail', () => {
    const utm = { source: ' Instagram ', medium: 'cpc\n**Status:** pago', campaign: 'x@y.com' };
    assert.deepEqual(validarLead({ ...LEAD, utm }).lead.utm, { source: 'instagram', medium: 'cpcstatus pago', campaign: 'xy.com' });
    assert.equal(validarLead({ ...LEAD, utm: { source: 'a'.repeat(100) } }).lead.utm.source.length, 60);
  });
  it('não cria o UTM quando ausente, vazio ou com formato inválido', () => {
    for (const utm of [undefined, {}, { source: '  ', medium: '@@' }, 'instagram', null]) {
      assert.equal('utm' in validarLead({ ...LEAD, utm }).lead, false);
    }
  });
});

describe('POST /api/leads', () => {
  const original = globalThis.fetch;
  let chamadas;
  let cartoes;
  beforeEach(() => {
    chamadas = [];
    cartoes = [];
    globalThis.fetch = async (url, init = {}) => {
      chamadas.push({ url: String(url), init });
      let corpo = { id: 'novo' };
      if (String(url).includes('/lists/')) corpo = { idBoard: 'quadro1' };
      else if (String(url).includes('/boards/')) corpo = cartoes;
      return new Response(JSON.stringify(corpo), { status: 200 });
    };
  });
  afterEach(() => { globalThis.fetch = original; });

  it('cria o cartão no Trello com autenticação por cabeçalho, sem segredo na URL', async () => {
    const r = await onRequestPost({ request: pedido(LEAD), env: ENV });
    assert.equal(r.status, 200);
    assert.deepEqual(await r.json(), { ok: true });
    const criar = chamadas.find((c) => c.init.method === 'POST');
    const dados = JSON.parse(criar.init.body);
    assert.equal(dados.idList, 'lista1');
    assert.match(dados.desc, /\*\*E-mail:\*\* maria@exemplo\.com\n/);
    assert.equal(dados.name, 'Maria Silva · acesso plataforma / lote de teste');
    assert.match(dados.desc, /\*\*Status:\*\* acesso plataforma \/ lote de teste pendente/);
    assert.match(criar.init.headers.Authorization, /oauth_consumer_key="k", oauth_token="t"/);
    assert.ok(chamadas.every((c) => !c.url.includes('token=') && !c.url.includes('key=')));
  });
  it('grava o UTM no cartão e não o confunde com e-mail ou WhatsApp de outro lead', async () => {
    const utm = { source: 'Instagram', medium: 'cpc', campaign: 'mega-virada' };
    await onRequestPost({ request: pedido({ ...LEAD, utm }), env: ENV });
    const dados = JSON.parse(chamadas.find((c) => c.init.method === 'POST').init.body);
    assert.match(dados.desc, /\*\*Origem:\*\* landing-simulador\n\*\*UTM:\*\* source=instagram · medium=cpc · campaign=mega-virada\n/);

    chamadas.length = 0;
    cartoes = [{ desc: '**E-mail:** outra@pessoa.com\n**UTM:** source=whatsapp · medium=- · campaign=-\n' }];
    await onRequestPost({ request: pedido({ ...LEAD, utm: { source: 'whatsapp' } }), env: ENV });
    assert.ok(chamadas.some((c) => c.init.method === 'POST'));
  });
  it('sem UTM, o cartão não ganha a linha de UTM', async () => {
    await onRequestPost({ request: pedido(LEAD), env: ENV });
    const dados = JSON.parse(chamadas.find((c) => c.init.method === 'POST').init.body);
    assert.doesNotMatch(dados.desc, /UTM/);
  });
  it('consulta o quadro inteiro, inclusive cartões arquivados', async () => {
    await onRequestPost({ request: pedido(LEAD), env: ENV });
    assert.ok(chamadas.some((c) => c.url.includes('/boards/quadro1/cards/all')));
  });
  it('não duplica o lead do mesmo e-mail', async () => {
    cartoes = [{ desc: '**Nome:** X\n**E-mail:** maria@exemplo.com\n**WhatsApp:** 1' }];
    const r = await onRequestPost({ request: pedido(LEAD), env: ENV });
    assert.equal(r.status, 200);
    assert.ok(!chamadas.some((c) => c.init.method === 'POST'));
  });
  it('reconhece o e-mail mesmo que o Trello reformate o texto do cartão', async () => {
    for (const desc of [
      '**E-mail:** [maria@exemplo.com](mailto:maria@exemplo.com)\r\n**WhatsApp:** 2',
      'Nome: X\r\nE-mail: MARIA@EXEMPLO.COM\r\n',
      '**E-mail:** <maria@exemplo.com>',
    ]) {
      chamadas.length = 0;
      cartoes = [{ desc }];
      await onRequestPost({ request: pedido(LEAD), env: ENV });
      assert.ok(!chamadas.some((c) => c.init.method === 'POST'), desc);
    }
  });
  it('não duplica o mesmo WhatsApp com outro e-mail', async () => {
    cartoes = [{ desc: '**E-mail:** outra@pessoa.com\n**WhatsApp:** 11912345678\n' }];
    await onRequestPost({ request: pedido(LEAD), env: ENV });
    assert.ok(!chamadas.some((c) => c.init.method === 'POST'));
  });
  it('trata variações do mesmo Gmail como a mesma pessoa', async () => {
    cartoes = [{ desc: '**E-mail:** eniomax@gmail.com\n**WhatsApp:** 81999990000\n' }];
    await onRequestPost({ request: pedido({ ...LEAD, email: 'enio.max+teste@gmail.com', whatsapp: '(81) 98888-7777' }), env: ENV });
    assert.ok(!chamadas.some((c) => c.init.method === 'POST'));
  });
  it('cria cartão para pessoa nova, sem confundir e-mails parecidos', async () => {
    cartoes = [{ desc: '**E-mail:** maria@exemplo.com\n**WhatsApp:** 11900000000\n' }];
    const r = await onRequestPost({ request: pedido({ ...LEAD, email: 'ria@exemplo.com', whatsapp: '(21) 98888-7777' }), env: ENV });
    assert.equal(r.status, 200);
    assert.ok(chamadas.some((c) => c.init.method === 'POST'));
  });
  it('responde 400 para dados inválidos e não chama o Trello', async () => {
    const r = await onRequestPost({ request: pedido({ ...LEAD, maior18: false }), env: ENV });
    assert.equal(r.status, 400);
    assert.equal(chamadas.length, 0);
  });
  it('ignora robôs que preenchem o campo isca', async () => {
    const r = await onRequestPost({ request: pedido({ ...LEAD, site: 'http://spam' }), env: ENV });
    assert.equal(r.status, 200);
    assert.equal(chamadas.length, 0);
  });
  it('aceita as origens configuradas, sem aceitar domínios parecidos ou origem ausente', async () => {
    const env = { ...ENV, ALLOWED_ORIGIN: 'https://senamatch.pages.dev, https://senamatch.com.br' };
    for (const origem of ['https://senamatch.pages.dev', 'https://senamatch.com.br']) {
      const r = await onRequestPost({ request: pedido(LEAD, { Origin: origem }), env });
      assert.equal(r.status, 200);
    }
    chamadas.length = 0;
    for (const origem of ['https://senamatch.com.br.evil.test', 'http://senamatch.com.br', 'null']) {
      const r = await onRequestPost({ request: pedido(LEAD, { Origin: origem }), env });
      assert.equal(r.status, 403);
    }
    assert.equal((await onRequestPost({ request: pedido(LEAD), env })).status, 403);
    assert.equal(chamadas.length, 0);
  });
  it('mantém compatibilidade com uma única origem configurada', async () => {
    const env = { ...ENV, ALLOWED_ORIGIN: 'https://senamatch.pages.dev' };
    assert.equal((await onRequestPost({ request: pedido(LEAD, { Origin: 'https://senamatch.pages.dev' }), env })).status, 200);
    assert.equal((await onRequestPost({ request: pedido(LEAD, { Origin: 'https://senamatch.com.br' }), env })).status, 403);
  });
  it('recusa origem diferente, formato errado e corpo grande', async () => {
    const env = { ...ENV, ALLOWED_ORIGIN: 'https://senamatch.pages.dev' };
    assert.equal((await onRequestPost({ request: pedido(LEAD, { Origin: 'https://outro.com' }), env })).status, 403);
    const texto = new Request('https://site.test/api/leads', { method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: 'x' });
    assert.equal((await onRequestPost({ request: texto, env: ENV })).status, 415);
    assert.equal((await onRequestPost({ request: pedido('x'.repeat(3000)), env: ENV })).status, 413);
    assert.equal((await onRequestPost({ request: pedido('{quebrado'), env: ENV })).status, 400);
  });
  it('falha com 500 sem configuração e 502 se o Trello recusar', async () => {
    assert.equal((await onRequestPost({ request: pedido(LEAD), env: {} })).status, 500);
    globalThis.fetch = async () => new Response('{}', { status: 401 });
    assert.equal((await onRequestPost({ request: pedido(LEAD), env: ENV })).status, 502);
  });
  it('outros métodos retornam 405', async () => {
    assert.equal(onRequest().status, 405);
  });
});
