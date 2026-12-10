# Carrega SENAMATCH_SECRET de um arquivo de texto (por padrão ~/.segredo_tmp) para a sessão atual do terminal.
# Uso (precisa de `source`, para a variável ficar na sua janela):
#     source tools/carregar_segredo.sh [arquivo]
# O arquivo pode ter só o valor ou a linha  SENAMATCH_SECRET = "valor"  (aspas simples ou duplas, ou nenhuma).
# Só imprime o tamanho do valor, nunca o valor. Não apaga o arquivo: apague-o você depois (shred -u arquivo).

_arquivo="${1:-$HOME/.segredo_tmp}"
unset SENAMATCH_SECRET
if [ ! -f "$_arquivo" ]; then
  echo "ERRO: arquivo $_arquivo não existe. Crie-o com o editor antes (xed $_arquivo)."
else
  if grep -q '^[[:space:]]*SENAMATCH_SECRET' "$_arquivo"; then
    _linha="$(grep -m1 '^[[:space:]]*SENAMATCH_SECRET' "$_arquivo" | sed -E 's/^[^=]*=//')"
  else
    _linha="$(head -1 "$_arquivo")"
  fi
  # tira CR, espaços e aspas nas pontas
  SENAMATCH_SECRET="$(printf '%s' "$_linha" | tr -d '\r' | sed -E "s/^[[:space:]]*//; s/[[:space:]]*\$//; s/^[\"']//; s/[\"']\$//")"
  if [ -n "$SENAMATCH_SECRET" ]; then
    export SENAMATCH_SECRET
    echo "OK: segredo carregado (${#SENAMATCH_SECRET} caracteres)."
  else
    unset SENAMATCH_SECRET
    echo "ERRO: não encontrei o valor no arquivo (VAZIO)."
  fi
fi
unset _arquivo _linha
