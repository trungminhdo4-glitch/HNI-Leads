# db-status

Show lead counts and DB health.

```powershell
Set-Location "D:\projects\HNI Leads\legal_osint_berlin"
$script = @'
import sqlite3
db = sqlite3.connect("buyer_leads.db")
total = db.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
print(f"Leads gesamt: {total}")
try:
    exported = db.execute("SELECT COUNT(*) FROM leads WHERE exported_to_sheets = 1").fetchone()[0]
    print(f"In Sheets: {exported}")
except Exception:
    pass
db.close()
'@
$script | & ".venv\Scripts\python.exe"
```
