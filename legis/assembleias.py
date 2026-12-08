"""Lista das assembleias legislativas que publicam votações no SAPL."""
ASSEMBLEIAS = {
    "AM": ("https://sapl.al.am.leg.br", "Assembleia Legislativa do Amazonas"),
    "PB": ("https://sapl.al.pb.leg.br", "Assembleia Legislativa da Paraíba"),
    "PI": ("https://sapl.al.pi.leg.br", "Assembleia Legislativa do Piauí"),
    "RO": ("https://sapl.al.ro.leg.br", "Assembleia Legislativa de Rondônia"),
}

# Coletadas pelo mesmo conector SAPL, mas ainda fora do portal (12/11/2026). O SAPL delas não tem votação atual:
# em Alagoas votos e sessões param em 2019 (as matérias são de hoje); em Tocantins há sessões, pautas e matérias de
# 2025-2026 e nenhum voto nem presença. Entram no portal quando a página de
# assembleia souber mostrar uma casa sem votação atual sem dar a entender que a casa não votou nada.
SO_COLETA = {
    "AL": ("https://sapl.al.al.leg.br", "Assembleia Legislativa de Alagoas"),
    "TO": ("https://sapl.al.to.leg.br", "Assembleia Legislativa do Tocantins"),
}
