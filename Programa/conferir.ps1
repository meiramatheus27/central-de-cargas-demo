# Organiza os XMLs de NF-e por empresa/placa/carga e mostra as notas que faltam.
# So le a pasta de origem (OneDrive): este script nunca altera nem apaga nada nela. Os XMLs ja usados saem pelo limpeza.py (pedido do usuario em 15/12/2026).
param(
    [string]$Fonte = "$env:USERPROFILE\OneDrive\XMLs",
    [string]$Base = (Split-Path -Parent $PSScriptRoot),
    [string]$ArquivoFrete = "$env:USERPROFILE\OneDrive\tabelafreteantt.xlsx",
    [string[]]$Baixados = @('E:\Downloads', "$env:USERPROFILE\Downloads"),
    [switch]$NaoAbrir
)
$ErrorActionPreference = 'Stop'
# o vigia e a Central podem conferir ao mesmo tempo: um espera o outro (a trava some quando o programa fecha)
$trava = New-Object Threading.Mutex($false, 'Local\ConferirXMLs')
try { [void]$trava.WaitOne(180000) } catch [Threading.AbandonedMutexException] { }
$ci = [Globalization.CultureInfo]::InvariantCulture
$br = [Globalization.CultureInfo]::GetCultureInfo('pt-BR')

function Get-Valor([string]$texto, [string]$padrao) { [regex]::Match($texto, $padrao).Groups[1].Value }
function Format-Html($t) { [Net.WebUtility]::HtmlEncode([string]$t) }
function Format-Dinheiro($v) { 'R$ ' + ([decimal]$v).ToString('N2', $br) }
function Get-Numero([string]$chave) { [int]$chave.Substring(25, 9) }

if (-not (Test-Path -LiteralPath $Fonte)) { Write-Host "Pasta de origem não encontrada: $Fonte" -ForegroundColor Red; exit 1 }

# --- Tabela de frete: le o arquivo direto, sem copia na pasta temporaria (la o antivirus chegou a sumir com ela). Funciona com a planilha aberta no Excel
function Read-TabelaFrete([string]$arquivo) {
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem  # o FileSystem e usado tambem nos XMLs
    $fs = [IO.File]::Open($arquivo, 'Open', 'Read', 'ReadWrite')
    try {
        $z = New-Object IO.Compression.ZipArchive($fs, [IO.Compression.ZipArchiveMode]::Read)
        $ler = { param($n) $r = New-Object IO.StreamReader($z.GetEntry($n).Open()); try { $r.ReadToEnd() } finally { $r.Close() } }
        $textos = @(([xml](& $ler 'xl/sharedStrings.xml')).sst.si | ForEach-Object { $_.InnerText })
        $plan = [xml](& $ler 'xl/worksheets/sheet1.xml')
    } finally { if ($z) { $z.Dispose() }; $fs.Dispose() }
    $col = $null; $saida = @{}
    foreach ($r in $plan.worksheet.sheetData.row) {
        $h = @{}
        foreach ($c in $r.c) { $v = $c.v; if ($c.t -eq 's' -and $null -ne $v) { $v = $textos[[int]$v] }; $h[($c.r -replace '\d', '')] = [string]$v }
        if (-not $col) {
            if ($h.Values -contains 'Frete TOTAL') { $col = @{}; foreach ($k in $h.Keys) { $col[$h[$k].Trim()] = $k } }
            continue
        }
        if ([string]$h[$col['Loja']] -notmatch '^\s*(\d+)\s*-\s*(.+?)\s*$') { continue }
        $loja = [int]$matches[1]; $nome = $matches[2]
        $filial = [regex]::Match([string]$h[$col['Filial']], '^CD (\w+)').Groups[1].Value.ToUpper()
        $chave = "$filial|$(([string]$h[$col['Veículo']]).Trim().ToUpper())|$loja"
        $valor = [decimal]0
        $ok = [decimal]::TryParse([string]$h[$col['Frete TOTAL']], [Globalization.NumberStyles]::Float, $ci, [ref]$valor) -and $valor -gt 0
        if ($saida.ContainsKey($chave)) { $ok = $false }
        $km = [decimal]0; $colKm = $col.Keys | Where-Object { $_ -match '^Km\s+Total$' } | Select-Object -First 1
        if ($colKm) { [void][decimal]::TryParse([string]$h[$col[$colKm]], [Globalization.NumberStyles]::Float, $ci, [ref]$km) }
        if (-not $script:lojasKm.Contains("$filial|$loja")) { $script:lojasKm["$filial|$loja"] = [ordered]@{ nome = $nome; km = [int][math]::Round($km) } }
        $saida[$chave] = [pscustomobject]@{ Nome = $nome; Valor = $valor; Ok = $ok; Linha = $r.r }
    }
    if (-not $col) { throw 'coluna "Frete TOTAL" não encontrada' }
    $saida
}
$tabela = $null; $erroTabela = ''; $lojasKm = [ordered]@{}
# A Central traz a versao nova do OneDrive para Programa\tabela_frete.xlsx (vigia.tabela_local); sem ela, le a do OneDrive (pedido do usuario em 13/12/2026)
$tabelaLocal = Join-Path $PSScriptRoot 'tabela_frete.xlsx'
if ((Test-Path -LiteralPath $tabelaLocal) -and -not $PSBoundParameters.ContainsKey('ArquivoFrete')) { $ArquivoFrete = $tabelaLocal }
try { $tabela = Read-TabelaFrete $ArquivoFrete } catch { $erroTabela = "Tabela de frete não lida: $($_.Exception.Message)" }

