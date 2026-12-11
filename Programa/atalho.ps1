# Poe a Central de Cargas no Menu Iniciar e faz ela abrir junto com o Windows neste computador.
# Para nao abrir mais com o Windows: Gerenciador de Tarefas > Aplicativos de inicializacao > Central de Cargas > Desabilitar.
foreach ($pasta in 'Programs', 'Startup') {
    $lnk = Join-Path ([Environment]::GetFolderPath($pasta)) 'Central de Cargas.lnk'
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
    $s.TargetPath = (Get-Command pyw.exe -ErrorAction Stop).Source
    $s.Arguments = "-3 `"$PSScriptRoot\central.py`""
    $s.WorkingDirectory = $PSScriptRoot
    $s.IconLocation = "$PSScriptRoot\central.ico"
    $s.Description = 'Vigiar cargas e emitir CT-e e MDF-e'
    $s.Save()
    Get-Item $lnk | Select-Object FullName, Length | Format-List
}