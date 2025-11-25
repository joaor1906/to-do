# Assistente To‑Do Conversacional

## Como rodar
```
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn backend.app:app --reload --host 0.0.0.0 --port 8000
API_BASE=http://localhost:8000 streamlit run frontend/streamlit_app.py
```
