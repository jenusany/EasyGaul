# SFTP Web Client

A FileZilla-style SFTP file manager that runs in the browser.
Built with **Python + FastAPI** (backend) and **plain HTML/JS** (frontend).

```
Browser ←──HTTPS──→ FastAPI on AWS ←──SSH/SFTP port 22──→ School Server
```

---

## Project structure

```
sftp-webapp/
├── backend/
│   ├── main.py            # FastAPI app (all endpoints)
│   ├── requirements.txt
│   └── Dockerfile
└── frontend/
    └── index.html         # Single-file UI (no build step)
```

---

## Running locally (dev)

### 1. Backend

```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

API docs available at http://localhost:8000/docs

### 2. Frontend

Just open `frontend/index.html` in your browser, or serve it:

```bash
cd frontend
python -m http.server 3000
# open http://localhost:3000
```

Then in the app set **Host** to your school SFTP server, enter credentials, and connect.

---

## Deploying to AWS

### Option A — EC2 (simplest)

1. Launch an EC2 t3.micro (Amazon Linux 2023, free tier eligible)
2. Open security group: inbound port 80/443 (HTTP/HTTPS) from anywhere, port 22 from your IP only
3. SSH in and run:

```bash
sudo dnf install -y docker git
sudo systemctl start docker
git clone <your-repo>
cd sftp-webapp/backend
sudo docker build -t sftp-api .
sudo docker run -d -p 80:8000 --restart always sftp-api
```

4. Point your domain at the EC2 public IP.
5. Add HTTPS with Let's Encrypt + nginx (see below).

### Option B — Elastic Beanstalk (managed)

```bash
pip install awsebcli
cd backend
eb init -p docker sftp-web-client
eb create sftp-web-client-prod
eb deploy
```

### Adding HTTPS with nginx + Certbot (EC2)

```bash
sudo dnf install -y nginx certbot python3-certbot-nginx
sudo systemctl start nginx

# Edit /etc/nginx/conf.d/sftp-api.conf:
server {
    server_name api.yourdomain.com;
    location / {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}

sudo certbot --nginx -d api.yourdomain.com
```

### Deploy frontend

Since it's a single static HTML file you can host it for free on:
- **AWS S3 + CloudFront** (static website hosting)
- **Cloudflare Pages** (`wrangler pages deploy frontend/`)
- **Netlify** (drag and drop the `frontend/` folder)

Before deploying, update the `API` constant in `index.html`:

```js
// frontend/index.html, line ~280
const API = 'https://api.yourdomain.com';  // ← your backend URL
```

---

## API reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/connect` | Open SFTP session, returns session_id |
| DELETE | `/disconnect` | Close session |
| GET | `/files?path=` | List directory |
| GET | `/download?path=` | Download a file |
| POST | `/upload?path=` | Upload file(s) |
| DELETE | `/file?path=` | Delete file or empty dir |
| POST | `/rename` | Rename / move |
| POST | `/mkdir` | Create directory |
| GET | `/health` | Health check |

All endpoints except `/connect` and `/health` require `?session_id=<token>`.

---

## Security notes

- Credentials are sent over HTTPS and never written to disk — only held in memory for the session duration (30 min TTL).
- In production, restrict CORS in `main.py`:
  ```python
  allow_origins=["https://yourdomain.com"]
  ```
- Consider adding rate limiting (e.g. `slowapi`) to the `/connect` endpoint.
- If your school's firewall blocks inbound SSH from AWS IPs, the backend won't be able to reach port 22. In that case, run the backend on a machine inside the school network.
