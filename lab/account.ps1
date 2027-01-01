# Make a disposable Windows machine a server for backend/tests/servers: start OpenSSH with
# the given default shell and create an ordinary account with a password. What the tests
# need to know goes to the given file. Run as administrator.
# Usage: lab/account.ps1 -Shell cmd|powershell -File FILE
param(
    [Parameter(Mandatory)][ValidateSet('cmd', 'powershell')][string]$Shell,
    [Parameter(Mandatory)][string]$File
)
$ErrorActionPreference = 'Stop'
if (-not ($env:CI -or $env:NESTYX_DISPOSABLE)) {
    throw 'This creates an account and opens the machine for SSH. Set NESTYX_DISPOSABLE=1 if you can throw it away afterwards.'
}

if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
    Add-WindowsCapability -Online -Name 'OpenSSH.Server~~~~0.0.1.0' | Out-Null
}
$program = @{
    cmd        = "$env:SystemRoot\System32\cmd.exe"
    powershell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
}[$Shell]
New-Item 'HKLM:\SOFTWARE\OpenSSH' -Force | Out-Null
New-ItemProperty 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell -Value $program -Force | Out-Null

$user = 'nestyx-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$password = 'Aa1!' + [guid]::NewGuid().ToString('N')
New-LocalUser $user -Password (ConvertTo-SecureString $password -AsPlainText -Force) | Out-Null
Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user # Users, whatever the language
# Windows Server 2025 lets only administrators and this group in.
if (Get-LocalGroup 'OpenSSH Users' -ErrorAction SilentlyContinue) {
    Add-LocalGroupMember 'OpenSSH Users' $user
}
Restart-Service sshd
# Let the account see the state of one service, as docs/administration.md explains.
$sid = (Get-LocalUser $user).SID
$rules = (sc.exe sdshow sshd) -join ''
sc.exe sdset sshd ($rules -replace '^D:', "D:(A;;LC;;;$sid)")

$account = @{
    platform = 'windows'; host = '127.0.0.1'; port = 22; user = $user; password = $password
    auth = 'password'; shell = $Shell
}
$account | ConvertTo-Json | Set-Content -Encoding utf8 $File
"ready: set NESTYX_SERVER to $File and run pytest tests/servers"
