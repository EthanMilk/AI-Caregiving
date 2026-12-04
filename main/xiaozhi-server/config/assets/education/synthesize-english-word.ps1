param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-z]{1,16}$')][string]$Word,
    [Parameter(Mandatory=$true)][string]$OutputPath
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$speech=New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voices=@($speech.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -in @('en-GB','en-US') })
    $voice=$voices | Sort-Object @{Expression={ if($_.VoiceInfo.Culture.Name -eq 'en-GB'){0}else{1} }} | Select-Object -First 1
    if (-not $voice) { throw 'No installed English speech voice' }
    $speech.SelectVoice($voice.VoiceInfo.Name)
    $format=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
    $speech.SetOutputToWaveFile($OutputPath,$format)
    $speech.Speak($Word)
    $speech.SetOutputToNull()
    @{locale=$voice.VoiceInfo.Culture.Name} | ConvertTo-Json -Compress
} finally { $speech.Dispose() }
