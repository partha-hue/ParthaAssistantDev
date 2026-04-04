# Northstar Chat

Production-oriented chat application with:

- React 19 + Vite frontend
- FastAPI backend in Python
- OpenAI or Cohere model routing through environment variables
- Request validation, security headers, rate limiting, health checks, and Docker support

## Environment

Create `.env` from `.env.example` and set at least one provider key:

- `OPENAI_API_KEY`
- `COHERE_API_KEY`

Optional:

- `CHAT_PROVIDER=auto|openai|cohere|mock`
- `OPENAI_MODEL`
- `COHERE_MODEL`
- `CORS_ORIGINS`
- `TRUSTED_HOSTS`

Note: the backend also reads the legacy typo `OPENAI_API_KYE` for compatibility, but `OPENAI_API_KEY` is the correct variable name.

## Local development

Backend:

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Frontend:

```bash
cd chatbot-ui
npm install
npm run dev
```

Frontend dev server runs on `http://localhost:5173` and proxies `/api` to `http://localhost:8000`.

## Production build

```bash
cd chatbot-ui
npm run build
cd ..
uvicorn main:app --host 0.0.0.0 --port 8000 --proxy-headers
```

When the frontend build exists in `chatbot-ui/dist`, the FastAPI app serves it directly.

## Test

```bash
pytest
```

## Docker

```bash
docker build -t northstar-chat .
docker run --env-file .env -p 8000:8000 northstar-chat
```
