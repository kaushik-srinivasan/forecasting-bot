' Hidden launcher for run_local.ps1 (no console flash). Arg 1 = mode (tournament | market_pulse)
Dim mode : mode = "tournament"
If WScript.Arguments.Count > 0 Then mode = WScript.Arguments(0)
CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""C:\_workspace\metaculus-bot\tools\run_local.ps1"" -Mode " & mode, 0, False
