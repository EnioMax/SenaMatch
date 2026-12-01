// Cloudflare Pages Function: consulta segura do catálogo privado de lotes (functions/_data/lotes_catalogo.js).
// O catálogo é empacotado no código do servidor e nunca é servido como arquivo estático.
// GET /api/lotes?numero=N          -> { ok, lote: { numero, dezenas_unicas, hash_sha256 } }
// GET /api/lotes?dezenas=05,12,23  -> até 6 dezenas. Se algum lote contém todas:
//   { ok, match_exato: true, total, lotes: [{ numero, acertos, total_pedidas }] }
//   senão, os 10 lotes com mais dezenas em comum (acertos > 0), do maior para o menor, com match_exato: false.
// Com o binding D1 `DB`, a consulta usa a tabela `lotes` (status = 'disponivel'); sem ele, usa o catálogo JSON.
// Os jogos montados (campo "jogos") jamais saem desta rota: só são liberados depois da compra.

// Módulo JS (não JSON): `with { type: 'json' }` quebra o esbuild do Pages e o import sem atributo quebra o Node.
import catalogo from '../_data/lotes_catalogo.js';

const MAX_DEZENAS = 6;
const MAX_SUGESTOES = 10;
const MAX_EXATOS_D1 = 1000;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
  });

const erro = (mensagem, status) => json({ ok: false, erro: mensagem }, status);

export function lerDezenas(texto) {
  const partes = texto.split(',').map((p) => p.trim());
  if (partes.length > MAX_DEZENAS || partes.some((p) => !/^\d{1,2}$/.test(p))) return null;
  const dezenas = [...new Set(partes.map(Number))];
  return dezenas.every((d) => d >= 1 && d <= 60) ? dezenas.sort((a, b) => a - b) : null;
}

export function consultar(lotes, params) {
  const numero = params.get('numero');
  const dezenas = params.get('dezenas');
  if ((numero === null) === (dezenas === null)) return erro('Informe apenas numero ou dezenas.', 400);

  if (numero !== null) {
    if (!/^\d{1,7}$/.test(numero) || Number(numero) < 1) return erro('Número de lote inválido.', 400);
    const lote = lotes.find((l) => l.numero === Number(numero));
    if (!lote) return erro('Lote não encontrado.', 404);
    return json({ ok: true, lote: { numero: lote.numero, dezenas_unicas: lote.dezenas_unicas, hash_sha256: lote.hash_sha256 } });
  }

  const lista = lerDezenas(dezenas);
  if (!lista) return erro(`Informe de 1 a ${MAX_DEZENAS} dezenas entre 01 e 60, separadas por vírgula.`, 400);
  const pontuados = lotes
    .map((l) => ({ numero: l.numero, acertos: lista.filter((d) => l.dezenas_unicas.includes(d)).length, total_pedidas: lista.length }))
    .filter((l) => l.acertos > 0);
  const exatos = pontuados.filter((l) => l.acertos === lista.length);
  if (exatos.length > 0) return json({ ok: true, match_exato: true, total: exatos.length, lotes: exatos });
  if (pontuados.length === 0) return erro('Nenhum lote compatível.', 404);
  const top = pontuados.sort((a, b) => b.acertos - a.acertos || a.numero - b.numero).slice(0, MAX_SUGESTOES);
  return json({ ok: true, match_exato: false, total: top.length, lotes: top });
}

// mascara_bits tem 60 bits (dezena d liga o bit d - 1), mais que os 53 bits exatos de um Number.
export function mascaraDeDezenas(dezenas) {
  return dezenas.reduce((m, d) => m | (1n << BigInt(d - 1)), 0n);
}

const lerDezenasUnicas = (texto) => texto.split(',').map(Number);

export async function consultarD1(db, params) {
  const numero = params.get('numero');
  const dezenas = params.get('dezenas');
  if ((numero === null) === (dezenas === null)) return erro('Informe apenas numero ou dezenas.', 400);

  if (numero !== null) {
    if (!/^\d{1,7}$/.test(numero) || Number(numero) < 1) return erro('Número de lote inválido.', 400);
    const lote = await db
      .prepare("SELECT numero, dezenas_unicas, hash_sha256 FROM lotes WHERE status = 'disponivel' AND numero = ?")
      .bind(Number(numero))
      .first();
    if (!lote) return erro('Lote não encontrado.', 404);
    return json({ ok: true, lote: { numero: lote.numero, dezenas_unicas: lerDezenasUnicas(lote.dezenas_unicas), hash_sha256: lote.hash_sha256 } });
  }

  const lista = lerDezenas(dezenas);
  if (!lista) return erro(`Informe de 1 a ${MAX_DEZENAS} dezenas entre 01 e 60, separadas por vírgula.`, 400);
  // A máscara vai como texto decimal: o D1 recebe números JS como ponto flutuante e perderia bits.
  const mascaraBusca = mascaraDeDezenas(lista).toString();
  const { results: exatos } = await db
    .prepare(
      `SELECT numero FROM lotes WHERE status = 'disponivel' AND (mascara_bits & CAST(? AS INTEGER)) = CAST(? AS INTEGER) ORDER BY numero LIMIT ${MAX_EXATOS_D1}`,
    )
    .bind(mascaraBusca, mascaraBusca)
    .all();
  if (exatos.length > 0) {
    const lotes = exatos.map((l) => ({ numero: l.numero, acertos: lista.length, total_pedidas: lista.length }));
    return json({ ok: true, match_exato: true, total: lotes.length, lotes });
  }

  // Sem popcount no SQLite: soma o bit de cada dezena pedida (deslocamentos literais, já validados como 1..60).
  const acertosSql = lista.map((d) => `((mascara_bits >> ${d - 1}) & 1)`).join(' + ');
  const { results: top } = await db
    .prepare(
      `SELECT numero, ${acertosSql} AS acertos FROM lotes WHERE status = 'disponivel' AND (mascara_bits & CAST(? AS INTEGER)) != 0 ORDER BY acertos DESC, numero ASC LIMIT ${MAX_SUGESTOES}`,
    )
    .bind(mascaraBusca)
    .all();
  if (top.length === 0) return erro('Nenhum lote compatível.', 404);
  const lotes = top.map((l) => ({ numero: l.numero, acertos: l.acertos, total_pedidas: lista.length }));
  return json({ ok: true, match_exato: false, total: lotes.length, lotes });
}

export async function onRequestGet({ request, env }) {
  const params = new URL(request.url).searchParams;
  return env?.DB ? consultarD1(env.DB, params) : consultar(catalogo, params);
}

export async function onRequest(contexto) {
  if (contexto.request.method === 'GET') return onRequestGet(contexto);
  return new Response(JSON.stringify({ ok: false, erro: 'Método não permitido.' }), {
    status: 405,
    headers: { 'Content-Type': 'application/json; charset=utf-8', Allow: 'GET', 'Cache-Control': 'no-store' },
  });
}
