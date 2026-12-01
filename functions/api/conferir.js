// Cloudflare Pages Function: confere o desempenho histórico do catálogo de lotes (D1, binding `DB`) contra um sorteio.
// GET /api/conferir?concurso=3000           -> usa as 6 dezenas oficiais do concurso (API da Caixa, functions/_lib/caixa.js)
// GET /api/conferir?dezenas=05,12,23,34,45,56 -> exatamente 6 dezenas distintas entre 01 e 60
// Resposta: { ok, origem, concurso: { numero, data } | null, dezenas, placar: [Sena, Quina, Quadra] }
//   cada faixa: { acertos, nome, lotes, jogos_premiados, amostra } onde
//   - lotes: lotes disponíveis cujo MELHOR jogo fez exatamente essa quantidade de acertos (cada lote conta uma vez);
//   - jogos_premiados: quantidade de jogos (de qualquer lote disponível) com exatamente essa quantidade de acertos;
//   - amostra: até 5 números de lotes da faixa. Os jogos montados jamais saem desta rota.
//
// Custo: o catálogo tem milhões de lotes, e trazer a coluna `jogos` de todos eles (mesmo em faixas de numero)
// estoura os 128 MB de RAM do Worker. Por isso o filtro "o lote tem alguma chance de Quadra/Quina/Sena?" é feito
// pelo próprio D1 (SQLite), que não tem esse limite: só os lotes candidatos (com jogos) chegam ao Worker. O
// resultado é guardado em cache (Cache API) por alguns minutos.

import { buscarConcurso } from '../_lib/caixa.js';
import { lerDezenas, mascaraDeDezenas } from '../_lib/dezenas.js';

const FAIXAS = [
  { acertos: 6, nome: 'Sena' },
  { acertos: 5, nome: 'Quina' },
  { acertos: 4, nome: 'Quadra' },
];
const TAMANHO_AMOSTRA = 5;
const CACHE_SEGUNDOS = 300;

const json = (obj, status = 200, cache = 'no-store') =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': cache },
  });

const erro = (mensagem, status) => json({ ok: false, erro: mensagem }, status);

// Um lote só pode ter Quadra, Quina ou Sena se tiver, entre suas dezenas, pelo menos 4 das 6 sorteadas ao mesmo
// tempo. Isso equivale a conter pelo menos uma das C(6,4) = 15 combinações de 4 dezenas do sorteio. Cada
// combinação vira uma máscara de 60 bits (1 bit por dezena 01-60); o lote é candidato se (mascara_bits & máscara)
// reproduzir a própria máscara para alguma delas.
function mascarasDeQuatroDezenas(dezenas) {
  const mascaras = [];
  for (let a = 0; a < dezenas.length; a++)
    for (let b = a + 1; b < dezenas.length; b++)
      for (let c = b + 1; c < dezenas.length; c++)
        for (let d = c + 1; d < dezenas.length; d++)
          mascaras.push(mascaraDeDezenas([dezenas[a], dezenas[b], dezenas[c], dezenas[d]]));
  return mascaras;
}

// mascara_bits tem 60 bits, mais que os 53 bits exatos de um Number: as máscaras são ligadas como texto e
// convertidas com CAST(... AS INTEGER) dentro do SQL (como já faz /api/lotes), em vez de perder precisão em JS.
function sqlCandidatos(quantidadeMascaras) {
  const condicoes = Array.from({ length: quantidadeMascaras }, (_, i) => {
    const p = i + 1;
    return `(mascara_bits & CAST(?${p} AS INTEGER)) = CAST(?${p} AS INTEGER)`;
  }).join(' OR ');
  return `SELECT numero, jogos FROM lotes WHERE status = 'disponivel' AND (${condicoes})`;
}

function contarAcertos(jogo, mascara) {
  let acertos = 0;
  for (const dezena of jogo) if ((mascara >> BigInt(dezena - 1)) & 1n) acertos++;
  return acertos;
}

