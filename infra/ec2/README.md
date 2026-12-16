# Single-server AWS deployment

One EC2 server running `docker-compose.yml` + `docker-compose.ec2.yml` (the full app
plus Ollama), stopped by default. About USD 4 a month for 10 hours of demos.

Step-by-step guide: [docs/deploy-ec2.md](../../docs/deploy-ec2.md).

| File | What it does |
|---|---|
| `main.tf` | server, firewall (port 80 from allowed IPs only), Session Manager role, idle-stop alarm, budget alerts |
| `user_data.sh.tftpl` | first-boot setup: Docker, clone, `.env`, build, models, seed |
| `scripts/start.sh`, `stop.sh`, `status.sh` | daily use from Git Bash |
| `../../docker-compose.ec2.yml`, `Caddyfile` | Compose overlay: Ollama service, Caddy on port 80, other ports on 127.0.0.1 only |
