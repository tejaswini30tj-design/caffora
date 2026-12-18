# Launch Caffora Backend (port 5000) and Frontend (port 5500)
Start-Process python -ArgumentList "app.py" -WorkingDirectory "$PSScriptRoot\backend" -WindowStyle Normal
Start-Process python -ArgumentList "-m http.server 5500" -WorkingDirectory "$PSScriptRoot\frontend" -WindowStyle Normal
Write-Host "Caffora Backend running on http://127.0.0.1:5000"
Write-Host "Caffora Frontend running on http://127.0.0.1:5500"
