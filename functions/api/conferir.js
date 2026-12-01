// Cloudflare Pages Function: confere o desempenho histórico do catálogo de lotes (D1, binding `DB`) contra um sorteio.
// GET /api/conferir?concurso=3000           -> usa as 6 dezenas oficiais do concurso (API da Caixa, functions/_lib/caixa.js)
// GET /api/conferir?dezenas=05,12,23,34,45,56 -> exatamente 6 dezenas distintas entre 01 e 60
// Resposta: { ok, origem, concurso: { numero, data } | null, dezenas, placar: [Sena, Quina, Quadra] }
//   cada faixa: { acertos, nome, lotes, jogos_premiados, amostra } onde
//   - lotes: lotes disponíveis cujo MELHOR jogo fez exatamente essa quantidade de acertos (cada lote conta uma vez);
//   - jogos_premiados: quantidade de jogos (de qualquer lote disponível) com exatamente essa quantidade de acertos;
//   - amostra: até 5 números de lotes da faixa. Os jogos montados jamais saem desta rota.
//
// Custo: a consulta lê todo o catálogo. Para não estourar o tempo de uma única query no D1, a leitura é dividida em
// faixas de numero, e o resultado é guardado em cache (Cache API) por alguns minutos.

import { buscarConcurso } from '../_lib/caixa.js';
import { lerDezenas, mascaraDeDezenas } from '../_lib/dezenas.js';

const FAIXAS = [
  { acertos: 6, nome: 'Sena' },
  { acertos: 5, nome: 'Quina' },
  { acertos: 4, nome: 'Quadra' },
];
const TAMANHO_AMOSTRA = 5;
const LOTES_POR_CONSULTA = 500_000;
const CONSULTAS_SIMULTANEAS = 4;
const CACHE_SEGUNDOS = 300;

const json = (obj, status = 200, cache = 'no-store') =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': cache },
  });

const erro = (mensagem, status) => json({ ok: false, erro: mensagem }, status);

// Um lote só tem um jogo com 4+ acertos se o conjunto de dezenas do lote tiver ao menos 4 das 6 sorteadas
// (pré-filtro por mascara_bits, sem popcount no SQLite: soma o bit de cada dezena sorteada). Só os candidatos
// têm os jogos abertos e contados. NOT INDEXED força a leitura por faixa de numero (chave primária).
function sqlDaFaixa(dezenas) {
  const comuns = dezenas.map((d) => `((mascara_bits >> ${d - 1}) & 1)`).join(' + ');
  return `
WITH candidatos AS (
  SELECT numero, jogos FROM lotes NOT INDEXED
  WHERE numero BETWEEN ?3 AND ?4 AND status = 'disponivel' AND (${comuns}) >= 4
), por_jogo AS (
  SELECT c.numero,
    (SELECT COUNT(*) FROM json_each(j.value) e WHERE (CAST(?1 AS INTEGER) >> (e.value - 1)) & 1) AS acertos
  FROM candidatos c, json_each(c.jogos) j
), por_lote AS (
  SELECT numero, MAX(acertos) AS melhor,
    SUM(acertos = 4) AS q4, SUM(acertos = 5) AS q5, SUM(acertos = 6) AS q6
  FROM por_jogo WHERE acertos >= 4 GROUP BY numero
), ranqueado AS (
  SELECT numero, melhor,
    ROW_NUMBER() OVER (PARTITION BY melhor ORDER BY numero) AS pos,
    COUNT(*) OVER (PARTITION BY melhor) AS lotes_faixa,
    SUM(q4) OVER () AS jogos4, SUM(q5) OVER () AS jogos5, SUM(q6) OVER () AS jogos6
  FROM por_lote
)
SELECT numero, melhor, lotes_faixa, jogos4, jogos5, jogos6 FROM ranqueado WHERE pos <= ?2 ORDER BY melhor DESC, numero`;
}

export async function conferirCatalogo(db, dezenas) {
  const mascara = mascaraDeDezenas(dezenas).toString();
  const sql = sqlDaFaixa(dezenas);
  const maior = (await db.prepare("SELECT MAX(numero) AS maior FROM lotes WHERE status = 'disponivel'").first())?.maior ?? 0;

  const faixas = [];
  for (let inicio = 1; inicio <= maior; inicio += LOTES_POR_CONSULTA) faixas.push([inicio, inicio + LOTES_POR_CONSULTA - 1]);

  const placar = new Map(FAIXAS.map((f) => [f.acertos, { ...f, lotes: 0, jogos_premiados: 0, amostra: [] }]));
  for (let i = 0; i < faixas.length; i += CONSULTAS_SIMULTANEAS) {
    const resultados = await Promise.all(
      faixas.slice(i, i + CONSULTAS_SIMULTANEAS).map(([de, ate]) =>
        db.prepare(sql).bind(mascara, TAMANHO_AMOSTRA, de, ate).all(),
      ),
    );
    for (const { results } of resultados) {
      if (results.length === 0) continue;
      placar.get(4).jogos_premiados += results[0].jogos4;
      placar.get(5).jogos_premiados += results[0].jogos5;
      placar.get(6).jogos_premiados += results[0].jogos6;
      const contados = new Set();
      for (const linha of results) {
        const faixa = placar.get(linha.melhor);
        if (!contados.has(linha.melhor)) {
          contados.add(linha.melhor);
          faixa.lotes += linha.lotes_faixa;
        }
        faixa.amostra.push(linha.numero);
      }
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
