# Install Evokai Desktop for this person on Windows, with no administrator password:
#   irm https://github.com/Giordyfish/evokai/releases/latest/download/install.ps1 | iex
# It downloads the installer of the latest release, checks its SHA-256 and runs it. $env:EVOKAI_VERSION picks a version.
# To remove it: Settings, Apps, Evokai Desktop.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
& {
  $releases = 'https://github.com/Giordyfish/evokai/releases'
  $from = if ($env:EVOKAI_VERSION) { "$releases/download/v$($env:EVOKAI_VERSION)" } else { "$releases/latest/download" }
  if (-not [Environment]::Is64BitOperatingSystem) { throw 'Evokai Desktop needs a 64-bit Windows.' }
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $file = 'evokai-desktop-windows-x86_64-setup.exe'
  $folder = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid())
  New-Item -ItemType Directory $folder | Out-Null
  try {
    Write-Host "Downloading $file"
    $sums = Join-Path $folder 'SHA256SUMS'
    $setup = Join-Path $folder $file
    Invoke-WebRequest -UseBasicParsing "$from/SHA256SUMS" -OutFile $sums
    Invoke-WebRequest -UseBasicParsing "$from/$file" -OutFile $setup
    $line = Get-Content $sums | Where-Object { $_ -match "  $([regex]::Escape($file))$" }
    if (-not $line) { throw "The release does not list $file." }
    if ((Get-FileHash $setup -Algorithm SHA256).Hash -ne ($line -split ' ')[0]) {
      throw 'The file downloaded is not the one of the release: nothing was installed.'
    }
    $done = Start-Process $setup -ArgumentList '/P', '/R' -Wait -PassThru
    if ($done.ExitCode -ne 0) { throw "The installer ended with $($done.ExitCode)." }
    Write-Host 'Installed. Evokai Desktop is in the Start menu.'
  } finally {
    Remove-Item -Recurse -Force $folder -ErrorAction SilentlyContinue
  }
}
