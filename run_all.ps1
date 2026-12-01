$backendPath = Join-Path $PSScriptRoot "backend"
$frontendPath = Join-Path $PSScriptRoot "frontend"

Start-Process -FilePath "powershell" -WorkingDirectory $backendPath `
    -ArgumentList "-NoExit", "-Command", "py -m uvicorn main:app --reload"

Start-Process -FilePath "powershell" -WorkingDirectory $frontendPath `
    -ArgumentList "-NoExit", "-Command", "npm run dev"

