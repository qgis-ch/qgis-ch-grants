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
* Go to `http://localhost:8501/`

## Evaluation

* Output database table `sqlite3 data/votes.db "SELECT * FROM votes;"`
 
