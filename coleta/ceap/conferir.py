"""Confere ceap.json e ceap-docs-AAAA.json (de montar.py) por caminhos independentes e grava verificacao_resultados.json.

1. Recalcula em pandas, com float, os totais de 5 deputados sorteados de 2024 e compara em centavos; depois todos os
   deputados, as categorias e as lideranças. 2. Controle positivo: R$ 0,01 a mais numa linha bruta e num total tem de
   aparecer como divergência. 3. Compara os 5 da amostra com a API de despesas da Câmara. 4. Procura CPF nas saídas
   (11 dígitos, formato com pontos e os CPFs conhecidos da fonte), com um CPF plantado como controle. 5. Contagens e
   URLs dos documentos. 6. Opcional: compara com o quadro "Cota parlamentar" das páginas oficiais gravadas em PAGINAS.

    python3 coleta/ceap/conferir.py <RAW> <OUT> [PAGINAS]
"""
import argparse,json,sys,os,re,random,glob,collections,urllib.request,time,datetime
ap=argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("raw",help="pasta com xAAAA/Ano-AAAA.json, os arquivos anuais da Câmara")
ap.add_argument("out",help="pasta com ceap.json e ceap-docs-AAAA.json")
ap.add_argument("paginas",nargs="?",help="pasta com pag-<id>-<ano>.html de camara.leg.br/deputados/<id>?ano=<ano>")
import pandas as pd
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from comum import cnpj_ok,sanitize_name
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from legis.rede import abrir  # noqa: E402
def pandas_check(dep, amostra):
    g_tot=dep.groupby('idDeputado')['v'].sum(); g_n=dep.groupby('idDeputado').size()
    g_cat=dep.groupby(['idDeputado','descricao'])['v'].sum(); g_mes=dep.groupby(['idDeputado','mes'])['v'].sum()
    rows=[]
    for i in amostra:
        a=ceap['por_deputado'][str(i)]['anos']['2024']
        ok_cat=all(c(g_cat[(i,k)])==c(v) for k,v in a['categorias'].items()) and len(a['categorias'])==len(g_cat[i])
        ok_mes=all(c(g_mes.get((i,m),0))==c(a['meses'][m-1]) for m in range(1,13))
        rows.append(dict(id=i,nome=ceap['por_deputado'][str(i)]['nome'],ceap=a['total'],pandas=round(float(g_tot[i]),2),dif_centavos=c(a['total'])-c(g_tot[i]),n_ceap=a['n'],n_pandas=int(g_n[i]),categorias_ok=ok_cat,meses_ok=ok_mes))
    return rows,g_tot
def scan_text(t):
    return len(R1.findall(t)),len(R2.findall(t))
def names_in(path):
    j=json.load(open(path)); out=[]
    if 'fornecedores' in j: out+= [f[0] for f in j['fornecedores']]
    if 'por_deputado' in j:
        for p in j['por_deputado'].values():
            for a in p['anos'].values(): out+=[f['nome'] for f in a['fornecedores_top5']]
        for l in j['liderancas'].values():
            for a in l.values(): out+=[f['nome'] for f in a['fornecedores_top5']]
    return out
def scan_file(path):
    t=open(path,encoding='utf-8').read(); a,b=scan_text(t)
    hits=0
    if path.endswith('.json'):
        for nm in names_in(path) if ('ceap' in os.path.basename(path)) else []:
            dg=re.sub(r'\D','',nm)
            if len(dg)>=11 and any(dg[k:k+11] in cpfs for k in range(len(dg)-10)): hits+=1
    return dict(arquivo=os.path.basename(path),onze_digitos=a,cpf_formatado=b,nomes_com_cpf_conhecido=hits)


