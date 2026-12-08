"""Monta ceap.json e ceap-docs-AAAA.json a partir dos arquivos anuais oficiais da CEAP (Câmara dos Deputados).

Uso: montar.py <RAW> <OUT> [--anterior ceap.json] [--aceitar "motivo"] [--regras regras.txt] [--relatorio guarda.json]
                [--cache DIR]
     RAW/Ano-AAAA.json.zip (o zip baixado da Câmara; é dele que os dados são lidos) e OUT/fontes.json (de fontes.py).
     Sem o zip, lê RAW/xAAAA/Ano-AAAA.json e registra que a versão não pôde ser guardada nem conferida.

Regras que este arquivo aplica (o texto para o leitor fica em regras.txt):
- Valor de cada lançamento: valorLiquido, como a Câmara publica. Exceção: COMPLEMENTAÇÃO DO AUXÍLIO-MORADIA, que o arquivo
  traz com valorDocumento positivo e valorLiquido = -valorDocumento, e que a Câmara soma como gasto da cota no quadro
  "Cota parlamentar" de camara.leg.br/deputados/<id>?ano=<ano> (conferido ao centavo, mês a mês, em 12/11/2026). Ali
  entra o valorDocumento. Padrão diferente nessa categoria faz o build parar (ValueError).
- Fornecedor: CPF (11 dígitos) vira "pessoa física", sem nome; CNPJ válido sai com nome e CNPJ; qualquer outro
  identificador (CNPJ inválido, vazio) vira "fornecedor não identificado", sem nome, como no coletor do Senado, salvo
  quando o nome traz forma jurídica de empresa (LTDA, S.A., INC, LLC, GmbH...) ou é código interno da Câmara (RAMAL,
  CELULAR FUNCIONAL, LINHA DIRETA, CORREIOS - ...). Na dúvida, o nome não sai. Ampliação de 12/11/2026
  (397 nomes que a regra escondia, quase todos de empresas estrangeiras e plataformas), só com critério que se
  confere no próprio nome e na categoria do lançamento (nome_publicavel):
    a. mais formas jurídicas, como último termo: AG, BV, PBC, LDA, S.R.O., S.P.A.; em qualquer lugar: CO., SOCIEDAD(E)
       ANÓNIMA; LTD/LTDA colado ao fim de palavra longa ("IRELANDLTDA");
    b. "SA" (sem acento) como último termo de nome com 2 palavras ou mais, se a palavra antes não for partícula de nome
       (de, da, do, dos, das, e) e a primeira palavra não for prenome em uso ou título (PRENOMES, em prenomes.txt):
       "JOSE DE SA" e "MARIA SA" continuam sem nome;
    c. a categoria do lançamento confirma o tipo de negócio: companhia aérea (palavra AIRLINES, AIRWAYS, AIR LINES,
       LINHAS AÉREAS, AEROLINEAS, ou nome da lista AEREAS) em passagem aérea; hotel (palavra HOTEL, RESORT, SUITES...)
       em hospedagem ou alimentação; restaurante ou café (palavra RESTAURANTE, CAFÉ...) em alimentação; e uma lista
       curta de plataformas (PLATAFORMAS), cada uma só nas categorias em que ela vende (Uber em táxi; Adobe em
       manutenção de escritório, divulgação ou assinatura...), casada pelo começo do nome, nunca por semelhança.
  Pessoa física nunca sai: nenhuma regra acima aceita nome só de pessoa, e motorista com nome próprio ("Taxi Fulano")
  continua sem nome, porque TAXI não é palavra de negócio aceita.
- Nome de fornecedor passa pela mesma máscara de dado pessoal do portal (portal/gerador/limpar_pessoais.py).
- Guarda contra fonte que muda sozinha: antes de gravar, compara cada ano com a publicação anterior
  (--anterior, por padrão OUT/ceap.json) e recusa gravar se o arquivo encolheu mais que MAX_QUEDA_LINHAS por cento, se o
  total ou o número de linhas de um mês fechado mudou mais que MAX_MUDANCA_MES por cento, se um ano publicado sumiu, ou
  se mais de MAX_SINAL_INVERTIDO por cento das linhas fora da complementação têm valorLiquido = -valorDocumento.
  Sai com código 2, sem tocar nos números publicados, e grava o relatório. --aceitar "motivo" publica assim mesmo e
  registra o motivo e as falhas em meta.guarda.
- Versão da fonte: cada zip lido é guardado, intacto, num cache fora do git
  (--cache, ou LEGIS_CEAP_CACHE, ou ~/.cache/legis/ceap), em <ano>/<sha256>.zip, e meta.fontes[ano].versao_lida registra
  sha256, data interna do arquivo e o caminho no cache. Quando a Câmara republica um ano (sha256 diferente do da
  publicação anterior), meta.fontes[ano].republicacoes ganha uma entrada com as duas versões e qual delas está
  publicada; se a guarda recusou a nova, a entrada é gravada no ceap.json publicado sem mudar nenhum número, para o
  portal dizer "a Câmara republicou o arquivo em <data>; os totais são da versão de <data>". A troca de versão sempre aparece.
  A entrada traz também categorias_sumiram: as categorias que a versão publicada tem e a nova não tem (em
  12/11/2026 a Câmara republicou os quatro anos sem "PASSAGEM AÉREA - SIGEPA" e sem a complementação do
  auxílio-moradia, e o aviso não dizia isso).
"""
import argparse, collections, datetime, hashlib, importlib.util, json, os, re, shutil, sys, zipfile
from decimal import Decimal

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from comum import cents, digits, cnpj_ok, fmt_cnpj, sanitize_name, reais  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "limpar_pessoais", os.path.join(AQUI, "..", "..", "portal", "gerador", "limpar_pessoais.py"))
_LP = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_LP)