export async function conferirCatalogo(db, dezenas) {
  const mascara = mascaraDeDezenas(dezenas);
  const mascaras = mascarasDeQuatroDezenas(dezenas).map((m) => m.toString());
  const { results } = await db.prepare(sqlCandidatos(mascaras.length)).bind(...mascaras).all();

  const placar = new Map(FAIXAS.map((f) => [f.acertos, { ...f, lotes: 0, jogos_premiados: 0, amostra: [] }]));
  for (const linha of results) {
    let melhor = 0;
    for (const jogo of JSON.parse(linha.jogos)) {
      const acertos = contarAcertos(jogo, mascara);
      if (acertos < 4) continue;
      placar.get(acertos).jogos_premiados += 1;
      if (acertos > melhor) melhor = acertos;
    }
    if (melhor >= 4) {
      const faixa = placar.get(melhor);
      faixa.lotes += 1;
      faixa.amostra.push(linha.numero);
    }
  }
  for (const faixa of placar.values()) faixa.amostra = faixa.amostra.sort((a, b) => a - b).slice(0, TAMANHO_AMOSTRA);
  return [...placar.values()];
}

async function resolverDezenas(params, buscador) {
  const concurso = params.get('concurso');
  const dezenas = params.get('dezenas');
  if ((concurso === null) === (dezenas === null)) return { erro: erro('Informe apenas concurso ou dezenas.', 400) };

  if (concurso !== null) {
    if (!/^\d{1,5}$/.test(concurso) || Number(concurso) < 1) return { erro: erro('Número de concurso inválido.', 400) };
    let sorteio;
    try {
      sorteio = await buscarConcurso(Number(concurso), buscador);
    } catch (e) {
      if (e?.status >= 400 && e.status < 500) return { erro: erro('Concurso não encontrado.', 404) };
      // A Caixa responde 500 (e não 404) para concurso inexistente: só é "não encontrado" se for posterior ao último
      const ultimo = await buscarConcurso(null, buscador).catch(() => null);
      return ultimo && Number(concurso) > ultimo.numero
        ? { erro: erro('Concurso não encontrado.', 404) }
        : { erro: erro('Não foi possível consultar a Caixa agora.', 502) };
    }
    if (!sorteio) return { erro: erro('Não foi possível consultar a Caixa agora.', 502) };
    return { origem: 'concurso', concurso: { numero: sorteio.numero, data: sorteio.data }, dezenas: sorteio.dezenas };
  }

  const lista = lerDezenas(dezenas);
  if (!lista || lista.length !== 6) return { erro: erro('Informe 6 dezenas distintas entre 01 e 60, separadas por vírgula.', 400) };
  return { origem: 'dezenas', concurso: null, dezenas: lista };
}

export async function onRequestGet({ request, env, waitUntil }, buscador = fetch) {
  const params = new URL(request.url).searchParams;
  const origem = await resolverDezenas(params, buscador);
  if (origem.erro) return origem.erro;
  if (!env?.DB) return erro('Catálogo indisponível no momento.', 503);

  // Cache por sorteio: o mesmo concurso ou as mesmas dezenas repetem a mesma varredura do catálogo
  const chave = new Request(`https://cache.senamatch.local/conferir?d=${origem.dezenas.join(',')}`);
  const cache = typeof caches !== 'undefined' ? caches.default : null;
  const guardado = cache && (await cache.match(chave));
  let placar = guardado ? await guardado.json() : null;
  if (!placar) {
    try {
      placar = await conferirCatalogo(env.DB, origem.dezenas);
    } catch {
      return erro('Não foi possível conferir o catálogo agora. Tente novamente em instantes.', 503);
    }
    if (cache && waitUntil) waitUntil(cache.put(chave, json(placar, 200, `public, max-age=${CACHE_SEGUNDOS}`)));
  }
  return json({ ok: true, ...origem, placar }, 200, `public, max-age=${CACHE_SEGUNDOS}`);
}

export async function onRequest(contexto) {
  if (contexto.request.method === 'GET') return onRequestGet(contexto);
  return new Response(JSON.stringify({ ok: false, erro: 'Método não permitido.' }), {
    status: 405,
    headers: { 'Content-Type': 'application/json; charset=utf-8', Allow: 'GET', 'Cache-Control': 'no-store' },
  });
}
