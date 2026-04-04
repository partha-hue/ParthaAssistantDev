FROM node:22-alpine AS frontend-builder
WORKDIR /app/chatbot-ui
COPY chatbot-ui/package*.json ./
RUN npm ci
COPY chatbot-ui/ ./
RUN npm run build

FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py ./
COPY --from=frontend-builder /app/chatbot-ui/dist ./chatbot-ui/dist
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