# --- Placa antiga (ABC1234) = placa Mercosul (ABC1C34): o 5o caractere vira letra (0=A ... 9=J). So troca se a nova estiver em placas.csv
function Get-Placa([string]$p) {
    $p = $p.Trim().ToUpper()
    if ($p -match '^[A-Z]{3}\d{4}$' -and -not $placas.ContainsKey($p)) {
        $nova = $p.Substring(0, 4) + [char](65 + [int]$p.Substring(4, 1)) + $p.Substring(5)
        if ($placas.ContainsKey($nova)) { return $nova }
    }
    return $p
}

# --- Cadastros: em Programa, ou na pasta principal se a Central ainda nao arrumou
function Get-Cadastro([string]$nome) { $v = Join-Path $Base $nome; $n = Join-Path $Base "Programa\$nome"; if ((Test-Path -LiteralPath $v) -and -not (Test-Path -LiteralPath $n)) { $v } else { $n } }

# --- Placas de cada empresa
$placas = @{}; $empresaPorCnpj = @{}
foreach ($l in Import-Csv -LiteralPath (Get-Cadastro 'placas.csv') -Delimiter ';') {
    $placas[$l.placa.Trim().ToUpper()] = $l
    $empresaPorCnpj[$l.cnpj.Trim()] = $l.empresa.Trim()
}

# --- Motorista e cavalo habituais de cada carreta
$motoristas = @{}; $arqMot = Get-Cadastro 'motoristas.csv'
if (Test-Path -LiteralPath $arqMot) { foreach ($l in Import-Csv -LiteralPath $arqMot -Delimiter ';') { $motoristas[$l.carreta.Trim().ToUpper()] = $l } }

