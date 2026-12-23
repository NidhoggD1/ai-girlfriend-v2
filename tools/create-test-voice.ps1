# Windows-only bootstrap for a synthetic, non-personal acceptance-test voice.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$root = Split-Path $PSScriptRoot -Parent
$directory = Join-Path $root 'app\voices\system-test'
$audio = Join-Path $directory 'ref_audio.wav'
$text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('5L2g5aW977yM5oiR5piv5pys5Zyw6K+t6Z+z57O757uf44CC6L+Z5piv5LiA5q6155So5LqO5rWL6K+V6K+G5Yir5ZKM5ZCI5oiQ5rWB56iL55qE5Y+C6ICD5b2V6Z+z44CC'))
if (Test-Path -LiteralPath $audio) { Write-Output 'Synthetic test voice already exists.'; exit 0 }
New-Item -ItemType Directory -Path $directory -Force | Out-Null
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $speaker.SelectVoice('Microsoft Huihui Desktop')
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
    $speaker.SetOutputToWaveFile($audio, $format)
    $speaker.Speak($text)
} finally { $speaker.Dispose() }
[IO.File]::WriteAllText((Join-Path $directory 'ref_text.txt'), $text, [Text.UTF8Encoding]::new($false))
[IO.File]::WriteAllText((Join-Path $directory 'source.json'), '{"source":"Windows System.Speech / Microsoft Huihui Desktop","purpose":"synthetic local acceptance test; not a human voice recording"}', [Text.UTF8Encoding]::new($false))
Write-Output 'Created system-test reference audio and matching text.'
