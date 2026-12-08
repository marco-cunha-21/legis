#!/usr/bin/env python3
"""Grava estadual.json: a ficha de cada uma das 27 casas, conferida à mão, mais os deputados de deputados.py.

Cada casa leva `status` (coletado, coletado com divergência, fonte identificada, não alcançado na coleta) e
`procedencia` da lista: "arquivo_bruto" quando a resposta da fonte foi gravada como veio, "pagina_sem_arquivo_bruto"
quando a página foi lida em 10/11/2026 sem cópia do arquivo, com o conteúdo resumido (deputados.py,
PAGINAS_LIDAS), e null quando nada foi coletado.

    python3 coleta/estadual/casas.py <pasta de trabalho>     # lê <pasta>/deps_tmp.json, grava <pasta>/estadual.json
"""
import argparse
import collections
import json
import os

from deputados import ARQUIVO_BRUTO, PAGINA_SEM_ARQUIVO_BRUTO, PAGINAS_LIDAS

SEATS = {'SP': 94, 'MG': 77, 'RJ': 70, 'BA': 63, 'RS': 55, 'PR': 54, 'PE': 49, 'CE': 46, 'MA': 42, 'GO': 41, 'PA': 41,
         'SC': 40, 'PB': 36, 'ES': 30, 'PI': 30, 'AL': 27}
