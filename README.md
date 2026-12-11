# Central de Cargas

Programa para Windows que automatiza a emissão de documentos de transporte de uma transportadora pequena:

1. lê as cargas novas no Fast Delivery (só consulta);
2. junta os XMLs das notas e calcula o frete pela tabela;
3. preenche e transmite o CT-e no GW Webtrans;
4. gera o MDF-e com CIOT, encerra o manifesto anterior do caminhão e salva os PDFs;
5. avisa no Windows e no celular quando algo precisa de uma pessoa.

Feito em Python (Playwright + Edge, CustomTkinter) e PowerShell 5.1, com ajuda do Claude.

> **Esta é uma versão de demonstração.** Nomes de empresas, CNPJs e números são exemplos. Dados de cargas, placas, motoristas, lojas e senhas não fazem parte do repositório. Sem esses cadastros e sem as contas dos sites, o programa abre mas não emite nada.

## Onde está cada coisa

| Arquivo em `Programa` | Papel |
|---|---|
| `central.py`, `visual.py`, `conversa.py` | janela principal, aparência e janela da emissão |
| `vigia.py` | acompanha a lista de cargas no Fast Delivery |
| `conferir.ps1` | junta os XMLs por carga, calcula frete e observação |
| `gw.py` | preenche o CT-e |
| `emitir.py` | transmite, baixa PDFs, MDF-e, encerramento e CIOT |
| `rota.py` | cadastra a rota que faltar |
| `complementar.py` | CT-e complementar ou reentrega |
| `cofre.py`, `navegador.py` | senhas no cofre do Windows e login nos sites |
| `whatsapp.py`, `zap.py` | envio dos PDFs |
| `historico.py`, `avisos.py` | histórico, cópia de segurança e avisos |
| `relatorio.py` | relatórios com filtros e planilha do Excel |
| `frota.py`, `limpeza.py`, `danfe.py` | cadastros, limpeza de arquivos e XMLs baixados |

## Para ajudar

Abra uma *issue* com a sugestão ou um *pull request*. Não teste a emissão em contas reais: os documentos têm valor fiscal. Não publique XMLs, PDFs, placas ou nomes.

Dependências: `py -m pip install playwright customtkinter pillow`
