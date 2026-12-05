# Barangay Request Hub

Final Project, INTE 301 Systems Integration and Architecture 1 (PUP Sto. Tomas).

Residents file requests (certificates, street lights, garbage, flooding...) and follow their status.
Barangay staff review requests and update the status. Four parts are integrated:

| Part | Where it runs | Folder |
|---|---|---|
| Web client (phone friendly) | GitHub Pages | `docs/` |
| Own REST API (Flask) | Render (free) | `backend/` |
| PostgreSQL database | Neon (free) | created from `DATABASE_URL` |
| Weather API (third party) | Open-Meteo (no key) | called by the API |

## Put it online (about 20 minutes, all free)

### 1. Database (Neon)
1. Sign up at https://neon.tech and create a project (any name, region Singapore if offered).
2. Copy the **connection string** (starts with `postgresql://`, ends with `sslmode=require`). Keep it secret.
   The tables are created automatically the first time the API runs.

### 2. API (Render)
1. Push this whole folder to a GitHub repository, for example `Barangay-Hub`.
2. At https://render.com choose **New > Web Service**, connect the repository and set:
   * Name: `barangay-hub-api` (the address becomes `https://barangay-hub-api.onrender.com`)
   * Root Directory: `backend`
   * Runtime: Python 3
   * Build Command: `pip install -r requirements.txt`
   * Start Command: `gunicorn app:app`
   * Instance type: Free
3. Add these **Environment Variables**:

| Name | Value |
|---|---|
| `DATABASE_URL` | the Neon connection string |
| `JWT_SECRET` | a long random text (run `python -c "import secrets;print(secrets.token_urlsafe(48))"`) |
| `STAFF_INVITE_CODE` | a code only staff know, for example `BRGY-STAFF-2026` |
| `ALLOWED_ORIGINS` | `https://ecedeyto.github.io` (your GitHub Pages address without any path) |
| `TRUST_PROXY` | `1` |

4. Open `https://barangay-hub-api.onrender.com/api/health`. It should show `{"status":"ok","database":true}`.
   The first request after a pause can take up to a minute (free plan).

### 3. Web client (GitHub Pages)
1. In `docs/config.js` set `API_BASE` to your Render address (only needed if it is not `https://barangay-hub-api.onrender.com`).
2. In the repository open **Settings > Pages**, Source **Deploy from a branch**, Branch `main`, folder `/docs`, **Save**.
3. Open `https://ecedeyto.github.io/Barangay-Hub/` on your phone.

### 4. Try it
1. **Create account** as a resident, file a request.
2. Log out, **Create account** again, tick **I am barangay staff** and enter the staff code. Open the request and change its status.
3. Log in as the resident again to see the tracking timeline.

## Run the tests (optional)
Needs Python 3.12+, PostgreSQL 16, Flask, PyJWT, requests and Playwright. See `backend/tests/`.

```
cd backend
python -m unittest discover -s tests -t . -v
```
The tests expect a local PostgreSQL test database (`TEST_PG_DSN`, see `backend/tests/helpers.py`).