ANOS = [2023, 2024, 2025, 2026]
PF = 'pessoa física'
NAO_ID = 'fornecedor não identificado'
COMPLEMENTO = 'COMPLEMENTAÇÃO DO AUXÍLIO-MORADIA'
MAX_QUEDA_LINHAS = 5.0      # % de linhas a menos no ano, ou num mês fechado
MAX_MUDANCA_MES = 1.0       # % de mudança no total de um mês fechado
MAX_SINAL_INVERTIDO = 1.0   # % das linhas (fora da complementação) com valorLiquido = -valorDocumento
PRAZO_MES_FECHADO = 90      # dias depois do fim do mês até o mês contar como fechado (margem para comprovante atrasado)

# Forma jurídica de empresa no nome (palavra inteira, com acento contando como letra: "Polícia" não é "CIA").
# "SA" sozinho fica de fora: é sobrenome (Sá) em maiúsculas.
EMPRESA = re.compile(
    r"(?<!\w)(LTDA|LIMITADA|LTD|LIMITED|S\.\s?A\.?|S/A|EIRELI|EPP|INC|INCORPORATED|CORP|CORPORATION|COMPANY|"
    r"CIA|COMPANHIA|LLC|L\.L\.C\.|LLP|PLC|GMBH|S\.R\.L\.?|SRL|S\.L\.|S\.A\.S\.?|SAS|B\.V\.|N\.V\.|PTY|PTE)(?!\w)",
    re.I)
CODIGO_INTERNO = re.compile(r"^(RAMAL|CELULAR FUNCIONAL|LINHA DIRETA|CORREIOS - .+)$")

# regra a do docstring (formas jurídicas a mais)
EMPRESA_FIM = re.compile(r"(?:^|[\s,])(AG|BV|PBC|LDA|S\.\s?R\.\s?O\.?|S\.\s?P\.\s?A\.?)\s*$", re.I)
EMPRESA_MEIO = re.compile(r"(?<!\w)(CO\.|SOCIEDAD[E]?\s+AN[OÓÔ]NIMA)(?!\w)|[A-Za-z]{5,}LTDA?$", re.I)
PARTICULAS = {"DE", "DA", "DO", "DOS", "DAS", "E", "D"}


