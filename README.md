# FoodShare Hub (Flask + SQLite)

A working web app: `index.html` (frontend) talks to a Flask API (`app.py`) that stores everything in SQLite (`foodshare.db`).

## Run it

```
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000  (add `?demo` for a quick role switcher: http://127.0.0.1:5000/?demo)

The first start creates `foodshare.db` with sample data. To reset everything, stop the server, delete `foodshare.db`, `uploads/`, `uploads_food/`, `uploads_private/` and `secret.key`, and start again.

Test accounts (password `demo1234`): nusrat@example.com (Donor) · rakib@example.com (Volunteer) · hope@foodbank.org (NGO) · admin@foodsharehub.org (Admin)

> The app needs the server now. Opening `index.html` directly, or hosting it on GitHub Pages, will show "Server not running".

## Delivery flow

1. **Donor** posts food with the pickup address (`POST /api/posts`).
2. **Volunteer** claims it and chooses a drop-off NGO (`POST /api/posts/<id>/claim`). The server generates a 4-digit handover code and only then reveals the exact address and donor phone. Two volunteers cannot claim the same post (atomic update).
3. Volunteer taps **Mark picked up** (`/pickup`).
4. The receiving **NGO** sees the code on its dashboard. Only that NGO's account is sent the code.
5. At the NGO the volunteer enters the code and uploads a photo (`/deliver`). The server checks the code, the file type and that this volunteer owns the claim.
6. **Admin > Deliveries** lists all deliveries with times, code match and the photo. Donors and NGOs get a **Notification** at each step.

## API

| Method & path | Who | What |
|---|---|---|
| `GET /api/state` | anyone | data for the current user (addresses, phones and codes are hidden unless allowed) |
| `POST /api/signup`, `/api/login`, `/api/logout` | anyone | accounts; volunteers/NGOs upload a document and wait for admin approval |
| `POST /api/posts` | donor | create a food post (form data, optional `photo`) |
| `POST /api/posts/<id>/update` `/cancel` | donor (owner) | edit or cancel a post while it is still open |
| `POST /api/posts/<id>/unlock` | admin | unlock a delivery locked after 5 wrong codes; issues a new code |
| `POST /api/posts/<id>/claim` `/pickup` `/deliver` | volunteer/NGO | delivery steps |
| `POST /api/meals`, `/api/meals/<id>/accept` | donor / NGO | meal plans |
| `POST /api/donations`, `/api/donations/<id>/verify` `/reject` | donor, volunteer / NGO | bKash/Nagad TxID donations |
| `POST /api/applicants/<email>/approve` `/reject` | admin | approve volunteers and NGOs |
| `GET /api/docs/<email>` | admin | view an applicant's ID / certificate |
| `POST /api/notifications/read` | logged in | mark notifications as read |

## Database tables
`users`, `ngos`, `posts`, `events` (timeline), `meals`, `donations`, `notifications`.

## Safety rules
- After **5 wrong handover codes** the delivery locks, admins and the NGO get a notification, and only an admin can unlock it (a new code is issued).
- Donors can edit or cancel a post only while it is `open` (before a volunteer claims it).
- Food photos are stored in `uploads_food/` (public); delivery photos need login; ID documents are admin only.

## Put it online
Settings are read from environment variables:

| Variable | Meaning |
|---|---|
| `SECRET_KEY` | long random string for login cookies (if missing, one is generated and saved in `secret.key`) |
| `DATA_DIR` | folder for the database and uploads (point it to a persistent disk) |
| `COOKIE_SECURE` | set `1` when the site uses HTTPS |

**Render:** push this folder to GitHub, then New > Blueprint (uses `render.yaml`) or New > Web Service with build `pip install -r requirements.txt` and start `gunicorn app:app --workers 1 --threads 4`. A persistent disk needs a paid instance; on the free tier the database resets when the service restarts, which is fine for a demo (sample data is re-created).

**PythonAnywhere (free):** upload the files, create a virtualenv with `pip install flask`, add a Flask web app whose WSGI file has `from app import app as application`, and set the `SECRET_KEY` variable in the WSGI file (`os.environ['SECRET_KEY']='...'`). Files persist there, so data is kept.

## Still to do (future work)
Live GPS tracking of the volunteer, email/SMS notifications, password reset.
