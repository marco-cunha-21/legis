"""Funções comuns de montar.py e conferir.py: centavos exatos, CNPJ e limpeza de número longo no nome do fornecedor."""
import re
from decimal import Decimal
def cents(s):
    q=Decimal(str(s))*100
    if q!=q.to_integral_value(): raise ValueError(f'valor com mais de 2 casas: {s}')
    return int(q)
def digits(s): return re.sub(r'\D','',s or '')
def cnpj_ok(s):
    if len(s)!=14 or len(set(s))==1: return False
    w1=[5,4,3,2,9,8,7,6,5,4,3,2]; w2=[6]+w1
    def dv(ds,w):
        t=sum(int(a)*b for a,b in zip(ds,w))%11; return 0 if t<2 else 11-t
    return dv(s[:12],w1)==int(s[12]) and dv(s[:13],w2)==int(s[13])
def fmt_cnpj(s): return f'{s[:2]}.{s[2:5]}.{s[5:8]}/{s[8:12]}-{s[12:]}'
# qualquer sequência de dígitos (com . - / espaço entre eles) somando >= 11 dígitos
LONGNUM=re.compile(r'\d(?:[\d.\-/ ]*\d)?')
def sanitize_name(n):
    n=n or ''
    def rep(m):
        return ' ' if len(digits(m.group()))>=11 else m.group()
    n=LONGNUM.sub(rep,n)
    n=re.sub(r'\s{2,}',' ',n).strip(' -–/.,;')
    return n.strip() or 'nome não informado'
def reais(c):
    return c//100 if c%100==0 else c/100