# --- Cargas lidas do Fast Delivery
$cargas = @(); $cargaDaChave = @{}
$pastaCargas = Get-Cadastro 'Cargas'
# carga recem-criada ainda pode ser cancelada: minutos de espera antes de emitir
$minEspera = 20; $arqCfg = Join-Path $Base 'Programa\vigia.json'
if (Test-Path -LiteralPath $arqCfg) { try { $v = ([IO.File]::ReadAllText($arqCfg) | ConvertFrom-Json).espera_emissao_minutos; if ($null -ne $v) { $minEspera = [double]$v } } catch { } }
# cargas canceladas no Fast Delivery (o vigia anota): saem do resumo, mas os XMLs delas servem para a carga substituta
$canceladasFast = @{}; $arqCanc = Join-Path $Base 'Programa\canceladas.txt'
if (Test-Path -LiteralPath $arqCanc) { foreach ($x in Get-Content -LiteralPath $arqCanc) { if ($x -match '^\d+') { $canceladasFast[$matches[0]] = $true } } }
# Cargas secas marcadas na Central (seca.py): frete da tabela seca
$secas = @{}; $arqSecas = Join-Path $Base 'Programa\secas.json'
if (Test-Path -LiteralPath $arqSecas) {
    try {
        $js = [IO.File]::ReadAllText($arqSecas, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($js.cargas) { foreach ($pr in $js.cargas.PSObject.Properties) { if ($pr.Value -eq 'seca') { $secas[$pr.Name] = $true } } }
    } catch { }
}
if (Test-Path -LiteralPath $pastaCargas) {
    foreach ($f in Get-ChildItem -LiteralPath $pastaCargas -Filter *.txt | Sort-Object Name) {
        $linhas = @(Get-Content -LiteralPath $f.FullName)
        $info = @{}
        foreach ($x in $linhas) { if ($x -match '^\s*(\w+)\s*=\s*(.+?)\s*$') { $info[$matches[1]] = $matches[2] } }
        $chaves = @([regex]::Matches(($linhas -join "`n"), '(?<!\d)\d{44}(?!\d)') | ForEach-Object { $_.Value } | Select-Object -Unique)
        $c = [pscustomobject]@{ Numero = $f.BaseName; Placa = ([string]$info['placa']).ToUpper(); Data = $info['data']; Valor = $info['valor']; Motorista = $info['motorista']; Criada = $info['criada']; Chaves = $chaves }
        if ($canceladasFast.ContainsKey($c.Numero)) {
            if ($placas.ContainsKey($c.Placa)) { $Baixados += (Join-Path $Base "$($placas[$c.Placa].empresa)\$($c.Placa)\Carga $($c.Numero)") }
            continue
        }
        $cargas += $c
        foreach ($k in $chaves) { $cargaDaChave[$k] = $c }
    }
}

# --- Ler os XMLs
Write-Host "Lendo os XMLs de $Fonte ..."
$notas = @{}; $canceladas = @{}; $problemas = @(); $nomesLoja = @{}
foreach ($f in Get-ChildItem -LiteralPath $Fonte -Recurse -File -Filter *.xml) {
    try { $s = [IO.File]::ReadAllText($f.FullName) } catch { $problemas += "$($f.Name): não consegui abrir"; continue }
    if ($s -match '<tpEvento>11011[12]</tpEvento>') { $k = Get-Valor $s '<chNFe>(\d{44})</chNFe>'; if ($k) { $canceladas[$k] = $true }; continue }
    $id = Get-Valor $s '<infNFe[^>]*Id="NFe(\d{44})"'
    if (-not $id) { if ($s -notmatch 'Evento') { $problemas += "$($f.Name): não é uma NF-e" }; continue }
    if ($s -notmatch '</nfeProc>\s*$') { $problemas += "$($f.Name): arquivo incompleto ou sem autorização"; continue }
    $status = Get-Valor $s '(?s)<infProt.*?<cStat>(\d+)'
    if ($status -ne '100' -and $status -ne '150') { $problemas += "$($f.Name): nota não autorizada (código $status)"; continue }
    if ($notas.ContainsKey($id)) { continue }
    # nome de cada loja como o cliente escreve (so quando nao veio cortado em 30 letras)
    $cli = Get-Valor $s 'Cliente:\s*(.*?)\s+-\s'
    if ($cli.Length -lt 30 -and $cli -match 'LJ\s*(\d+)\s*(.+)$') { $nomesLoja[[int]$matches[1]] = $matches[2].Trim() }
    $vt = Get-Valor $s '(?s)<ICMSTot>.*?<vNF>([\d.]+)'
    $valor = [decimal]0; if ($vt) { $valor = [decimal]::Parse($vt, $ci) }
    $notas[$id] = [pscustomobject]@{
        Chave = $id; Nota = Get-Numero $id; Arquivo = $f.FullName; Valor = $valor
        Placa = Get-Placa (Get-Valor $s '<placa>([^<]+)'); Data = Get-Valor $s '<dhEmi>(\d{4}-\d\d-\d\d)'
        Transp = Get-Valor (Get-Valor $s '(?s)<transporta>(.*?)</transporta>') '<CNPJ>(\w+)'
    }
}

# --- Copiar para as pastas
$limpas = @{}; $arqLimpas = Join-Path $Base 'Programa\limpas.txt'  # notas de cargas ja emitidas e limpas (limpeza.py)
if (Test-Path -LiteralPath $arqLimpas) { foreach ($x in [IO.File]::ReadAllLines($arqLimpas)) { $limpas[$x.Trim()] = $true } }
$copiadas = 0
foreach ($n in $notas.Values) {
    $carga = $cargaDaChave[$n.Chave]
    if (-not $carga -and $limpas.ContainsKey($n.Chave)) { continue }
    $placa = $n.Placa; if ($carga -and $carga.Placa) { $placa = $carga.Placa }
    if ($placa -notmatch '^[A-Z0-9]{7}$') { $placa = 'SEM PLACA' }
    $empresa = 'Placa desconhecida'; if ($placas.ContainsKey($placa)) { $empresa = $placas[$placa].empresa }
    $raiz = Join-Path $Base "$empresa\$placa"
    $placaNota = $n.Placa; if ($placaNota -notmatch '^[A-Z0-9]{7}$') { $placaNota = 'SEM PLACA' }  # a da carga pode ser outra
    $solta = Join-Path $Base "Programa\Sem carga\$placaNota\$($n.Data)\$($n.Chave).xml"
    if ($carga) { $destino = Join-Path $raiz "Carga $($carga.Numero)\$($n.Chave).xml" } else { $destino = $solta }
    if (Test-Path -LiteralPath $destino) { continue }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destino) | Out-Null
    # A nota estava em "Sem carga" e agora a carga e conhecida: muda de pasta
    if ($carga -and (Test-Path -LiteralPath $solta)) { Move-Item -LiteralPath $solta -Destination $destino }
    else { Copy-Item -LiteralPath $n.Arquivo -Destination $destino; $copiadas++ }
}

# --- XMLs baixados a mao (Meu Danfe) ou no zip do GW: so os que faltam em alguma carga
$faltando = @{}
foreach ($c in $cargas) {
    $empresa = 'Placa desconhecida'; if ($placas.ContainsKey($c.Placa)) { $empresa = $placas[$c.Placa].empresa }
    foreach ($k in $c.Chaves) {
        $d = Join-Path $Base "$empresa\$($c.Placa)\Carga $($c.Numero)\$k.xml"
        if (-not (Test-Path -LiteralPath $d)) { $faltando[$k] = $d }
    }
}
function Import-Baixado([string]$nome, [byte[]]$bytes) {
    $t = [Text.Encoding]::UTF8.GetString($bytes)
    $id = Get-Valor $t '<infNFe[^>]*Id="NFe(\d{44})"'
    if (-not $id -or -not $faltando.ContainsKey($id)) { return }
    if ($t -notmatch '</nfeProc>\s*$' -or (Get-Valor $t '(?s)<infProt.*?<cStat>(\d+)') -notmatch '^1[05]0$') { $script:problemas += "${nome}: baixado incompleto ou sem autorização"; return }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $faltando[$id]) | Out-Null
    [IO.File]::WriteAllBytes($faltando[$id], $bytes)
    $faltando.Remove($id); $script:copiadas++
}
if ($faltando.Count) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $desde = (Get-Date).AddDays(-7)
    foreach ($p in $Baixados) {
        if (-not (Test-Path -LiteralPath $p)) { continue }
        foreach ($f in Get-ChildItem -LiteralPath $p -File | Where-Object { $_.LastWriteTime -gt $desde -and $_.Length -lt 50MB -and ($_.Extension -eq '.xml' -or $_.Name -like 'ArquivosBaixadosXML*.zip') }) {
            try {
                if ($f.Extension -eq '.xml') { Import-Baixado $f.Name ([IO.File]::ReadAllBytes($f.FullName)); continue }
                $zip = [IO.Compression.ZipFile]::OpenRead($f.FullName)
                try {
                    foreach ($e in $zip.Entries | Where-Object { $_.Name -like '*.xml' -and $_.Length -lt 20MB }) {
                        $mem = New-Object IO.MemoryStream; $st = $e.Open()
                        try { $st.CopyTo($mem) } finally { $st.Close() }
                        Import-Baixado $e.Name $mem.ToArray()
                    }
                } finally { $zip.Dispose() }
            } catch { $problemas += "$($f.Name): não consegui ler ($($_.Exception.Message))" }
        }
    }
}

