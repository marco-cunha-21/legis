"""Registra em OUT/fontes.json a procedência dos arquivos anuais da CEAP baixados em RAW (URL, sha256, tamanho, data).

montar.py lê fontes.json e para se o zip que vai ler não for o registrado aqui.

    python3 coleta/ceap/fontes.py <RAW> <OUT>
"""
import argparse,hashlib,json,os,datetime,zipfile
ap=argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("raw",help="pasta com Ano-AAAA.json.zip baixados de camara.leg.br/cotas/")
ap.add_argument("out",help="pasta onde fontes.json é gravado")


def main():
    A=ap.parse_args()
    RAW,OUT=A.raw,A.out
    f={}
    for ano in (2023,2024,2025,2026):
        z=os.path.join(RAW,f'Ano-{ano}.json.zip'); url=f'https://www.camara.leg.br/cotas/Ano-{ano}.json.zip'
        if not os.path.exists(z): f[str(ano)]={'url':url,'status':'ausente','motivo':'download falhou'}; continue
        h=hashlib.sha256(open(z,'rb').read()).hexdigest()
        zi=zipfile.ZipFile(z).infolist()[0]
        f[str(ano)]={'url':url,'status':'ok','sha256':h,'bytes':os.path.getsize(z),
          'baixado_em':datetime.datetime.fromtimestamp(os.path.getmtime(z),datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
          'arquivo_interno':zi.filename,'data_arquivo_interno':'%04d-%02d-%02dT%02d:%02d:%02d'%zi.date_time,
          'observacao':'2026 é ano em curso: arquivo parcial, reflete os lançamentos publicados até a data do download.' if ano==2026 else None}
        if f[str(ano)]['observacao'] is None: del f[str(ano)]['observacao']
    json.dump(f,open(os.path.join(OUT,'fontes.json'),'w'),ensure_ascii=False,indent=1); print(json.dumps(f,indent=1,ensure_ascii=False))


if __name__ == "__main__":
    main()
