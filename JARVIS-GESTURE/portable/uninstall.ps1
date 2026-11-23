# Removes NEXA and everything it saved on this PC (API key, chats, memory, notes, vault).
Add-Type -AssemblyName System.Windows.Forms
$dir = $PSScriptRoot
$r = [System.Windows.Forms.MessageBox]::Show(
    "Remove NEXA from this PC?`n`nThis also deletes everything it saved here: your API key, chats, memory and notes.`n`n$dir",
    "Uninstall NEXA", "YesNo", "Warning")
if ($r -ne "Yes") { exit 0 }
foreach ($p in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "NEXA.lnk"),
                 (Join-Path ([Environment]::GetFolderPath("Programs")) "Nexa"))) {
    Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue
}
# The folder holds this very script, so delete it from a detached process a moment after we exit.
Start-Process cmd.exe -WindowStyle Hidden -ArgumentList "/c ping -n 3 127.0.0.1 >nul & rmdir /s /q `"$dir`""