# --- Conferir cada carga (vale tambem XML que voce colocou na pasta a mao)
$resumo = @()
foreach ($c in $cargas) {
    $empresa = 'Placa desconhecida'; $cnpj = ''
    if ($placas.ContainsKey($c.Placa)) { $empresa = $placas[$c.Placa].empresa; $cnpj = $placas[$c.Placa].cnpj }
    $pasta = Join-Path $Base "$empresa\$($c.Placa)\Carga $($c.Numero)"
    $soma = [decimal]0; $tem = 0; $faltam = @(); $transps = @{}; $canc = @(); $outraPlaca = @(); $lojas = @{}
    # valor, peso e loja por nota, lidos do Fast Delivery pelo vigia: valem para as notas sem XML
    # $ordem: a lista de la vem na ordem das entregas, e a OBS segue essa ordem
    $dados = @{}; $ordem = @{}; $nomeFast = @{}; $origemFast = ''; $semChave = @(); $arqJson = Join-Path $pastaCargas "$($c.Numero).json"
    if (Test-Path -LiteralPath $arqJson) {
        try { $j = [IO.File]::ReadAllText($arqJson) | ConvertFrom-Json; $origemFast = ([string]$j.origem).ToUpper(); foreach ($x in @($j.notas) + @($j.sem_chave | Where-Object { $_ })) { if ($x.chave) { $dados[[string]$x.chave] = $x }; if (-not $ordem.ContainsKey([int]$x.loja)) { $ordem[[int]$x.loja] = $ordem.Count }; if ($x.nome_loja) { $nomeFast[[int]$x.loja] = ([string]$x.nome_loja).Trim() } }; $semChave = @($j.sem_chave | Where-Object { $_ }) }
        catch { $dados = @{}; $problemas += "$($c.Numero).json: não consegui ler" }
    }
    foreach ($k in $c.Chaves) {
        if ($canceladas.ContainsKey($k)) { $canc += Get-Numero $k }
        $arq = Join-Path $pasta "$k.xml"
        if (-not (Test-Path -LiteralPath $arq)) { $faltam += $k; continue }
        $s = [IO.File]::ReadAllText($arq); $tem++
        $vt = Get-Valor $s '(?s)<ICMSTot>.*?<vNF>([\d.]+)'; if ($vt) { $soma += [decimal]::Parse($vt, $ci) }
        $cli = Get-Valor $s 'Cliente:\s*(.*?)\s+-\s'; $num = 0; $nomeLoja = 'SEM LOJA'
        if ($cli -match 'LJ\s*(\d+)\s*(.*)$') { $num = [int]$matches[1]; $nomeLoja = $matches[2].Trim() }
        $cidade = (Get-Valor $s '(?s)<emit>.*?<xMun>([^<]+)').ToUpper()
        $kl = "$num|$cidade"
        # o cliente corta o nome da loja em 30 letras
        if (-not $lojas.ContainsKey($kl)) { $lojas[$kl] = [pscustomobject]@{ Num = $num; Nome = $nomeLoja; Cortado = ($cli.Length -ge 30); Origem = ($cidade -split ' ')[0]; Qtd = 0 } }
        $lojas[$kl].Qtd++
        $t = Get-Valor (Get-Valor $s '(?s)<transporta>(.*?)</transporta>') '<CNPJ>(\w+)'; $transps[$t] = 1 + [int]$transps[$t]
        if ((Get-Placa (Get-Valor $s '<placa>([^<]+)')) -ne $c.Placa) { $outraPlaca += Get-Numero $k }
    }
    $semDados = 0
    foreach ($k in $faltam) {
        $x = $dados[$k]; if (-not $x) { $semDados++; continue }
        $soma += [decimal]::Parse([string]$x.valor, $ci); $num = [int]$x.loja; $kl = "$num|$origemFast"
        if (-not $lojas.ContainsKey($kl)) {
            $nomeLoja = $nomesLoja[$num]; $cortado = -not $nomeLoja; if ($cortado) { $nomeLoja = [string]$x.nome_loja }
            $lojas[$kl] = [pscustomobject]@{ Num = $num; Nome = $nomeLoja; Cortado = $cortado; Origem = ($origemFast -split ' ')[0]; Qtd = 0 }
        }
        $lojas[$kl].Qtd++
    }
    # notas do outro CNPJ sem chave no Fast Delivery (vigia.do_outro_cnpj): contam na soma e nas lojas, como as outras que ficam de fora
    foreach ($x in $semChave) {
        $soma += [decimal]::Parse([string]$x.valor, $ci); $num = [int]$x.loja; $kl = "$num|$origemFast"
        if (-not $lojas.ContainsKey($kl)) {
            $nomeLoja = $nomesLoja[$num]; $cortado = -not $nomeLoja; if ($cortado) { $nomeLoja = [string]$x.nome_loja }
            $lojas[$kl] = [pscustomobject]@{ Num = $num; Nome = $nomeLoja; Cortado = $cortado; Origem = ($origemFast -split ' ')[0]; Qtd = 0 }
        }
        $lojas[$kl].Qtd++
    }
    $avisos = @()
    if ($semChave) { $avisos += "$($semChave.Count) nota(s) do outro CNPJ sem chave no Fast Delivery: ficam de fora do CT-e" }
    if ($c.Criada) { $ate = [datetime]::ParseExact($c.Criada, 'yyyy-MM-dd HH:mm:ss', $ci).AddMinutes($minEspera); if ($ate -gt (Get-Date)) { $avisos += "NÃO EMITA ANTES DAS $($ate.ToString('HH:mm')): o cliente ainda pode cancelar e refazer" } }
    if ($faltam -and -not $semDados) { $avisos += "$($faltam.Count) nota(s) sem XML: a emissão não precisa deles" }
    foreach ($t in $transps.Keys) {
        if ($t -ne $cnpj) {
            $nome = 'não informada'; if ($t) { $nome = $t; if ($empresaPorCnpj.ContainsKey($t)) { $nome = $empresaPorCnpj[$t] } }
            $avisos += "$($transps[$t]) nota(s) com transportadora: $nome"
        }
    }
    if ($outraPlaca) { $avisos += 'Placa diferente na(s) nota(s): ' + ($outraPlaca -join ', ') }
    if ($canc) { $avisos += 'CANCELADA(S): ' + ($canc -join ', ') }
    if (-not $semDados -and $c.Valor -and $soma -ne [decimal]::Parse($c.Valor, $ci)) { $avisos += "Soma não bate com o Fast Delivery ($(Format-Dinheiro ([decimal]::Parse($c.Valor, $ci))))" }
    # --- Frete: vale a loja mais cara da carga
    $veic = ''; if ($placas.ContainsKey($c.Placa)) { $veic = ([string]$placas[$c.Placa].veiculo).Trim().ToUpper() }
    $confirmar = $veic.EndsWith('?'); $veic = $veic.TrimEnd('?')
    $ehSeca = $secas.ContainsKey($c.Numero) -and $veic.EndsWith('_FRIO')  # carga seca num caminhao de frio: tabela seca (seca.py, 16/12/2026)
    if ($ehSeca) { $veic = $veic -replace '_FRIO$', '' }
    $frete = [decimal]0; $freteOk = ($lojas.Count -gt 0); $partes = @()
    if ($erroTabela) { $freteOk = $false; $avisos += $erroTabela }
    elseif (-not $placas.ContainsKey($c.Placa)) { $freteOk = $false; $avisos += 'Placa fora da frota: confira a carga com o Fast Delivery' }  # 15/12/2026: a 0000 (placa desconhecida) caiu na conta da Empresa B
    elseif (-not $veic) { $freteOk = $false; $avisos += 'Tipo de veículo não informado em placas.csv' }
    foreach ($j in ($lojas.Values | Sort-Object @{e = { if ($ordem.ContainsKey([int]$_.Num)) { $ordem[[int]$_.Num] } else { 9999 } } }, @{e = 'Qtd'; Descending = $true }, Num)) {
        $nome = $j.Nome
        if ($tabela -and $veic) {
            $lin = $tabela["$($j.Origem)|$veic|$($j.Num)"]
            if (-not $lin) { $freteOk = $false; $avisos += "Loja $($j.Num) $nome sem frete na tabela para $veic" }
            elseif (-not $lin.Ok) { $freteOk = $false; $avisos += "Frete inválido na tabela, linha $($lin.Linha) (loja $($j.Num))" }
            else { if ($lin.Valor -gt $frete) { $frete = $lin.Valor } }
            if ($lin -and $j.Cortado) { $nome = $lin.Nome }
        }
        # na OBS vale o nome do Fast Delivery; a tabela de frete pode chamar a loja de outro jeito (pedido do usuario em 10/12/2026)
        if ($nomeFast.ContainsKey([int]$j.Num)) { $nome = $nomeFast[[int]$j.Num] }
        $partes += "$($j.Qtd) NFS LJ $nome"
    }
    if ($semDados) { $freteOk = $false; $avisos += 'Frete só é calculado com a carga completa' }
    if ($confirmar) { $avisos += "Veículo $veic a confirmar em placas.csv" }
    $textoFrete = 'VERIFICAR'; if ($freteOk) { $textoFrete = $frete.ToString('0.00', $br) }
    # --- Motorista: vale o do Fast Delivery; o habitual so serve para comparar
    $hab = $motoristas[$c.Placa]; $cavalo = ''; $motorista = [string]$c.Motorista
    if ($hab) { $cavalo = $hab.cavalo }
    # grafia diferente no Fast Delivery: usa o nome correto
    if ($hab -and $hab.nome_no_fastdelivery -and $motorista.Trim() -eq $hab.nome_no_fastdelivery.Trim()) { $motorista = $hab.motorista.Trim() }
    if (-not $motorista) { $motorista = 'VERIFICAR'; $avisos += 'Motorista não lido do Fast Delivery' }
    elseif ($hab -and $hab.motorista.Trim() -ne $motorista.Trim()) { $cavalo = 'VERIFICAR'; $avisos += "Motorista diferente do habitual ($($hab.motorista)): confira também o cavalo" }
    $obs = "PLACA: $($c.Placa)`r`n`r`nROMANEIO: $($c.Numero)`r`n`r`n$($partes -join ' ; ')"
    $anotacao = "$obs`r`n`r`n$textoFrete"
    if ($lojas.Count) {
        # a OBS do CT-e, que o gw.py le. Fica em Programa porque a pessoa nao usa
        $textos = Join-Path $Base 'Programa\Textos'; New-Item -ItemType Directory -Force -Path $textos | Out-Null
        [IO.File]::WriteAllText((Join-Path $textos "$($c.Numero) - obs-cte.txt"), $obs, (New-Object Text.UTF8Encoding($true)))
    }
    $resumo += [pscustomobject]@{ Motorista = $motorista; Cavalo = $cavalo; Anotacao = $anotacao; Frete = $textoFrete; Seca = $ehSeca; Carga = $c.Numero; Placa = $c.Placa; Empresa = $empresa; Data = $c.Data; Total = $c.Chaves.Count; Tem = $tem; Faltam = @($faltam | Sort-Object); Soma = $soma; Avisos = $avisos }
}
$soltas = @($notas.Values | Where-Object { -not $cargaDaChave.ContainsKey($_.Chave) -and -not $limpas.ContainsKey($_.Chave) })
$totalFaltam = 0; foreach ($r in $resumo) { $totalFaltam += $r.Faltam.Count }