NA = "não alcançado na coleta"
C = [
 ("AC", "Assembleia Legislativa do Estado do Acre", "https://www.al.ac.leg.br/", "https://sapl.al.ac.leg.br/", "https://sapl.al.ac.leg.br/api/",
  "https://sapl.al.ac.leg.br/api/parlamentares/legislatura/17/parlamentares/",
  "SAPL confirmado (site linka e Interlegis registra). API REST do SAPL em JSON. robots.txt do SAPL: Crawl-delay 60 s, respeitado. 24 registros ativo=True na legislatura vigente = cadeiras. 1 titular com mandato vigente por data mas ativo=False; não incluído."),
 ("AL", "Assembleia Legislativa do Estado de Alagoas", "https://www.al.al.leg.br/", "https://sapl.al.al.leg.br/", "https://sapl.al.al.leg.br/api/",
  "https://sapl.al.al.leg.br/api/parlamentares/legislatura/35/parlamentares/",
  "SAPL confirmado (Interlegis + link do site). A página do site /processo-legislativo/parlamentares exige login (não contornado). O SAPL marca 33 parlamentares como ativos (30 titulares + 3 suplentes), 6 acima das 27 cadeiras; o flag 'ativo' não é confiável aqui e nenhuma fonte oficial alcançável permitiu identificar os licenciados. Todos os 33 foram mantidos no arquivo; tratar a composição de AL como provisória."),
 ("AP", "Assembleia Legislativa do Estado do Amapá", "https://www.al.ap.leg.br/", None, None, None,
  "Domínio al.ap.leg.br registrado no Interlegis (sem SAPL registrado; sapl.al.ap.leg.br não resolve). Na coleta, o servidor encerrou a conexão, e o robots.txt barrou a leitura automática da página. Nada coletado."),
 ("AM", "Assembleia Legislativa do Estado do Amazonas", "https://www.aleam.gov.br/", "https://sapl.al.am.leg.br/", "https://sapl.al.am.leg.br/api/",
  "https://sapl.al.am.leg.br/api/parlamentares/legislatura/20/parlamentares/",
  "O site aleam.gov.br não foi alcançado da rede de coleta (recusa da própria rede, HTTP 403) e o robots.txt barrou a leitura automática da página; www.al.am.leg.br encerrou a conexão. Lista vinda do SAPL (confirmado no Interlegis): 24 ativos = cadeiras. 2 titulares com mandato vigente mas ativo=False; não incluídos. Sem cruzamento com o site."),
 ("BA", "Assembleia Legislativa do Estado da Bahia", "https://www.al.ba.gov.br/", None, None,
  "https://www.al.ba.gov.br/deputados/legislatura-atual",
  "Lido da página em 10/11/2026, sem arquivo bruto guardado. A lista publica 72 nomes, mas a seção 'Observações' da própria página registra 9 saídas. Excluídos esses, restam 63 = cadeiras. A exclusão é dedução a partir das notas da página, não um status estruturado. O conteúdo lido não traz URL de foto. Sem SAPL (Interlegis só registra domínio) e sem portal de dados abertos encontrado."),
 ("CE", "Assembleia Legislativa do Estado do Ceará", "https://www.al.ce.gov.br/", None, None,
  "https://www.al.ce.gov.br/deputados",
  "Lido da página em 10/11/2026, sem arquivo bruto guardado. A página tem a seção 'Em Exercício e Licenciados' (46) + 'Suplentes em Exercício' (8) = 54 para 46 cadeiras. A página não marca quais 8 titulares estão licenciados, por isso os 54 foram mantidos. Portal da transparência (https://transparencia.al.ce.gov.br/) tem votações nominais, mas não é portal de dados abertos. Sem SAPL."),
 ("DF", "Câmara Legislativa do Distrito Federal", "https://www.cl.df.gov.br/", None, "https://dadosabertos.cl.df.gov.br/", None,
  "cl.df.gov.br e dadosabertos.cl.df.gov.br não foram alcançados da rede de coleta (recusa da própria rede, HTTP 403), e o robots.txt dos dois barrou a leitura automática da página. cl.df.leg.br encerrou a conexão. O portal de dados abertos aparece no catálogo dataportals.org, mas não foi aberto. sapl.cl.df.leg.br não resolve. Nada coletado."),
 ("ES", "Assembleia Legislativa do Estado do Espírito Santo", "https://www.al.es.gov.br/", None, None, None,
  "al.es.leg.br redireciona para www.al.es.gov.br, que não foi alcançado da rede de coleta (recusa da própria rede, HTTP 403). O robots.txt barrou a leitura automática em todo o site, inclusive /Deputado/Lista. Sem SAPL registrado no Interlegis. Nada coletado."),
 ("GO", "Assembleia Legislativa do Estado de Goiás", "https://portal.al.go.leg.br/", None, None, None,
  "portal.al.go.leg.br e al.go.leg.br: o servidor encerrou a conexão, e o robots.txt barrou a leitura automática da página (inclusive /deputados/em-exercicio). sapl.al.go.leg.br não resolve. Nada coletado."),
 ("MA", "Assembleia Legislativa do Estado do Maranhão", "https://www.al.ma.leg.br/", None, None, None,
  "www.al.ma.leg.br e al.ma.leg.br: o servidor encerrou a conexão, e o robots.txt barrou a leitura automática da página. O host sapl.al.ma.leg.br resolve, mas também encerra a conexão e tem o mesmo robots.txt, então o SAPL não foi confirmado (o Interlegis não o registra). Nada coletado."),
 ("MT", "Assembleia Legislativa do Estado de Mato Grosso", "https://www.al.mt.gov.br/", "https://sapl.al.mt.leg.br/", "https://api.al.mt.gov.br/",
  "https://www.al.mt.gov.br/parlamento/deputados",
  "Lista lida da página em 10/11/2026, sem arquivo bruto guardado: 24 = cadeiras, com perfil e foto (storage.al.mt.gov.br). O SAPL existe e responde, mas a legislatura mais recente cadastrada é a de 2015-2018, desatualizado para parlamentares. O site linka a API https://api.al.mt.gov.br/, que não foi aberta (recusa da rede de coleta, HTTP 403). As URLs de perfil e foto foram transcritas da página lida e precisam ser conferidas com download direto."),
 ("MS", "Assembleia Legislativa do Estado de Mato Grosso do Sul", "https://al.ms.gov.br/", None, None, "https://al.ms.gov.br/",
  "A página /Deputados não abriu. A única lista oficial lida, em 10/11/2026 e sem arquivo bruto guardado, são os destinatários do formulário 'Fale com seu deputado' da página inicial: 24 nomes + partido, rótulo 'Dep. ' removido, sem perfil nem foto. Dois aparecem como 'sem partido'. O sistema legislativo é o SGPL (http://sgpl.consulta.al.ms.gov.br/sgpl-publico/), não SAPL. Sem portal de dados abertos encontrado."),
 ("MG", "Assembleia Legislativa do Estado de Minas Gerais", "https://www.almg.gov.br/", None, "https://dadosabertos.almg.gov.br/", None,
  "al.mg.leg.br redireciona para www.almg.gov.br. Na coleta, o servidor encerrou a conexão, e o robots.txt barrou a leitura automática em www.almg.gov.br e em dadosabertos.almg.gov.br (endpoint /ws/deputados/em_exercicio). O portal de dados abertos existe, mas não foi lido. Nada coletado."),
 ("PA", "Assembleia Legislativa do Estado do Pará", "https://www.alepa.pa.gov.br/", None, None,
  "https://www.alepa.pa.gov.br/Home/Page/Deputados",
  "Lido da página em 10/11/2026, sem arquivo bruto guardado. Tabela com 41 nomes e siglas = cadeiras. O conteúdo lido não traz link de perfil nem foto. Sem SAPL nem portal de dados abertos encontrados (só o Portal da Transparência)."),
 ("PB", "Assembleia Legislativa do Estado da Paraíba", "https://www.al.pb.leg.br/", "https://sapl3.al.pb.leg.br/", "https://sapl3.al.pb.leg.br/api/",
  "https://sapl3.al.pb.leg.br/api/parlamentares/legislatura/20/parlamentares/",
  "A página /deputados do site embute o sapl3.al.pb.leg.br/parlamentar. sapl.al.pb.leg.br devolve os mesmos 56 registros. O Interlegis não registra o SAPL, mas ele foi confirmado diretamente. 36 ativos = cadeiras, porém há incoerência interna: um deputado está ativo com mandato de suplente já encerrado, e 6 parlamentares têm mandato vigente com ativo=False. A contagem bate, a composição pode ter 1 erro."),
 ("PE", "Assembleia Legislativa do Estado de Pernambuco", "https://www.alepe.pe.gov.br/", None, "https://dadosabertos.alepe.pe.gov.br/",
  "https://www.alepe.pe.gov.br/parlamentares/",
  "Portal de dados abertos com API REST: /api/v1/parlamentares/ (JSON ou CSV, nome e partido), além de proposições, servidores e licitações. Foto e perfil vêm dos cartões da página /parlamentares/. 49 = cadeiras; nomes e partidos batem 100% com a API. Sem SAPL."),
 ("PI", "Assembleia Legislativa do Estado do Piauí", "https://www.al.pi.leg.br/", "https://sapl.al.pi.leg.br/", "https://sapl.al.pi.leg.br/api/",
  "https://sapl.al.pi.leg.br/api/parlamentares/legislatura/20/parlamentares/",
  "SAPL confirmado (Interlegis; o site embute o SAPL na página de parlamentares). 30 ativos = cadeiras (27 titulares + 3 suplentes). Os 12 com mandato vigente e ativo=False foram tratados como licenciados ou substituídos."),
 ("PR", "Assembleia Legislativa do Estado do Paraná", "https://www.assembleia.pr.leg.br/", None, "http://webservices.assembleia.pr.leg.br/api/public",
  "https://www.assembleia.pr.leg.br/deputados/conheca",
  "API de dados abertos documentada em https://transparencia.assembleia.pr.leg.br/servicos/dados-abertos (JSON; endpoints de proposição e norma legal; a documentação lida não lista endpoint de deputados). robots.txt: /api/ proibido no www e 10 s para robôs de IA, respeitado (1 pedido à lista). 54 cartões = cadeiras. Sem SAPL."),
 ("RJ", "Assembleia Legislativa do Estado do Rio de Janeiro", "https://www.alerj.rj.gov.br/", None, None,
  "https://www.alerj.rj.gov.br/Deputados/QuemSao",
  "Lido da página em 10/11/2026, sem arquivo bruto guardado. 70 = cadeiras, com perfil (PerfilDeputado/{id}) e foto. Nenhum link de dados abertos ou API na página (só transparência). As URLs de perfil e foto foram transcritas da página lida e precisam ser conferidas com download direto. Sem SAPL."),
 ("RN", "Assembleia Legislativa do Estado do Rio Grande do Norte", "https://www.al.rn.leg.br/", None, None, "https://www.al.rn.leg.br/",
  "Cartões de deputados da página inicial: 24 = cadeiras, com perfil e foto. O partido é publicado por extenso (ex.: 'Movimento Democrático Brasileiro') e foi mantido assim. Há o portal transparencialegislativa.al.rn.leg.br (não é API). Sem SAPL (sapl.al.rn.leg.br não resolve)."),
 ("RS", "Assembleia Legislativa do Estado do Rio Grande do Sul", "https://ww4.al.rs.gov.br/", None, None, None,
  "www.al.rs.gov.br não foi alcançado da rede de coleta (recusa da própria rede, HTTP 403). O robots.txt barrou a leitura automática em ww4.al.rs.gov.br e www.al.rs.gov.br. O Interlegis marca al.rs.leg.br como 'Fora do ar'. Nada coletado."),
 ("RO", "Assembleia Legislativa do Estado de Rondônia", "https://www.al.ro.leg.br/", "https://sapl.al.ro.leg.br/", "https://sapl.al.ro.leg.br/api/",
  "https://sapl.al.ro.leg.br/api/parlamentares/legislatura/11/parlamentares/",
  "SAPL confirmado. 24 ativos = cadeiras; os nomes batem 100% com a página https://www.al.ro.leg.br/deputados/perfil/. Portal da transparência: transparencia.al.ro.leg.br."),
 ("RR", "Assembleia Legislativa do Estado de Roraima", "https://al.rr.leg.br/", "https://sapl.al.rr.leg.br/", None,
  "https://al.rr.leg.br/deputados-estaduais-2023/",
  "O site linka sapl.al.rr.leg.br, mas a API respondeu 403 e não foi usada (respeitado). www.al.rr.leg.br tem certificado inválido, por isso foi usado al.rr.leg.br. A página da legislatura 2023 lista 25 nomes para 24 cadeiras e não indica quem é suplente ou está licenciado: coleta mantida com divergência."),
 ("SC", "Assembleia Legislativa do Estado de Santa Catarina", "https://www.alesc.sc.gov.br/", None, None,
  "https://www.alesc.sc.gov.br/deputados",
  "Lido da página em 10/11/2026, sem arquivo bruto guardado. 40 = cadeiras, com perfil. O conteúdo lido não traz URL de foto (foto nula). Sem link de dados abertos na página. Sem SAPL."),
 ("SP", "Assembleia Legislativa do Estado de São Paulo", "https://www.al.sp.gov.br/", None, "https://www.al.sp.gov.br/dados-abertos/",
  "https://www.al.sp.gov.br/repositorioDados/deputados/deputados.xml",
  "Portal de Dados Abertos com XML (deputados.xml, despesas_gabinetes.xml, partidos.xml, proposituras etc.). A página anuncia migração para CKAN (ckan.al.sp.gov.br, 'em breve'). O XML foi lido em 10/11/2026, em 4 trechos, sem arquivo bruto guardado: 94 registros com Situacao=EXE = cadeiras. O XML não tem foto e a lista HTML carrega por JavaScript, por isso foto e perfil ficaram nulos (não construídos a partir de ID). Sem SAPL."),
 ("SE", "Assembleia Legislativa do Estado de Sergipe", "https://al.se.leg.br/", None, None, "https://al.se.leg.br/",
  "Portfólio de deputados da página inicial: 24 = cadeiras, com foto (al.se.leg.br) e perfil no sistema legislativo próprio aleselegis.al.se.leg.br/spl/ (não é SAPL; o host encerrou a conexão na coleta). sapl.al.se.leg.br não resolve."),
 ("TO", "Assembleia Legislativa do Estado do Tocantins", "https://www.al.to.leg.br/", "https://sapl.al.to.leg.br/", "https://sapl.al.to.leg.br/api/",
  "https://www.al.to.leg.br/perfil",
  "O SAPL existe, mas registra todos sem filiação partidária ('Não possui filiação') e marca 25 ativos (inclui um suplente). Usada a página oficial /perfil: 24 = cadeiras, com partido, foto e perfil. robots.txt do site: Crawl-delay 10, respeitado."),
]
def montar_casas(deps):
    cnt = collections.Counter(d['uf'] for d in deps)
    casas = []
    for uf, nome, site, sapl, dados, fonte, obs in C:
        seats = SEATS.get(uf, 24)
        n = cnt.get(uf, 0)
        if fonte is None or n == 0:
            st = NA if fonte is None else "fonte identificada"
        elif n != seats or uf in ('PB', 'BA'):
            st = "coletado com divergência"
        else:
            st = "coletado"
        procedencia = None if n == 0 else (PAGINA_SEM_ARQUIVO_BRUTO if uf in PAGINAS_LIDAS else ARQUIVO_BRUTO)
        casas.append({"uf": uf, "nome": nome, "site": site, "sapl": sapl, "dados_abertos": dados,
                      "lista_deputados_fonte": fonte, "cadeiras_legais": seats, "coletados": n,
                      "status": st, "procedencia": procedencia, "observacao": obs})
    return casas


def montar(deps):
    casas = montar_casas(deps)
    order = [c[0] for c in C]
    deps = sorted(deps, key=lambda d: (order.index(d['uf']), d['nome']))
    return {"gerado_em": "2026-11-10", "casas": casas, "deputados_estaduais": deps}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Grava estadual.json a partir de <pasta>/deps_tmp.json.")
    ap.add_argument("pasta", help="pasta de trabalho de deputados.py")
    a = ap.parse_args(argv)
    deps = json.load(open(os.path.join(a.pasta, 'deps_tmp.json')))
    out = montar(deps)
    json.dump(out, open(os.path.join(a.pasta, 'estadual.json'), 'w'), ensure_ascii=False, indent=1)
    for c in out["casas"]:
        print(c['uf'], c['cadeiras_legais'], c['coletados'], c['status'], c['procedencia'])
    print('total', len(deps), 'cadeiras', sum(c['cadeiras_legais'] for c in out["casas"]))


if __name__ == '__main__':
    main()
