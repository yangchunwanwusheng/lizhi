param(
    [Parameter(Mandatory)][string]$Frozen,
    [Parameter(Mandatory)][string]$Audio,
    [switch]$AllCases
)
$ErrorActionPreference = 'Stop'
$cases = Get-Content -LiteralPath (Join-Path $Frozen 'holdout-inputs.jsonl') -Encoding UTF8 | ConvertFrom-Json
if (-not $AllCases) {
    $cases = $cases | Group-Object { $_.project.package } | ForEach-Object { $_.Group[0] }
}
$directory = New-Item -ItemType Directory -Path $Audio -ErrorAction Stop
$voice = New-Object -ComObject SAPI.SpVoice
$token = $voice.GetVoices() | Where-Object { $_.GetDescription() -like '*Huihui*' } | Select-Object -First 1
if (-not $token) { throw 'The Microsoft Huihui Desktop SAPI voice is required.' }
$voice.Voice = $token
$rendered = @{}
foreach ($case in $cases) {
    $path = Join-Path $directory.FullName ($case.id + '.wav')
    $words = $case.before.answer
    if ($rendered.ContainsKey($words)) {
        Copy-Item -LiteralPath $rendered[$words] -Destination $path
        continue
    }
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Open($path, 3, $false)
    try {
        $voice.AudioOutputStream = $stream
        [void]$voice.Speak($words)
    } finally {
        $stream.Close()
    }
    $rendered[$words] = $path
}
$voice.Voice.GetDescription()
