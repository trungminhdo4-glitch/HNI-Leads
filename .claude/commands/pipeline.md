# pipeline

Run the full OSINT discovery pipeline: Handelsregister → BA → Liquidität → HNI → Sheets.

```powershell
Set-Location "D:\projects\HNI Leads\legal_osint_berlin"
& ".venv\Scripts\python.exe" run_discovery_v3.py
```
