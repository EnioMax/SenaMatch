// Cloudflare Pages Function: GET /api/catalogo -> identifica o catálogo carregado no D1 (tabela `catalogo_meta`).
// Resposta: { ok, id_catalogo, regras_versao, total_lotes, total_jogos, completa, amostra_sha256, carregado_em }.
// Serve para conferir, sem expor jogos, se o site usa o mesmo catálogo do app (o "ID do conjunto" do Streamlit).
// Sem D1 ou sem a tabela preenchida responde 503: nunca recorre ao catálogo de demonstração.

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
  });

export async function consultarCatalogo(db) {
  let meta;
  try {
    meta = await db
      .prepare('SELECT id_catalogo, regras_versao, total_lotes, total_jogos, completa, amostra_sha256, carregado_em FROM catalogo_meta WHERE id = 1')
      .first();
  } catch {
    return json({ ok: false, erro: 'Catálogo não identificado.' }, 503);
  }
  if (!meta) return json({ ok: false, erro: 'Catálogo não identificado.' }, 503);
  return json({
    ok: true,
    id_catalogo: meta.id_catalogo,
    regras_versao: meta.regras_versao,
    total_lotes: meta.total_lotes,
    total_jogos: meta.total_jogos,
    completa: meta.completa === 1,
    amostra_sha256: meta.amostra_sha256,
    carregado_em: meta.carregado_em,
  });
}

export async function onRequestGet({ env }) {
  if (!env?.DB) return json({ ok: false, erro: 'Catálogo indisponível no momento.' }, 503);
  return consultarCatalogo(env.DB);
}

export async function onRequest(contexto) {
  if (contexto.request.method === 'GET') return onRequestGet(contexto);
  return new Response(JSON.stringify({ ok: false, erro: 'Método não permitido.' }), {
    status: 405,
    headers: { 'Content-Type': 'application/json; charset=utf-8', Allow: 'GET', 'Cache-Control': 'no-store' },
  });
}
