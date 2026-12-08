-- Relatos de erro enviados pelo portal. Não guarda IP, navegador nem qualquer identificador de quem enviou.
CREATE TABLE IF NOT EXISTS relatos (
  id          TEXT PRIMARY KEY,          -- aleatório (crypto.randomUUID)
  recebido_em TEXT NOT NULL,             -- ISO 8601, UTC
  pagina      TEXT NOT NULL DEFAULT '',  -- endereço ou nome da página (até 300 caracteres)
  oque        TEXT NOT NULL,             -- o que está errado (até 2000 caracteres), com e-mail, CPF e telefone mascarados
  fonte       TEXT NOT NULL DEFAULT '',  -- link da fonte oficial (só http/https, até 500 caracteres)
  mascarado   INTEGER NOT NULL DEFAULT 0,-- 1 se algum dado pessoal foi mascarado
  estado      TEXT NOT NULL DEFAULT 'novo' CHECK (estado IN ('novo', 'em_analise', 'corrigido', 'nao_procede'))
);
CREATE INDEX IF NOT EXISTS relatos_estado ON relatos (estado, recebido_em);
