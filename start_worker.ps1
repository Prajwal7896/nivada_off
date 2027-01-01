$ErrorActionPreference = "Stop"

Set-Location "D:\project\nivadaAI"

$existing = Get-CimInstance Win32_Process -Filter "name='python.exe'" |
    Where-Object { $_.CommandLine -match '-m backend\.worker' }

if ($existing) {
    Write-Output "NIVADA worker already running. Skipping startup."
    exit 0
}

$encrypted = Get-Content ".\worker_database.cred" -Raw
$secure = ConvertTo-SecureString $encrypted
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)

try {
    $env:DATABASE_URL = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
}
finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
}

& ".\venv\Scripts\python.exe" -m backend.worker