# --- Resumo para o vigia (vigia.py)
$pastaProg = Join-Path $Base 'Programa'
# nome e Km Total de cada loja: o rota.py usa para criar a rota que faltar no GW
if ($tabela -and $lojasKm.Count -and (Test-Path -LiteralPath $pastaProg)) { [IO.File]::WriteAllText((Join-Path $pastaProg 'lojas_km.json'), (ConvertTo-Json $lojasKm), (New-Object Text.UTF8Encoding($false))) }
if (Test-Path -LiteralPath $pastaProg) { [IO.File]::WriteAllText((Join-Path $pastaProg 'resumo.json'), (ConvertTo-Json -InputObject @($resumo | Select-Object Carga, Placa, Empresa, Motorista, Total, Tem, Faltam, Frete, Seca, Avisos) -Depth 4), (New-Object Text.UTF8Encoding($false))) }

# --- Resumo na tela
Write-Host ''
$resumo | Format-Table Carga, Placa, Empresa, Total, Tem, @{n = 'Faltam'; e = { $_.Faltam.Count } }, @{n = 'Soma'; e = { Format-Dinheiro $_.Soma }; a = 'Right' }, @{n = 'Frete'; e = { $_.Frete }; a = 'Right' } -AutoSize | Out-String | Write-Host
Write-Host "Notas novas copiadas: $copiadas | Faltando: $totalFaltam | Sem carga cadastrada: $($soltas.Count) | Arquivos com problema: $($problemas.Count)"

