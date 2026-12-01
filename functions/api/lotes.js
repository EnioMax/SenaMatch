// Cloudflare Pages Function: consulta segura do catálogo privado de lotes (functions/_data/lotes_catalogo.json).
// O JSON é empacotado no código do servidor e nunca é servido como arquivo estático.
// GET /api/lotes?numero=N          -> { ok, lote: { numero, dezenas_unicas, hash_sha256 } }
// GET /api/lotes?dezenas=05,12,23  -> { ok, total, lotes: [números dos lotes que contêm todas as dezenas] }
// Os jogos montados (campo "jogos") jamais saem desta rota: só são liberados depois da compra.

import catalogo from '../_data/lotes_catalogo.json' with { type: 'json' };

const MAX_DEZENAS = 10;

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
  const compativeis = lotes.filter((l) => lista.every((d) => l.dezenas_unicas.includes(d))).map((l) => l.numero);
  if (compativeis.length === 0) return erro('Nenhum lote compatível.', 404);
  return json({ ok: true, total: compativeis.length, lotes: compativeis });
}

export async function onRequestGet({ request }) {
  return consultar(catalogo, new URL(request.url).searchParams);
}

export async function onRequest(contexto) {
  if (contexto.request.method === 'GET') return onRequestGet(contexto);
  return new Response(JSON.stringify({ ok: false, erro: 'Método não permitido.' }), {
    status: 405,
    headers: { 'Content-Type': 'application/json; charset=utf-8', Allow: 'GET', 'Cache-Control': 'no-store' },
  });
}