def main():
    global ceap, c, tot, R1, R2, cpfs, ano
    ARGS=ap.parse_args()
    RAW,OUT=ARGS.raw,ARGS.out
    R={}
    ceap=json.load(open(os.path.join(OUT,'ceap.json')))
    c=lambda x: int(round(float(x)*100))
    # ---------- 1. recomputação independente (pandas, float) ----------
    raw24=json.load(open(os.path.join(RAW,'x2024','Ano-2024.json')))['dados']
    df=pd.DataFrame(raw24)
    # mesma regra de montar.py, escrita de novo em pandas: a complementação do auxílio-moradia vem com valorLiquido negativo
    # e a Câmara a soma como gasto (quadro "Cota parlamentar" de camara.leg.br/deputados/<id>?ano=)
    COMPL='COMPLEMENTAÇÃO DO AUXÍLIO-MORADIA'
    df['v']=pd.to_numeric(df['valorLiquido'])
    _c=(df['descricao']==COMPL)&(df['v']<0)
    df.loc[_c,'v']=pd.to_numeric(df.loc[_c,'valorDocumento'])
    dep=df[df['idDeputado'].notna()].copy(); dep['idDeputado']=dep['idDeputado'].astype('int64')
    ids=sorted(int(i) for i,_ in ceap['ranking']['2024'])
    amostra=random.Random(20261111).sample(ids,5)
    rows,g_tot=pandas_check(dep,amostra)
    R['amostra']=rows
    allmis=[i for i in ids if c(g_tot[i])!=c(ceap['por_deputado'][str(i)]['anos']['2024']['total'])]
    R['todos_deputados_2024']={'n':len(ids),'divergentes':len(allmis)}
    nat=dep.groupby('descricao')['v'].sum()
    R['categorias_2024_divergentes']=[k for k,v in ceap['categorias']['2024'].items() if c(nat[k])!=c(v)]+([] if len(nat)==len(ceap['categorias']['2024']) else ['contagem difere'])
    lidf=df[df['idDeputado'].isna()]; R['liderancas_2024']={'pandas':round(float(lidf['v'].sum()),2),'ceap':ceap['meta']['totais']['2024']['liderancas'],
      'por_lideranca_divergentes':[k for k,v in lidf.groupby('nomeParlamentar')['v'].sum().items() if c(v)!=c(ceap['liderancas'][k]['2024']['total'])]}
    R['total_2024']={'pandas_geral':round(float(df['v'].sum()),2),'ceap_geral':ceap['meta']['totais']['2024']['geral'],'pandas_deputados':round(float(dep['v'].sum()),2),'ceap_deputados':ceap['meta']['totais']['2024']['deputados']}
    # ---------- 2. controle positivo ----------
    alvo=amostra[0]; pert=dep.copy(); idx=pert.index[pert['idDeputado']==alvo][0]
    pert.loc[idx,'v']=pert.loc[idx,'v']+0.01
    prow,_=pandas_check(pert,amostra)
    R['controle_positivo_dado']={'alvo':alvo,'linha':int(idx),'perturbacao':'+0,01 em valorLiquido de uma linha','detectado':[ (r['id'],r['dif_centavos'],r['categorias_ok'],r['meses_ok']) for r in prow if r['dif_centavos']!=0 or not r['categorias_ok'] or not r['meses_ok']]}
    ceap_bak=ceap['por_deputado'][str(amostra[1])]['anos']['2024']['total']
    ceap['por_deputado'][str(amostra[1])]['anos']['2024']['total']=round(ceap_bak+0.01,2)
    prow2,_=pandas_check(dep,amostra)
    R['controle_positivo_saida']={'alvo':amostra[1],'perturbacao':'+0,01 no total publicado em ceap.json (em memória)','detectado':[(r['id'],r['dif_centavos']) for r in prow2 if r['dif_centavos']!=0]}
    ceap['por_deputado'][str(amostra[1])]['anos']['2024']['total']=ceap_bak
    # ---------- 3. API de dados abertos (canal oficial distinto) ----------
    api=[]
    for i in amostra:
        tot=0.0; n=0; p=1
        try:
            while True:
                u=f'https://dadosabertos.camara.leg.br/api/v2/deputados/{i}/despesas?idLegislatura=57&ano=2024&itens=100&pagina={p}'
                js=json.loads(abrir(u))
                for x in js['dados']: tot+=float(x['valorLiquido']); n+=1
                if not any(l['rel']=='next' for l in js['links']): break
                p+=1; time.sleep(0.3)
            a=ceap['por_deputado'][str(i)]['anos']['2024']
            ram=dep[(dep['idDeputado']==i)&(dep['fornecedor'].str.strip()=='RAMAL')]
            api.append(dict(id=i,api_total=round(tot,2),api_n=n,ceap_total=a['total'],ceap_n=a['n'],dif_centavos=c(a['total'])-c(tot),
                ramal_total=round(float(ram['v'].sum()),2),ramal_n=len(ram),dif_menos_ramal_centavos=c(a['total'])-c(ram['v'].sum())-c(tot),n_menos_ramal=a['n']-len(ram)-n))
        except Exception as e: api.append(dict(id=i,erro=repr(e)))
    R['api']=api; R['api_consultada_em']=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    # ---------- 4. CPF ----------
    R1=re.compile(r'(?<!\d)\d{11}(?!\d)'); R2=re.compile(r'(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)')
    cpfs=set()
    for ano in (2023,2024,2025,2026):
        for r in json.load(open(os.path.join(RAW,f'x{ano}',f'Ano-{ano}.json')))['dados']:
            d=re.sub(r'\D','',r['cnpjCPF'])
            if len(d)==11: cpfs.add(d)
            if r.get('cpf'): cpfs.add(re.sub(r'\D','',r['cpf']))
            for m in re.findall(r'\d{11}',re.sub(r'[.\-/ ]','',r['fornecedor'])): cpfs.add(m)
    files=sorted(glob.glob(os.path.join(OUT,'*.json')))
    R['cpf_scan']=[scan_file(f) for f in files]; R['cpf_conhecidos_na_fonte']=len(cpfs)
    # plantado
    tmp=os.path.join(OUT,'..','planted_test.json')
    s=open(os.path.join(OUT,'ceap.json'),encoding='utf-8').read().replace('"pessoa física"','"pessoa física 529.982.247-25"',1).replace('"n":','"x":"52998224725","n":',1)
    open(tmp,'w').write(s); R['cpf_plantado']=scan_file(tmp); os.remove(tmp)
    # ---------- 5. contagens + docs ----------
    cont={}
    for ano in (2023,2024,2025,2026):
        raw=json.load(open(os.path.join(RAW,f'x{ano}',f'Ano-{ano}.json')))['dados']
        dj=json.load(open(os.path.join(OUT,f'ceap-docs-{ano}.json')))
        nu=dj['nu_deputado']; bad_url=0; tot=collections.Counter()
        for r,x in zip(raw,dj['docs']):
            owner,dt,ci,si,v,idd,u=x
            url = None if u==0 else (f'https://www.camara.leg.br/cota-parlamentar/documentos/publ/{nu[str(owner)]}/{ano}/{idd}.pdf' if u==1 else (f'https://www.camara.leg.br/cota-parlamentar/nota-fiscal-eletronica?ideDocumentoFiscal={idd}' if u==2 else u))
            if url!=(r['urlDocumento'] or None): bad_url+=1
            tot[str(owner)]+=c(v)
        t=ceap['meta']['totais'][str(ano)]
        dep_mis=sum(1 for k,a in ceap['por_deputado'].items() if str(ano) in a['anos'] and c(a['anos'][str(ano)]['total'])!=tot[k])
        cont[ano]=dict(linhas_fonte=len(raw),linhas_docs=len(dj['docs']),urls_divergentes=bad_url,urls_presentes=sum(1 for r in raw if r['urlDocumento']),
            deputados=t['n_deputados'],liderancas=t['n_liderancas'],lanc_dep=t['n_lancamentos_deputados'],lanc_lid=t['n_lancamentos_liderancas'],
            totais_docs_vs_ceap_divergentes=dep_mis,descartadas=ceap['meta']['linhas_descartadas'][str(ano)],
            fornecedores_pf=sum(1 for r in raw if len(re.sub(r'\D','',r['cnpjCPF']))==11),
            cnpj_invalido=sum(1 for r in raw if len(re.sub(r'\D','',r['cnpjCPF']))==14 and not cnpj_ok(re.sub(r'\D','',r['cnpjCPF']))),
            cnpj_invalido_fornecedores=collections.Counter(r['fornecedor'].strip() for r in raw if len(re.sub(r'\D','',r['cnpjCPF']))==14 and not cnpj_ok(re.sub(r'\D','',r['cnpjCPF']))).most_common(6),
            nomes_saneados=sum(1 for r in raw if len(re.sub(r'\D','',r['cnpjCPF']))!=11 and sanitize_name(r['fornecedor'])!=re.sub(r'\s{2,}',' ',r['fornecedor']).strip(' -–/.,;').strip()),
            nome_nao_informado=sum(1 for f in dj['fornecedores'] if f[0]=='nome não informado'),
            bytes_docs=os.path.getsize(os.path.join(OUT,f'ceap-docs-{ano}.json')))
    R['contagens']=cont
    # ---------- 6. página oficial (opcional): RAW OUT PAGINAS, com PAGINAS/pag-<id>-<ano>.html gravadas de
    # https://www.camara.leg.br/deputados/<id>?ano=<ano> (quadro "Cota parlamentar")
    if ARGS.paginas:
        import html as _h
        MS=['JAN','FEV','MAR','ABR','MAI','JUN','JUL','AGO','SET','OUT','NOV','DEZ']
        pag=[]
        for f in sorted(glob.glob(os.path.join(ARGS.paginas,'pag-*-*.html'))):
            i,ano=os.path.basename(f)[4:-5].split('-')
            t=open(f,encoding='utf-8',errors='ignore').read(); t=_h.unescape(re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',re.sub(r'<script.*?</script>','',t,flags=re.S))))
            k=t.find('Cota Partamentar Total'); seg=t[k:t.find('Verba de gabinete',k)]
            num=lambda x: c(x.replace('.','').replace(',','.'))
            tot=num(re.search(r'Percentual Gasto ([\d.]+,\d\d)',seg).group(1)); pm=dict(re.findall(r'\b('+'|'.join(MS)+r') ([\d.]+,\d\d)',seg))
            a=ceap['por_deputado'].get(i,{}).get('anos',{}).get(ano)
            if not a: pag.append(dict(id=i,ano=ano,erro='sem dado no ceap.json')); continue
            dm=[num(pm[m]) - c(a['meses'][k2]) if m in pm else -c(a['meses'][k2]) for k2,m in enumerate(MS)]
            pag.append(dict(id=i,ano=ano,oficial=tot/100,ceap=a['total'],dif_centavos=tot-c(a['total']),meses_iguais=sum(1 for x in dm if x==0),dif_mensal_centavos=dm))
        R['pagina_oficial']=pag
    json.dump(R,open(os.path.join(OUT,'..','verificacao_resultados.json'),'w'),ensure_ascii=False,indent=1,default=str)
    print(json.dumps(R,ensure_ascii=False,indent=1,default=str))


if __name__ == "__main__":
    main()
