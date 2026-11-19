# QGIS-CH Voting App

## Preparation

* `git clone https://github.com/qgis-ch/qgis-ch-grants.git`
* `cd qgis-ch-grants && mkdir data`
* `cp .env.example .env` and update `.env`
* Build and start the container with `docker compose build` and `docker compose up -d`
* Copy Excelsheet `projekte.template.xlsx` to `data/projekte.xlsx` and update the table
* Write out the env variables to current session `source .env` (`ADMIN_PASSWORD` is read by the app from `.env` via the container environment, not from `projekte.json`; after changing `.env` run `docker compose up -d` again)
* The container runs as user `app` (UID 1000). `data/` and all files in it must be writable for UID 1000, e.g. `sudo chown -R 1000:1000 data` (needed once if `votes.db` was created by an older, root-running version)
* Write the JSON file with projects `docker exec qgis-ch-grants-${GRANTS_YEAR} python3 /app/xlsx-to-json.py > data/projekte.json`
* Write the tokens `docker exec qgis-ch-grants-${GRANTS_YEAR} python3 /app/tokenizer.py > data/tokens.txt`
* Go to `https://qgis.ch/` (or a subdomain of `qgis.ch`). The app only accepts connections for the hosts in `server.allowedHosts` in `.streamlit/config.toml` (`qgis.ch` and `*.qgis.ch`). The reverse proxy must forward the original `Host` header (nginx: `proxy_set_header Host $host;`, Caddy does this by default)

## Local development

`.streamlit/config.toml` only allows the production hosts, so `localhost` must be allowed explicitly. Do not put this into `.env`, because `.env` is also used on the server.

Without Docker (auto-reloads on changes to `app.py`):

* `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
* `set -a; source .env; set +a` (loads `ADMIN_PASSWORD` etc. into the shell)
* `.venv/bin/streamlit run app.py --server.allowedHosts=localhost`
* Go to `http://localhost:8501/` (not `127.0.0.1`, unless you add `--server.allowedHosts=127.0.0.1` as well)

With Docker:

* Create `docker-compose.override.yaml` (gitignored, never copy it to the server). Docker Compose loads it automatically:

  ```yaml
  services:
    qgis-ch-grants:
      environment:
        STREAMLIT_SERVER_ALLOWED_HOSTS: "localhost 127.0.0.1"
  ```

  Separate the hosts with spaces, not commas (with commas every host is rejected without a warning)
* `docker compose build && docker compose up -d`
* Go to `http://localhost:8501/`

## Evaluation

* Output database table `sqlite3 data/votes.db "SELECT * FROM votes;"`
 
