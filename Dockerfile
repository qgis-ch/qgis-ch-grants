# app/Dockerfile

FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy all python scripts
COPY *.py .
COPY logo.png .
COPY requirements.txt .
COPY .streamlit/ .streamlit/

RUN pip3 install --no-cache-dir -r requirements.txt

# Ohne root laufen. UID 1000 = übliche UID des Host-Users, dem ./data gehört.
# Der Code bleibt root-eigen und ist für die App nur lesbar.
RUN useradd --uid 1000 --create-home app
USER app

EXPOSE 8501

HEALTHCHECK CMD curl --fail http://localhost:8501/_stcore/health

ENTRYPOINT ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--client.toolbarMode=minimal"]
