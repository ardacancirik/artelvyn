[CmdletBinding()]
param(
    [string]$ModelRoot = (Join-Path $PSScriptRoot '../.validation/comfy-models'),
    [switch]$IncludePose
)

# Download pinned validation weights and preserve partial bytes between attempts.
$ErrorActionPreference = 'Stop'
$root = [System.IO.Path]::GetFullPath($ModelRoot)
$checkpointDir = Join-Path $root 'checkpoints'
$loraDir = Join-Path $root 'loras'
$cache = Join-Path $root 'checkpoint-chunks'
New-Item -ItemType Directory -Force $checkpointDir,$loraDir,$cache | Out-Null

$resume = {
    param([string]$Uri,[string]$File,[long]$Offset,[long]$Expected)
    $fragment = $File + '.fragment'
    $failures = 0
    while ($true) {
        $existing = if (Test-Path -LiteralPath $File) { (Get-Item -LiteralPath $File).Length } else { 0 }
        if ($existing -eq $Expected) { return }
        if ($existing -gt $Expected) { throw "Oversize cache segment $File" }
        $first = $Offset + $existing
        $size = [Math]::Min([long](32MB), $Expected - $existing)
        $last = $first + $size - 1
        if (Test-Path -LiteralPath $fragment) { Remove-Item -LiteralPath $fragment }
        $status = & curl.exe --silent --show-error --fail --location --range "$first-$last" `
            --max-time 120 --speed-time 25 --speed-limit 32768 --max-filesize $size `
            --output $fragment --write-out '%{http_code}' $Uri
        $length = if (Test-Path -LiteralPath $fragment) { (Get-Item -LiteralPath $fragment).Length } else { 0 }
        if ($status -eq '206' -and $length -gt 0 -and $length -le $size) {
            $target = [System.IO.File]::Open($File, [System.IO.FileMode]::Append)
            try {
                $source = [System.IO.File]::OpenRead($fragment)
                try { $source.CopyTo($target) } finally { $source.Dispose() }
            } finally { $target.Dispose() }
            $failures = 0
        } else {
            $failures++
            if ($failures -ge 3) { throw "Download stopped at byte $first. Run this script again to resume." }
        }
        if (Test-Path -LiteralPath $fragment) { Remove-Item -LiteralPath $fragment }
    }
}

function Install-VerifiedWeight {
    param([string]$File,[string]$Uri,[long]$Size,[string]$Hash,[string]$Cache)
    $existing = if (Test-Path -LiteralPath $File) { (Get-Item -LiteralPath $File).Length } else { 0 }
    if ($existing -gt $Size) { throw "Oversize checkpoint file $File" }
    if ($existing -lt $Size) {
        $segmentSize = [long](192MB)
        $ranges = for ($offset = $existing; $offset -lt $Size; $offset += $segmentSize) {
            [pscustomobject]@{ Offset=$offset; Bytes=[Math]::Min($segmentSize, $Size - $offset) }
        }
        $resumeText = $resume.ToString()
        $results = @($ranges | ForEach-Object -Parallel {
            $download = [scriptblock]::Create($using:resumeText)
            $partFile = Join-Path $using:Cache "$($_.Offset).part"
            & $download $using:Uri $partFile $_.Offset $_.Bytes
            $_.Offset
        } -ThrottleLimit 4)
        if ($results.Count -ne $ranges.Count) { throw "Download still incomplete for $File" }
        $target = [System.IO.File]::Open($File,[System.IO.FileMode]::Append)
        try {
            foreach ($range in $ranges) {
                $partFile = Join-Path $Cache "$($range.Offset).part"
                if ((Get-Item -LiteralPath $partFile).Length -ne $range.Bytes) { throw "Incomplete segment $partFile" }
                $source = [System.IO.File]::OpenRead($partFile)
                try { $source.CopyTo($target) } finally { $source.Dispose() }
            }
        } finally { $target.Dispose() }
    }
    if ((Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash -ne $Hash) {
        throw "SHA-256 does not match official model metadata for $File"
    }
    Write-Output "Verified $([System.IO.Path]::GetFileName($File))"
}

Install-VerifiedWeight (Join-Path $checkpointDir 'sd_xl_base_1.0.safetensors') `
    'https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/462165984030d82259a11f4367a4eed129e94a7b/sd_xl_base_1.0.safetensors' `
    6938078334 '31e35c80fc4829d14f90153f4c74cd59c90b779f6afe05a74cd6120b893f7e5b' $cache

$loraCache = Join-Path $root 'lora-chunks'
New-Item -ItemType Directory -Force $loraCache | Out-Null
Install-VerifiedWeight (Join-Path $loraDir 'pixel-art-xl.safetensors') `
    'https://huggingface.co/glabs/pixel-art-xl/resolve/7ea3bcc1e47e6282d59e7a5648416eb5686858d4/pixel-art-xl.safetensors' `
    170543052 '4234637cb80c998f41e348e6a6cb6bc20d8d038b2b0f256b6129b3b5e353eef7' $loraCache

if ($IncludePose) {
    $poseDir = Join-Path $root 'controlnet'
    $poseCache = Join-Path $root 'pose-chunks'
    New-Item -ItemType Directory -Force $poseDir,$poseCache | Out-Null
    $poseFile = Join-Path $poseDir 'xinsir-openpose-sdxl-1.0.safetensors'
    $poseHash = 'b8524e557a7df60d081f5d4a0eb109967d107df217943bf88c2d99b9ebcc06c5'
    if (Test-Path -LiteralPath $poseFile) {
        if ((Get-FileHash -LiteralPath $poseFile -Algorithm SHA256).Hash -ne $poseHash) {
            throw "SHA-256 does not match official model metadata for $poseFile"
        }
        Write-Output "Verified $([System.IO.Path]::GetFileName($poseFile))"
    } else {
        $staging = $poseFile + '.part'
        Install-VerifiedWeight $staging `
            'https://huggingface.co/xinsir/controlnet-openpose-sdxl-1.0/resolve/86d911d2a502fcf1cbfa54b22d9f0763eaa0261d/diffusion_pytorch_model.safetensors' `
            2502139104 $poseHash $poseCache
        Move-Item -LiteralPath $staging -Destination $poseFile
    }
}
