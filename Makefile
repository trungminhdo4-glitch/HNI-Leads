.PHONY: test lint pipeline export db-status streamlit clean

PYTHON := .venv/Scripts/python.exe

test:
	$(PYTHON) -m pytest tests/ -x -q

test-cov:
	$(PYTHON) -m pytest tests/ -x -q --cov=legal_osint_tracker --cov-report=term-missing

lint:
	$(PYTHON) -m ruff check . --fix
	$(PYTHON) -m ruff format .

pipeline:
	$(PYTHON) run_discovery_v3.py

export:
	$(PYTHON) export_to_sheets.py

db-status:
	$(PYTHON) -c "import sqlite3; db=sqlite3.connect('buyer_leads.db'); print('Leads:', db.execute('SELECT COUNT(*) FROM leads').fetchone()[0]); db.close()"

streamlit:
	$(PYTHON) -m streamlit run legal_osint_tracker/app/streamlit_app.py

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; true
	find . -name "*.pyc" -delete 2>/dev/null; true