def _sem_acento(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def _termos(nm):
    """Nome -> termos em maiúsculas sem acento ("#MONDAY.COM" -> ["MONDAY.COM"], "EBN*CANVA" -> ["EBN", "CANVA"])."""
    return re.findall(r"[A-Z0-9]+(?:[.'][A-Z0-9]+)*", _sem_acento(nm).upper())


def _ler_prenomes():
    p = os.path.join(AQUI, "prenomes.txt")
    if not os.path.exists(p):
        return frozenset()
    return frozenset(l.strip() for l in open(p, encoding="utf-8") if l.strip() and not l.startswith("#"))


PRENOMES = _ler_prenomes()

# Regra c: categoria do lançamento (começo do texto, sem acento) -> grupo
def _grupo(categoria):
    c = _sem_acento(categoria or "").upper()
    for pre, g in (("PASSAGEM AEREA", "aereo"), ("HOSPEDAGEM", "hosp"), ("FORNECIMENTO DE ALIMENTACAO", "alim"),
                   ("SERVICO DE TAXI", "taxi"), ("PASSAGENS TERRESTRES", "taxi"), ("MANUTENCAO DE ESCRITORIO", "soft"),
                   ("DIVULGACAO DA ATIVIDADE", "soft"), ("ASSINATURA DE PUBLICACOES", "soft"),
                   ("COMBUSTIVEIS", "comb")):
        if c.startswith(pre):
            return g
    return None


# palavra de negócio, em qualquer posição do nome, aceita só nos grupos indicados
NEGOCIO = {"aereo": {"AIRLINES", "AIRWAYS", "AEROLINEAS", "AIRLINE"},
           "hosp": {"HOTEL", "HOTELS", "HOTELES", "HOSTEL", "RESORT", "SUITES", "APARTMENTS", "MARRIOTT", "SHERATON"},
           "alim": {"HOTEL", "HOTELS", "HOTELES", "RESTAURANTE", "RESTAURANT", "CAFE", "CAFETERIA", "BAKERY",
                    "PIZZARIA", "DELI", "MARRIOTT", "SHERATON"}}
NEGOCIO_FRASE = {"aereo": ("LINHAS AEREAS", "AIR LINES")}
# Lista curta de plataformas e companhias, revisada à mão em 12/11/2026 contra os 397 nomes da ampliação. Casa quando
# o nome começa pelos termos da entrada, e só no grupo indicado. Nenhuma entrada é prenome ou sobrenome.
AEREAS = ("LATAM", "TAM", "TAP", "GOL LINHAS", "EMIRATES", "AIR FRANCE", "AIRFRANCE", "KLM", "AVIANCA",
          "AVIANCAONLINE", "UNITED", "QATAR", "SWISS AIR", "ITA AIRWAYS")
PLATAFORMAS = {
    "taxi": ("UBER", "CURB MOBILITY"),
    "hosp": ("ALOFT", "BOOKING", "HOTEIS.COM", "IBIS", "FAIRMONT", "INTERCONTINENTAL"),
    "alim": ("STARBUCKS", "ALOFT", "IBIS"),
    "comb": ("SHELL",),
    "soft": ("ADOBE", "AIRTABLE", "NOTION", "OPENAI", "OPEN AI", "CHATGPT", "CHAT GPT", "ANTHROPIC", "ZOOM", "CANVA",
             "GOOGLE", "MONDAY", "MONDAY.COM", "MAILCHIMP", "MAIL CHIMP", "SENDINBLUE", "BREVO", "STREAMYARD", "DROPBOX",
             "FLICKR", "DIGITAL OCEAN", "CAPCUT", "CAP CUT", "ZAPIER", "TRELLO", "WIX.COM", "HOSTINGER", "MANYCHAT",
             "X PREMIUM", "TWITTER", "LINKEDIN", "STARLINK", "SUPABASE", "APIFY", "WORDFENCE", "FOREIGN AFFAIRS"),
}


def valor(r):
    """Centavos que entram no total (ver docstring do módulo)."""
    vl = cents(r['valorLiquido'])
    if r['descricao'] != COMPLEMENTO:
        return vl
    vd = cents(r['valorDocumento'])
    if vl == -vd and vd >= 0:
        return vd
    if vl == vd:            # se a Câmara um dia publicar com o sinal do gasto, fica como está
        return vl
    raise ValueError(f'complementação do auxílio-moradia com padrão desconhecido: valorDocumento {r["valorDocumento"]}, '
                     f'valorLiquido {r["valorLiquido"]}, idDocumento {r.get("idDocumento")}')


def limpar_nome(n):
    return _LP.limpar_texto(sanitize_name(n), collections.Counter())


def _comeca(termos, entrada):
    e = entrada.split()
    return termos[:len(e)] == e


def nome_publicavel(nm, categoria=None):
    """O nome de fornecedor sem CNPJ válido pode sair? Regras no docstring do módulo; na dúvida, não."""
    if EMPRESA.search(nm) or CODIGO_INTERNO.match(nm) or EMPRESA_FIM.search(nm) or EMPRESA_MEIO.search(nm):
        return True
    t = _termos(nm)
    if len(t) >= 2 and t[-1] == "SA" and re.search(r"(?<![^\W\d_])[Ss][Aa]\s*$", nm) and t[-2] not in PARTICULAS \
            and t[0] not in PRENOMES:
        return True
    g = _grupo(categoria)
    if not g or not t:
        return False
    if NEGOCIO.get(g, set()) & set(t):
        return True
    junto = " ".join(t)
    if any(f" {f} " in f" {junto} " for f in NEGOCIO_FRASE.get(g, ())):
        return True
    lista = AEREAS if g == "aereo" else PLATAFORMAS.get(g, ())
    return any(_comeca(t, x) for x in lista)


def supplier(r):
    """(chave interna, nome publicado, CNPJ publicado). A chave separa fornecedores no top 5; nunca é publicada.
    A categoria do lançamento (r["descricao"]) entra só na regra c de nome_publicavel."""
    dg = digits(r['cnpjCPF'])
    if len(dg) == 11:
        return ('pf', dg), PF, None
    nm = limpar_nome(r['fornecedor'])
    if len(dg) == 14 and cnpj_ok(dg):
        return ('pj', dg), nm, fmt_cnpj(dg)
    return ('x', dg, nm), (nm if nome_publicavel(nm, r.get('descricao')) else NAO_ID), None


def new_acc():
    return {'t': 0, 'n': 0, 'neg': 0, 'rest': 0, 'cat': collections.Counter(), 'm': [0] * 12,
            'forn': collections.Counter(), 'fname': collections.defaultdict(collections.Counter), 'fcnpj': {}}


def add(a, r, v, sk, nm, cj):
    a['t'] += v; a['n'] += 1; a['cat'][r['descricao']] += v; a['m'][r['mes'] - 1] += v
    if v < 0: a['neg'] += v
    rs = r.get('restituicao') or '0'
    a['rest'] += cents(rs)
    a['forn'][sk] += v; a['fname'][sk][nm] += 1; a['fcnpj'][sk] = cj


def fin(a):
    top = sorted(a['forn'].items(), key=lambda kv: (-kv[1], str(kv[0])))[:5]
    f = []
    for sk, v in top:
        e = {'nome': a['fname'][sk].most_common(1)[0][0], 'total': reais(v)}
        if a['fcnpj'][sk]: e['cnpj'] = a['fcnpj'][sk]
        f.append(e)
    o = {'total': reais(a['t']), 'n': a['n'],
         'categorias': {k: reais(v) for k, v in sorted(a['cat'].items(), key=lambda kv: -kv[1])},
         'fornecedores_top5': f, 'meses': [reais(x) for x in a['m']]}
    if a['neg']: o['creditos_negativos'] = reais(a['neg'])
    if a['rest']: o['restituido'] = reais(a['rest'])
    return o


# ---------------------------------------------------------------- guarda contra fonte que muda sozinha
def controle_fonte(d, ano):
    """Números da fonte que não dependem da regra de soma: linhas e somas brutas por mês, e sinal invertido."""
    meses = {m: {'n': 0, 'liquido': 0, 'documento': 0} for m in range(1, 13)}
    inv = fora = 0
    for r in d:
        if r.get('ano') != ano or not (1 <= r.get('mes', 0) <= 12): continue
        x = meses[r['mes']]; x['n'] += 1
        vl, vd = cents(r['valorLiquido']), cents(r['valorDocumento'])
        x['liquido'] += vl; x['documento'] += vd
        if r['descricao'] != COMPLEMENTO:
            fora += 1
            if vd > 0 and vl == -vd: inv += 1
    return {'linhas': len(d), 'meses': {str(m): v for m, v in meses.items()},
            'sinal_invertido': inv, 'linhas_fora_complementacao': fora}


def meses_fechados(ano, data_ref):
    """Meses cujo prazo de comprovação (PRAZO_MES_FECHADO dias depois do fim do mês) já passou em data_ref."""
    out = []
    for m in range(1, 13):
        fim = datetime.date(ano + (m == 12), m % 12 + 1, 1) - datetime.timedelta(days=1)
        if fim + datetime.timedelta(days=PRAZO_MES_FECHADO) < data_ref: out.append(m)
    return out


def _pct(novo, velho):
    return 100.0 * (novo - velho) / abs(velho) if velho else (0.0 if novo == velho else float('inf'))


def guarda(ctl_novo, anterior, datas_ref, max_queda=MAX_QUEDA_LINHAS, max_mes=MAX_MUDANCA_MES,
           max_inv=MAX_SINAL_INVERTIDO):
    """Compara a fonte nova com a publicação anterior. Devolve (falhas, conferido). falhas vazia = pode publicar."""
    falhas, conferido = [], []
    meta = (anterior or {}).get('meta', {})
    base_ctl = meta.get('controle_fonte') or {}
    base_tot = meta.get('totais') or {}
    for ano in sorted(set(base_tot) | set(base_ctl)):
        if ano not in ctl_novo:
            falhas.append({'ano': ano, 'regra': 'ano publicado sumiu',
                           'detalhe': f'{ano} estava na publicação anterior e não está na fonte nova'})
    for ano, c in sorted(ctl_novo.items()):
        inv_pct = 100.0 * c['sinal_invertido'] / max(c['linhas_fora_complementacao'], 1)
        conferido.append({'ano': ano, 'regra': 'sinal invertido', 'linhas': c['sinal_invertido'],
                          'pct': round(inv_pct, 3)})
        if inv_pct > max_inv:
            falhas.append({'ano': ano, 'regra': 'sinal invertido',
                           'detalhe': f"{c['sinal_invertido']} de {c['linhas_fora_complementacao']} linhas fora da "
                                      f"complementação com valorLiquido = -valorDocumento ({inv_pct:.2f}% > {max_inv}%)"})
        velho = base_ctl.get(ano)
        linhas_velhas = velho['linhas'] if velho else (base_tot.get(ano) or {}).get('linhas_no_arquivo')
        if linhas_velhas:
            p = _pct(c['linhas'], linhas_velhas)
            conferido.append({'ano': ano, 'regra': 'linhas no ano', 'antes': linhas_velhas, 'agora': c['linhas'],
                              'pct': round(p, 2)})
            if p < -max_queda:
                falhas.append({'ano': ano, 'regra': 'arquivo encolheu',
                               'detalhe': f"{linhas_velhas} -> {c['linhas']} linhas ({p:.1f}%, limite -{max_queda}%)"})
        if not velho:
            conferido.append({'ano': ano, 'regra': 'meses fechados',
                              'detalhe': 'sem controle_fonte na publicação anterior: meses não comparados'})
            continue
        for m in meses_fechados(int(ano), datas_ref[ano]):
            a, b = velho['meses'][str(m)], c['meses'][str(m)]
            for campo, lim in (('n', max_queda), ('liquido', max_mes), ('documento', max_mes)):
                p = _pct(b[campo], a[campo])
                if (campo == 'n' and p < -lim) or (campo != 'n' and abs(p) > lim):
                    fmt = (lambda x: f'{x} linhas') if campo == 'n' else (lambda x: f'R$ {x / 100:,.2f}')
                    falhas.append({'ano': ano, 'mes': m, 'regra': f'mês fechado mudou ({campo})',
                                   'detalhe': f'{fmt(a[campo])} -> {fmt(b[campo])} ({p:+.2f}%, limite {lim}%)'})
        conferido.append({'ano': ano, 'regra': 'meses fechados', 'meses': meses_fechados(int(ano), datas_ref[ano])})
    return falhas, conferido


# ---------------------------------------------------------------- versão da fonte
def cache_padrao():
    return os.environ.get('LEGIS_CEAP_CACHE') or os.path.join(os.path.expanduser('~'), '.cache', 'legis', 'ceap')


def ler_ano(RAW, ano, cache=None):
    """(linhas, versao_lida). Lê do zip baixado da Câmara quando ele existe e guarda o zip, intacto, no cache."""
    z = os.path.join(RAW, f'Ano-{ano}.json.zip')
    if not os.path.exists(z):
        d = json.load(open(os.path.join(RAW, f'x{ano}', f'Ano-{ano}.json')))['dados']
        return d, {'sha256': None, 'aviso': 'zip original ausente: versão não guardada nem conferida'}
    h = hashlib.sha256(open(z, 'rb').read()).hexdigest()
    with zipfile.ZipFile(z) as zf:
        info = zf.getinfo(f'Ano-{ano}.json')
        with zf.open(info) as fh:
            d = json.load(fh)['dados']
    v = {'sha256': h, 'bytes': os.path.getsize(z), 'arquivo_interno': info.filename,
         'data_arquivo_interno': '%04d-%02d-%02dT%02d:%02d:%02d' % info.date_time, 'crc32_interno': info.CRC}
    if cache:
        dest = os.path.join(cache, str(ano), f'{h}.zip')
        if not os.path.exists(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(z, dest + '.parcial'); os.replace(dest + '.parcial', dest)
        v['cache'] = f'{ano}/{h}.zip'
    return d, v


def _versao_anterior(f):
    """versao_lida da publicação anterior; publicações antigas só têm sha256 e data no próprio registro da fonte."""
    if not f: return {}
    return f.get('versao_lida') or {'sha256': f.get('sha256'), 'data_arquivo_interno': f.get('data_arquivo_interno')}


def checar_versoes(fontes_novas, fontes_json, anterior):
    """(falhas, republicações). Falha: zip ausente ou diferente do que fontes.json registrou. Republicação: sha256
    lido diferente do da publicação anterior (a Câmara trocou o arquivo no mesmo endereço)."""
    falhas, rep = [], {}
    ant = (anterior or {}).get('meta', {}).get('fontes', {})
    for ano, f in sorted(fontes_novas.items()):
        if f.get('status') != 'ok': continue
        v = f.get('versao_lida') or {}
        if not v.get('sha256'):
            falhas.append({'ano': ano, 'regra': 'zip original ausente',
                           'detalhe': f'Ano-{ano}.json.zip não está em RAW: a versão lida não pode ser guardada'})
            continue
        reg = (fontes_json.get(ano) or {}).get('sha256')
        if reg and reg != v['sha256']:
            falhas.append({'ano': ano, 'regra': 'zip diferente do registrado em fontes.json',
                           'detalhe': f'fontes.json {reg[:12]}…, zip lido {v["sha256"][:12]}…'})
        av = _versao_anterior(ant.get(ano))
        if av.get('sha256') and av['sha256'] != v['sha256']:
            rep[ano] = {'sha256_anterior': av['sha256'], 'data_anterior': av.get('data_arquivo_interno'),
                        'sha256_nova': v['sha256'], 'data_nova': v.get('data_arquivo_interno'),
                        'baixada_em': f.get('baixado_em'), 'cache_nova': v.get('cache'),
                        'cache_anterior': av.get('cache')}
    return falhas, rep


def resumo_leigo(falhas_ano):
    """Frase curta, sem jargão, do porquê de uma versão nova não ter sido publicada."""
    partes = []
    enc = [f for f in falhas_ano if f['regra'] == 'arquivo encolheu']
    if enc:
        m = re.search(r'\((-[\d.]+)%', enc[0]['detalhe'])
        partes.append(f'tem {abs(float(m.group(1))):.0f}% menos lançamentos que a anterior' if m else 'tem menos lançamentos')
    if any(f['regra'].startswith('mês fechado mudou') for f in falhas_ano):
        partes.append('muda o total de meses já encerrados')
    if any(f['regra'] == 'sinal invertido' for f in falhas_ano):
        partes.append('traz valores com o sinal trocado')
    if any(f['regra'] == 'ano publicado sumiu' for f in falhas_ano):
        partes.append('não trouxe o ano')
    return ' e '.join(partes) or 'não passou na conferência automática'


def marcar_categorias_sumidas(rep, anterior, nova):
    """rep[ano]['categorias_sumiram'] = categorias com lançamento na publicação anterior e sem nenhum na versão nova."""
    for ano, e in rep.items():
        velhas = set(((anterior or {}).get('categorias') or {}).get(ano) or {})
        novas = set(((nova or {}).get('categorias') or {}).get(ano) or {})
        if velhas:
            e['categorias_sumiram'] = sorted(velhas - novas)


def registrar_republicacoes(meta_fontes, rep, falhas, aceito, publicada):
    """Acrescenta em meta_fontes[ano].republicacoes uma entrada por versão nova vista (sem repetir a mesma)."""
    for ano, e in rep.items():
        fa = [f for f in falhas if f.get('ano') == ano]
        e = dict(e, situacao=('publicada' if not fa else 'publicada com explicação' if aceito else 'recusada'),
                 versao_publicada=publicada, resumo=(None if not fa or aceito else resumo_leigo(fa)),
                 regras=sorted({f['regra'] for f in fa}))
        f = meta_fontes.setdefault(ano, {})
        lst = [x for x in f.get('republicacoes', []) if x.get('sha256_nova') != e['sha256_nova']]
        f['republicacoes'] = lst + [e]


# ---------------------------------------------------------------- montagem
def construir(RAW, fontes, regras, cache=None):
    """Devolve (ceap, docs_por_ano, controle). Só grava o zip lido no cache."""
    fontes = json.loads(json.dumps(fontes))
    por_dep = {}; lid = {}; ranking = {}; categorias = {}; totais = {}; drops = {}; docs_ano = {}; ctl = {}
    for ano in ANOS:
        if fontes.get(str(ano), {}).get('status') != 'ok': continue
        d, versao = ler_ano(RAW, ano, cache)
        fontes[str(ano)]['versao_lida'] = versao
        ctl[str(ano)] = controle_fonte(d, ano)
        deps = collections.defaultdict(new_acc); lids = collections.defaultdict(new_acc); info = {}
        nat = collections.Counter(); dropped = collections.Counter()
        docs = []; supp_index = {(PF, None): 0}; supp_list = [[PF, None]]; cats = []; cat_idx = {}
        nudep = collections.defaultdict(collections.Counter)
        for r in d:
            if r.get('ano') != ano or not (1 <= r.get('mes', 0) <= 12):
                dropped['ano/mes fora do arquivo'] += 1; continue
            v = valor(r)
            sk, nm, cj = supplier(r)
            did = r.get('idDeputado')
            if did:
                add(deps[did], r, v, sk, nm, cj); nat[r['descricao']] += v
                key = (r['mes'], r.get('dataEmissao') or '')
                if did not in info or key >= info[did][0]:
                    info[did] = (key, r['nomeParlamentar'], r['siglaPartido'], r['siglaUF'])
                owner = did
            else:
                add(lids[r['nomeParlamentar']], r, v, sk, nm, cj); owner = r['nomeParlamentar']
            nudep[owner][r['numeroDeputadoID']] += 1
            c = r['descricao']
            if c not in cat_idx: cat_idx[c] = len(cats); cats.append(c)
            sname = (nm, cj) if sk[0] != 'pf' else (PF, None)
            if sname not in supp_index: supp_index[sname] = len(supp_list); supp_list.append(list(sname))
            docs.append((owner, (r.get('dataEmissao') or '')[:10] or None, cat_idx[c], supp_index[sname], v,
                         r.get('idDocumento'), r['urlDocumento'] or None, r['ano']))
        for did, a in deps.items():
            _, nome, part, uf = info[did]
            p = por_dep.setdefault(str(did), {'nome': nome, 'anos': {}})
            p['nome'] = nome
            o = fin(a); o['partido'] = part; o['uf'] = uf
            p['anos'][str(ano)] = o
        for ln, a in lids.items():
            lid.setdefault(ln, {})[str(ano)] = fin(a)
        ranking[str(ano)] = [[did, reais(a['t'])] for did, a in sorted(deps.items(), key=lambda kv: (-kv[1]['t'], kv[0]))]
        categorias[str(ano)] = {k: reais(v) for k, v in sorted(nat.items(), key=lambda kv: -kv[1])}
        td = sum(a['t'] for a in deps.values()); tl = sum(a['t'] for a in lids.values())
        totais[str(ano)] = {'deputados': reais(td), 'liderancas': reais(tl), 'geral': reais(td + tl),
                            'n_lancamentos_deputados': sum(a['n'] for a in deps.values()),
                            'n_lancamentos_liderancas': sum(a['n'] for a in lids.values()),
                            'n_deputados': len(deps), 'n_liderancas': len(lids), 'linhas_no_arquivo': len(d)}
        drops[str(ano)] = dict(dropped)
        nmap = {str(o): c.most_common(1)[0][0] for o, c in nudep.items()}
        rows = []
        for owner, dt, ci, si, v, idd, url, a2 in docs:
            nu = nmap[str(owner)]
            if url is None: u = 0
            elif url == f'https://www.camara.leg.br/cota-parlamentar/documentos/publ/{nu}/{ano}/{idd}.pdf': u = 1
            elif url == f'https://www.camara.leg.br/cota-parlamentar/nota-fiscal-eletronica?ideDocumentoFiscal={idd}': u = 2
            else: u = url
            rows.append([owner, dt, ci, si, reais(v), idd, u])
        docs_ano[ano] = {'ano': ano, 'fonte': fontes[str(ano)]['url'], 'formato': FORMATO_DOCS,
                         'nu_deputado': nmap, 'categorias': cats, 'fornecedores': supp_list, 'docs': rows}
    out = {'meta': {'fontes': fontes, 'regras': regras,
                    'gerado_em': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'moeda': 'BRL (reais)', 'totais': totais, 'linhas_descartadas': drops, 'controle_fonte': ctl},
           'por_deputado': por_dep, 'ranking': ranking, 'categorias': categorias, 'liderancas': lid}
    return out, docs_ano, ctl


def aplicar_partido_do_voto(out, federal):
    """Partido de cada deputado-ano: o arquivo da cota grava em todas as linhas o partido de hoje
    (um deputado aparece com a sigla de hoje num ano em que votava por outra). O partido do ano sai da mesma regra da fidelidade: o
    partido registrado em cada voto de plenário (federal.json, de portal/gerador/fidelidade.py). `partido` = o do último
    voto do ano; `partidos` = os do ano em ordem de data, quando foram mais de um. Sem voto de plenário no ano, o
    partido fica vazio e `partido_nota` diz por quê. Devolve quantos deputado-anos mudaram de sigla."""
    deps = {str(d["id"]): d for d in (federal or {}).get("deputados", [])}
    mudou = 0
    for did, p in out["por_deputado"].items():
        d = deps.get(str(did)) or {}
        for ano, o in p["anos"].items():
            linhas = (d.get("pp") or {}).get(ano)
            ps = [l[0] for l in linhas] if linhas else ([d["anos"][ano][0]] if ano in (d.get("anos") or {}) else [])
            antes = o.get("partido")
            o.pop("partidos", None); o.pop("partido_nota", None)
            if ps:
                o["partido"] = ps[-1]
                if len(ps) > 1:
                    o["partidos"] = ps
            else:
                o["partido"] = None
                o["partido_nota"] = "sem voto em plenário no ano; o arquivo da cota traz só o partido de hoje"
            mudou += o["partido"] != antes
    return mudou


FORMATO_DOCS = ('Cada item de "docs" é [titular, data_emissao, categoria, fornecedor, valor, idDocumento, url]. '
                'titular: id do deputado na Câmara (número) ou nome da liderança (texto). data_emissao: AAAA-MM-DD ou null '
                'quando a Câmara não informa. categoria: índice em "categorias". fornecedor: índice em "fornecedores" '
                '([nome, CNPJ]; CNPJ só para empresas com CNPJ válido; pessoas físicas aparecem só como "pessoa física", '
                'sem nome nem CPF; fornecedores sem CNPJ válido aparecem como "fornecedor não identificado", sem nome, '
                'salvo empresa com forma jurídica no nome, como LTDA, S.A., INC ou LLC, nome cujo tipo de negócio a '
                'categoria do lançamento confirma (companhia aérea, hotel, restaurante, plataforma da lista), e códigos internos da Câmara, '
                'como RAMAL). valor: reais, o valor que entra no total: o valorLiquido da Câmara, exceto na '
                'complementação do auxílio-moradia, que a Câmara publica com valorLiquido negativo e soma como gasto da '
                'cota, e onde entra o valorDocumento. idDocumento: id da Câmara (0 ou null quando a Câmara não atribui). '
                'url: 0 = sem comprovante publicado; 1 = https://www.camara.leg.br/cota-parlamentar/documentos/publ/'
                '{nu}/{ano}/{idDocumento}.pdf, com {nu} = nu_deputado[titular]; 2 = https://www.camara.leg.br/'
                'cota-parlamentar/nota-fiscal-eletronica?ideDocumentoFiscal={idDocumento}; texto = URL completa.')


def _data_ref(f):
    s = (f or {}).get('baixado_em')
    return datetime.date.fromisoformat(s[:10]) if s else datetime.date.today()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('raw'); ap.add_argument('out')
    ap.add_argument('--anterior', help='ceap.json da publicação anterior (padrão: OUT/ceap.json, se existir)')
    ap.add_argument('--aceitar', metavar='MOTIVO', help='publica mesmo com falha da guarda, registrando o motivo')
    ap.add_argument('--regras', default=os.path.join(AQUI, 'regras.txt'))
    ap.add_argument('--relatorio', help='onde gravar o relatório da guarda (padrão: OUT/../guarda-ceap.json)')
    ap.add_argument('--cache', default=None, help='onde guardar os zips lidos (padrão: LEGIS_CEAP_CACHE ou '
                    '~/.cache/legis/ceap); fora do git')
    ap.add_argument('--federal', help='federal.json do portal: partido do ano = o dos votos de plenário (aplicar_partido_do_voto)')
    a = ap.parse_args(argv)
    RAW, OUT = a.raw, a.out
    cache = a.cache or cache_padrao()
    fontes = json.load(open(os.path.join(OUT, 'fontes.json')))
    regras = open(a.regras, encoding='utf-8').read().strip()
    ant_path = a.anterior or os.path.join(OUT, 'ceap.json')
    anterior = json.load(open(ant_path)) if os.path.exists(ant_path) else None
    out, docs_ano, ctl = construir(RAW, fontes, regras, cache)
    if a.federal:
        print('partido do ano pelos votos:', aplicar_partido_do_voto(out, json.load(open(a.federal, encoding='utf-8'))), 'deputado-anos com outra sigla')
    falhas_v, rep = checar_versoes(out['meta']['fontes'], fontes, anterior)
    marcar_categorias_sumidas(rep, anterior, out)
    falhas, conferido = guarda(ctl, anterior, {k: _data_ref(fontes.get(k)) for k in ctl})
    falhas = falhas_v + falhas
    rel = {'gerado_em': out['meta']['gerado_em'], 'anterior': ant_path if anterior else None,
           'resultado': 'ok' if not falhas else ('aceito com explicação' if a.aceitar else 'RECUSADO'),
           'motivo': a.aceitar, 'limites': {'max_queda_linhas_pct': MAX_QUEDA_LINHAS, 'max_mudanca_mes_pct': MAX_MUDANCA_MES,
           'max_sinal_invertido_pct': MAX_SINAL_INVERTIDO, 'prazo_mes_fechado_dias': PRAZO_MES_FECHADO},
           'cache': cache, 'versoes_lidas': {k: f.get('versao_lida') for k, f in out['meta']['fontes'].items()},
           'republicacoes': rep, 'falhas': falhas, 'conferido': conferido}
    rel_path = a.relatorio or os.path.join(OUT, '..', 'guarda-ceap.json')
    json.dump(rel, open(rel_path, 'w'), ensure_ascii=False, indent=1)
    if falhas and not a.aceitar:
        print(f'RECUSADO: a fonte mudou além dos limites ({len(falhas)} falhas); nenhum número foi trocado em {OUT}. '
              f'Relatório: {rel_path}', file=sys.stderr)
        for x in falhas[:20]: print('  ', json.dumps(x, ensure_ascii=False), file=sys.stderr)
        pub = os.path.join(OUT, 'ceap.json')
        if rep and anterior is not None and os.path.exists(pub) and os.path.samefile(ant_path, pub):
            # o publicado continua, com o aviso de que a Câmara republicou e de qual versão os totais são
            registrar_republicacoes(anterior['meta']['fontes'], rep, falhas, False, 'anterior')
            s = json.dumps(anterior, ensure_ascii=False, separators=(',', ':'))
            open(pub + '.parcial', 'w').write(s); os.replace(pub + '.parcial', pub)
            print(f'aviso de republicação gravado em {pub} (anos {", ".join(sorted(rep))})', file=sys.stderr)
        return 2
    # anos sem republicação nova mantêm o histórico de republicações da publicação anterior
    for ano, f in out['meta']['fontes'].items():
        velho = ((anterior or {}).get('meta', {}).get('fontes', {}).get(ano) or {}).get('republicacoes')
        if velho: f['republicacoes'] = velho
    registrar_republicacoes(out['meta']['fontes'], rep, falhas, bool(a.aceitar), 'nova')
    out['meta']['guarda'] = {'resultado': rel['resultado'], 'motivo': a.aceitar, 'falhas': falhas}
    for ano, hdr in docs_ano.items():
        s = json.dumps(hdr, ensure_ascii=False, separators=(',', ':'))
        p = os.path.join(OUT, f'ceap-docs-{ano}.json')
        if len(s.encode()) < 15 * 1024 * 1024:
            open(p, 'w').write(s); out['meta']['totais'][str(ano)]['arquivo_docs'] = f'ceap-docs-{ano}.json'
        else:
            out['meta']['totais'][str(ano)]['arquivo_docs'] = None; print('docs grande demais', ano, len(s.encode()))
            if os.path.exists(p): os.remove(p)
        print(ano, out['meta']['totais'][str(ano)], 'dropped', out['meta']['linhas_descartadas'][str(ano)],
              'docs bytes', len(s.encode()))
    s = json.dumps(out, ensure_ascii=False, separators=(',', ':'))
    open(os.path.join(OUT, 'ceap.json'), 'w').write(s); print('ceap.json bytes', len(s.encode()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