# --- Resumo em pagina, com as cores da Central (visual.py)
$tema = 'light'; $arqTema = Join-Path $pastaProg 'visual.json'
if (Test-Path -LiteralPath $arqTema) { try { $tema = [string]([IO.File]::ReadAllText($arqTema) | ConvertFrom-Json).tema } catch { } }
$feitas = @{}; $arqFeitas = Join-Path $pastaProg 'emitidas.txt'
if (Test-Path -LiteralPath $arqFeitas) { foreach ($n in ([IO.File]::ReadAllText($arqFeitas) -split '\s+')) { if ($n) { $feitas[$n.Trim([char]0xFEFF)] = 1 } } }
$abertas = @($resumo | Where-Object { -not $feitas.ContainsKey([string]$_.Carga) }); $prontas = @($resumo | Where-Object { $feitas.ContainsKey([string]$_.Carga) })
$faltamAbertas = 0; foreach ($r in $abertas) { $faltamAbertas += $r.Faltam.Count }
function Add-Carga($r, $emitida) {
    $data = [string]$r.Data; if ($data -match '^(\d{4})-(\d\d)-(\d\d)') { $data = "$($matches[3])/$($matches[2])/$($matches[1])" }
    $frete = 'a verificar'; $valor = [decimal]0; if ([decimal]::TryParse([string]$r.Frete, [Globalization.NumberStyles]::Number, $br, [ref]$valor)) { $frete = Format-Dinheiro $valor }
    $et = '<span class="et verde">XMLs completos</span>'
    if ($emitida) { $et = '<span class="et verde">Emitida</span>' } elseif ($r.Faltam.Count) { $et = "<span class='et amarelo'>$(if ($r.Faltam.Count -eq 1) { 'Falta 1 XML' } else { "Faltam $($r.Faltam.Count) XMLs" })</span>" }
    if ($r.Frete -eq 'VERIFICAR') { $et = '<span class="et vermelho">Frete a verificar</span>' + $et }
    $lojas = ((([string]$r.Anotacao) -split 'ROMANEIO: \d+\s+')[-1] -split "`r`n`r`n")[0]
    $cav = ''; if ($r.Cavalo) { $cav = " &bull; Cavalo $(Format-Html $r.Cavalo)" }
    [void]$h.Append("<article><div class='topo'><div class='placa'><i></i><b>$(Format-Html $r.Placa)</b></div><div class='quem'><strong>$(Format-Html $r.Motorista)</strong><span>Carga $(Format-Html $r.Carga) &bull; $(Format-Html $r.Empresa)$cav &bull; $(Format-Html $data)</span></div><div class='ets'>$et</div></div>")
    [void]$h.Append("<dl><div><dt>Frete</dt><dd>$frete</dd></div><div><dt>Notas</dt><dd>$($r.Total)</dd></div><div><dt>XMLs recebidos</dt><dd>$($r.Tem) de $($r.Total)</dd></div><div><dt>Valor das notas</dt><dd>$(Format-Dinheiro $r.Soma)</dd></div></dl>")
    if ($lojas) { [void]$h.Append("<div class='lojas'><p>$(Format-Html $lojas)</p><button data-k='$((Format-Html $r.Anotacao) -replace "'", '&#39;' -replace "`r`n", '&#10;')'>Copiar anota&ccedil;&atilde;o</button></div>") }
    $av = @($r.Avisos | Where-Object { $_ -and $_ -notmatch 'nota\(s\) sem XML' })
    if ($av) { [void]$h.Append("<ul class='avisos'>$(($av | ForEach-Object { "<li>$(Format-Html $_)</li>" }) -join '')</ul>") }
    if ($r.Faltam.Count -and -not $emitida) {
        [void]$h.Append("<details><summary>Ver as notas sem XML ($($r.Faltam.Count))</summary><table><tr><th>Nota</th><th>Chave</th><th></th></tr>")
        foreach ($k in $r.Faltam) { [void]$h.Append("<tr><td>$(Get-Numero $k)</td><td class='chave'>$k</td><td><button data-k='$k'>Copiar</button></td></tr>") }
        [void]$h.Append('</table></details>')
    }
    [void]$h.Append('</article>')
}
$h = New-Object Text.StringBuilder
[void]$h.Append("<!DOCTYPE html><html lang='pt-BR' data-tema='$(if ($tema -eq 'dark') { 'dark' } else { 'light' })'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>Resumo das notas</title>")
[void]$h.Append(@'
<style>
:root{--fundo:#F1F4F3;--cartao:#FFF;--borda:#DBE2E0;--texto:#16252A;--suave:#55666B;--acao:#0B746F;--acao2:#095C58;--verde:#DDF3E4;--verdeL:#14633A;--amarelo:#FCEFC9;--amareloL:#7A5200;--vermelho:#FBE1DE;--vermelhoL:#A12A1F;--campo:#F7F9F8}
[data-tema=dark]{--fundo:#14191B;--cartao:#1E2528;--borda:#2E383B;--texto:#E8EEEC;--suave:#9FAEB2;--acao:#12857F;--acao2:#0E6C67;--verde:#173A26;--verdeL:#8FDDAE;--amarelo:#40330F;--amareloL:#F0CC74;--vermelho:#45201D;--vermelhoL:#F3A79F;--campo:#171D1F;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--fundo);color:var(--texto);font:14px/1.45 "Segoe UI",sans-serif}
header{background:#17343A;color:#fff;padding:22px 24px}header>div,main{max-width:1040px;margin:auto}h1{font-size:22px;font-weight:600;margin:0}header p{margin:4px 0 0;color:#DCE8E8}
main{max-width:1088px;padding:20px 24px 48px}h2{font-size:17px;font-weight:600;margin:28px 0 12px}h2 small{color:var(--suave);font-size:14px;font-weight:400}
.num{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.num div{background:var(--cartao);border:1px solid var(--borda);border-radius:10px;padding:10px 16px;display:flex;align-items:center;gap:10px;color:var(--suave)}.num b{font-size:26px;font-weight:600;color:var(--texto)}
article,.caixa{background:var(--cartao);border:1px solid var(--borda);border-radius:12px;padding:16px;margin-bottom:10px}
.topo{display:flex;align-items:center;gap:14px}.quem{flex:1;min-width:0}.quem strong{display:block;font-size:16px;font-weight:600}.quem span{color:var(--suave);font-size:13px}
.placa{width:104px;height:44px;flex:none;background:#fff;border:1px solid #8B989B;border-radius:6px;padding:3px 2px;text-align:center;color:#16252A}.placa i{display:block;height:9px;background:#0B3B94}.placa b{font:600 19px/27px Bahnschrift,"Segoe UI",sans-serif}
.ets{display:flex;flex-wrap:wrap;gap:6px;justify-content:flex-end}.et{border-radius:8px;padding:4px 10px;font-size:12px;font-weight:600;white-space:nowrap}.verde{background:var(--verde);color:var(--verdeL)}.amarelo{background:var(--amarelo);color:var(--amareloL)}.vermelho{background:var(--vermelho);color:var(--vermelhoL)}
dl{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0 0}dt{color:var(--suave);font-size:12px}dd{margin:0;font-size:15px;font-weight:600}
.lojas{display:flex;gap:12px;align-items:center;background:var(--campo);border:1px solid var(--borda);border-radius:8px;padding:8px 8px 8px 12px;margin-top:14px}.lojas p{flex:1;margin:0}
.avisos{margin:12px 0 0;padding-left:18px;color:var(--amareloL);font-size:13px}
button{font:13px "Segoe UI",sans-serif;background:var(--cartao);color:var(--texto);border:1px solid var(--borda);border-radius:8px;padding:6px 12px;cursor:pointer;white-space:nowrap}button:hover{border-color:var(--acao)}button.ok{background:var(--acao);border-color:var(--acao);color:#fff}button:focus-visible,summary:focus-visible,a:focus-visible{outline:2px solid var(--acao);outline-offset:2px}
details{margin-top:12px}summary{cursor:pointer;font-weight:600;color:var(--suave)}table{border-collapse:collapse;width:100%;margin-top:8px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--borda)}th{color:var(--suave);font-size:12px;font-weight:400}.chave{font-family:Consolas,monospace;font-size:13px;word-break:break-all}
pre{font:13px Consolas,monospace;background:var(--campo);border:1px solid var(--borda);border-radius:8px;padding:12px;white-space:pre-wrap;word-break:break-all;max-height:300px;overflow:auto}a{color:var(--acao)}[data-tema=dark] a{color:#8FDDAE}p.nada{color:var(--suave)}
@media(max-width:700px){.num,dl{grid-template-columns:repeat(2,1fr)}.topo{flex-wrap:wrap}}
</style></head><body>
'@)
[void]$h.Append("<header><div><h1>Resumo das notas</h1><p>Atualizado em $((Get-Date).ToString('dd/MM/yyyy')) &agrave;s $((Get-Date).ToString('HH:mm'))</p></div></header><main>")
[void]$h.Append("<div class='num'><div><b>$($abertas.Count)</b>Para emitir</div><div><b>$faltamAbertas</b>XMLs faltando</div><div><b>$($prontas.Count)</b>J&aacute; emitidas</div><div><b>$($soltas.Count)</b>XMLs sem carga</div></div>")
$porEmpresa = @{e = { $_.Empresa -eq 'Empresa B' } }, @{e = 'Carga'; Descending = $true }  # a Empresa B fica por ultimo, como na tela de caminhoes
[void]$h.Append('<h2>Para emitir</h2>')
if ($abertas) { foreach ($r in ($abertas | Sort-Object $porEmpresa)) { Add-Carga $r $false } } else { [void]$h.Append('<p class="nada">Nenhuma carga esperando.</p>') }
if ($faltamAbertas) {
    $msg = "Olá! Não recebemos os XMLs das notas abaixo. Podem reenviar, por favor?`n"
    foreach ($r in ($abertas | Where-Object { $_.Faltam.Count })) { $msg += "`nCarga $($r.Carga) - placa $($r.Placa)`n"; foreach ($k in $r.Faltam) { $msg += "NF $(Get-Numero $k) - chave $k`n" } }
    [void]$h.Append("<div class='caixa'><strong>Como conseguir os XMLs que faltam</strong><p>Copie a chave da nota, cole no <a href='https://meudanfe.com.br/' target='_blank' rel='noopener'>meudanfe.com.br</a> e use Baixar XML. O arquivo entra sozinho na carga.</p><details><summary>Ou pedir ao cliente: mensagem pronta</summary><pre id='msg'>$(Format-Html $msg)</pre><button data-de='msg'>Copiar mensagem</button></details></div>")
}
if ($prontas) { [void]$h.Append('<h2>J&aacute; emitidas</h2>'); foreach ($r in ($prontas | Sort-Object $porEmpresa)) { Add-Carga $r $true } }
if ($soltas) {
    [void]$h.Append('<h2>XMLs recebidos sem carga</h2><div class="caixa">Chegaram no OneDrive, mas nenhuma carga lida no Fast Delivery usa estas notas.<table><tr><th>Placa</th><th>Data</th><th>Notas</th></tr>')
    foreach ($g in ($soltas | Group-Object Placa, Data | Sort-Object Name)) { $p = $g.Group[0]; $pl = [string]$p.Placa; if (-not $pl) { $pl = 'Sem placa na nota' }; $dt = [string]$p.Data; if ($dt -match '^(\d{4})-(\d\d)-(\d\d)') { $dt = "$($matches[3])/$($matches[2])/$($matches[1])" }; [void]$h.Append("<tr><td>$(Format-Html $pl)</td><td>$(Format-Html $dt)</td><td>$($g.Count)</td></tr>") }
    [void]$h.Append('</table></div>')
}
if ($problemas) { [void]$h.Append('<h2>Arquivos ignorados</h2><div class="caixa"><ul>'); foreach ($p in $problemas) { [void]$h.Append("<li>$(Format-Html $p)</li>") }; [void]$h.Append('</ul></div>') }
[void]$h.Append('</main><script>document.querySelectorAll("button").forEach(function(b){var antes=b.textContent;b.onclick=function(){var t=document.createElement("textarea");t.value=b.dataset.de?document.getElementById(b.dataset.de).textContent:b.dataset.k;document.body.appendChild(t);t.select();var ok=document.execCommand("copy");t.remove();b.focus();b.textContent=ok?"Copiado":"Copie na mão";b.classList.toggle("ok",ok);if(antes!="Copiar")setTimeout(function(){b.textContent=antes;b.classList.remove("ok")},2000)}})</script></body></html>')
$saida = Get-Cadastro 'Resumo.html'
[IO.File]::WriteAllText($saida, $h.ToString(), (New-Object Text.UTF8Encoding($true)))
Write-Host "Resumo salvo em $saida"
if (-not $NaoAbrir) { Start-Process $saida }
