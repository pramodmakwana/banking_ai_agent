# Cheapest AWS deployment: one server you switch on for demos

This runs the whole project, including the free Ollama models, on **one EC2 server**
with the same Docker Compose setup you use locally. The server is **stopped by
default**: you start it before a demo and stop it after. While stopped you pay only
for its disk, about USD 2.60 a month.

Compared with the full ECS and RDS setup in [deploy.md](deploy.md) (about USD 60 to 90
a month), this costs about **USD 4 a month for 10 hours of demos**.

Everything is in [infra/ec2](../infra/ec2). These steps are written for **Git Bash on
Windows**; they work the same on macOS and Linux.

## What it costs

Prices for `eu-west-1` (Ireland), checked December 2026. AWS credits pay for all of it.

| Item | Price | When you pay |
|---|---|---|
| Server `m7i-flex.large` (2 vCPU, 8 GB) | USD 0.107 an hour | only while running |
| Public IP address | USD 0.005 an hour | only while running |
| Disk, 30 GB gp3 | about USD 2.64 a month | always, until you tear down |
| Idle alarm, budget alerts, Session Manager | free | |

| Usage | Per month | For 90 days |
|---|---|---|
| Stopped all month | USD 2.64 | about USD 8 |
| 10 hours of demos a month | about USD 3.76 | about USD 11 |
| 30 hours a month | about USD 6 | about USD 18 |
| First setup (one time, 1 to 3 hours) | about USD 0.35 | |

With USD 130 of credit, 10 hours a month for 90 days uses about **USD 12**, leaving
about USD 118 for other projects. On a paid plan, `t3.xlarge` (4 vCPU, 16 GB, USD 0.18
an hour) answers about twice as fast and costs about USD 14 for the same 90 days.

**Safety nets, so a forgotten server cannot drain your credit:**

1. It stops itself after **60 minutes of low CPU** (CloudWatch alarm).
2. It shuts itself down **3 hours after every start**, busy or not.
3. AWS emails you when the month's usage passes **USD 10** and **USD 50** (measured
   before credits, so the alerts work while credits pay the bill).

You can change all three in `terraform.tfvars` (see `variables.tf`).

## What gets created

- One EC2 server (Ubuntu 24.04) in your account's default network. No load balancer,
  no NAT gateway, no Elastic IP, no database service: those are what make the other
  setup expensive.
- A firewall (security group) that allows the app on **port 443 only from your own IP**
  (and any addresses you add). Port 80 is open to everyone, but only answers the certificate check
  and redirects to HTTPS. Postgres, Redis, MinIO, Ollama and the API are not
  reachable from the internet. There is no SSH port; you get a browser shell through
  AWS Session Manager instead.
- On first boot the server installs Docker, clones this repository, writes `.env`
  with a random `AUTH_SECRET`, builds the images, downloads the models, loads the demo
  data and (by default) lets the agents investigate every demo case, so results are
  ready when you show it.

The app is served over HTTPS with a free Let's Encrypt certificate for the server's current IP
address. A new one is made after every start, which takes up to a minute. All data is synthetic.
Never put real personal data in it.

---

## Step 0. Check which AWS plan you have

Open the [AWS Billing console](https://console.aws.amazon.com/billing/home). If it
says **Free plan**, keep the default server `m7i-flex.large`: the Free plan only allows
small "free tier eligible" server types. If you are on a **Paid plan**, you may pick
`t3.xlarge` for faster answers.

Credits: Billing, **Credits** shows what is left.

## Step 1. Install the AWS CLI and Terraform

Open **Git Bash** and paste:

```bash
winget install -e --id Amazon.AWSCLI --accept-source-agreements --accept-package-agreements
winget install -e --id Hashicorp.Terraform --accept-source-agreements --accept-package-agreements
```

Accept any prompts. Then **close Git Bash and open it again** (so it finds the new
programs), and check:

```bash
aws --version
terraform -version
```

Both should print a version. If `winget` is not found, install from
[the AWS CLI installer](https://awscli.amazonaws.com/AWSCLIV2.msi) and
[Terraform for Windows](https://developer.hashicorp.com/terraform/install#windows)
instead.

## Step 2. Create an access key and sign in from Git Bash

Do not use your root account's keys. Create a separate user for Terraform:

1. Open the [IAM console, Users](https://console.aws.amazon.com/iam/home#/users) and
   click **Create user**.
2. User name: `terraform`. Click **Next**.
3. Choose **Attach policies directly**, tick **AdministratorAccess**, click **Next**,
   then **Create user**.
4. Click the new user `terraform`, open the **Security credentials** tab, and under
   **Access keys** click **Create access key**.
5. Choose **Command Line Interface (CLI)**, tick the confirmation box, click **Next**,
   then **Create access key**.
6. Keep this page open. You need the **Access key** and the **Secret access key**
   (shown only once).

In Git Bash:

```bash
aws configure
```

Paste the access key, then the secret key, then type `eu-west-1` for the region and
`json` for the output format. Check it works:

```bash
aws sts get-caller-identity
```

It should print your account number. Your keys are stored in `~/.aws/credentials` on
your computer; never paste them into the repository or a chat.

## Step 3. Get the latest code

If you already cloned the repository:

```bash
cd ~/banking_ai_agent     # or wherever you cloned it
git pull
```

Otherwise:

```bash
cd ~
git clone https://github.com/pramodmakwana/banking_ai_agent.git
cd banking_ai_agent
```

## Step 4. Choose your settings

```bash
cd infra/ec2
cp terraform.tfvars.example terraform.tfvars
notepad terraform.tfvars
```

In Notepad set:

- `demo_password`: the password you will use to sign in. At least 12 letters, digits,
  dots, dashes or underscores.
- `alert_email`: your email, for the budget alerts.
- `instance_type`: leave `m7i-flex.large` on the Free plan.
- `chat_model`: `qwen2.5:7b` (same as local) or `qwen2.5:3b` (faster on the small
  server, weaker answers).

Save and close Notepad. `terraform.tfvars` is ignored by git, so it is never pushed.

## Step 5. Create the server

```bash
terraform init
terraform apply
```

Terraform lists what it will create and asks **Enter a value**: type `yes`. After
about a minute it prints `url = "https://..."`.

Keep this folder (`infra/ec2`): the files Terraform writes here (`terraform.tfstate`)
are how it remembers what it created, and you need them to delete it later.

## Step 6. Wait for the first setup (30 minutes to 3 hours)

The server now installs and builds everything. To watch it:

1. Open the [EC2 console, Instances](https://console.aws.amazon.com/ec2/home?region=eu-west-1#Instances:),
   tick `banking-ai-agent`, click **Connect**.
2. Choose the **Session Manager** tab and click **Connect**. (If the button is grey,
   wait 2 to 3 minutes and refresh.)
3. In the black window that opens, paste:

   ```bash
   sudo tail -f /var/log/banking-setup.log
   ```

- About 20 to 40 minutes in, the app is up and the demo cases are loaded.
- The agents then investigate every demo case, which can take 1 to 2 hours more on
  this CPU-only server. The last line becomes `SETUP COMPLETE`.

The idle and 3-hour auto-stops only start after setup finishes, so the first setup is
never cut short.

## Step 7. Open the app

Open the `url` from step 5 in your browser and sign in as
`analyst@northbridge.example` with your `demo_password`. The other demo users are in
[deploy.md, section A.7](deploy.md#7-use-it).

Answers take longer than on your PC (the server has no GPU): a fresh agent run can take
several minutes. For demos, show the cases that were investigated during setup, and
start one live run while you talk.

## Step 8. Every demo after that

From `infra/ec2` in Git Bash:

```bash
bash scripts/start.sh     # starts the server, waits, prints the address
bash scripts/status.sh    # running or stopped, and the address
bash scripts/stop.sh      # stop it when you are done
```

The address **changes on every start** (a fixed address would cost USD 3.60 a month),
so use the one `start.sh` prints. Your data stays on the disk between starts.

**Your home IP changed** (the page does not load, but `status.sh` says running): run
`terraform apply` again and type `yes`. It adds your new IP.

**Sharing a live demo with someone else:** in `terraform.tfvars` set
`allowed_cidrs = ["0.0.0.0/0"]`, run `terraform apply`, share the address, and set it
back to `[]` with another `terraform apply` afterwards. Anyone with the address can
then see the sign-in page, so use a strong `demo_password`. For a recruiter who may
look at any time, a recorded video of the demo costs nothing.

## Step 9. Update the code on the server

**With the pipeline (recommended).** GitHub builds, scans and signs the images, then deploys them
with a one-hour AWS role instead of a stored key. Set it up once:

1. In `infra/aws-oidc`, run `terraform init` and `terraform apply` with the same `region` as the
   server. It prints `role_arn`. If AWS says the provider already exists, add
   `-var create_provider=false`.
2. In GitHub: Settings, Environments, New environment `production`. Under deployment branches allow
   only `main`. Add the environment variables `AWS_ROLE_ARN` and `AWS_REGION`.
3. After the first Release run, open both packages under your profile, Packages, and set them to
   public, so the server can pull them without a password.

Then for each release: Actions, **Deploy**, Run workflow. Details and rollback:
[runbooks/deploy-and-rollback.md](runbooks/deploy-and-rollback.md).

**By hand.**

After you push changes to `main`, start the server, open a Session Manager shell (step
6) and paste:

```bash
cd /opt/banking_ai_agent
sudo git pull
sudo docker compose -f docker-compose.yml -f docker-compose.ec2.yml up -d --build
sudo docker builder prune -af
```

## Step 10. Delete everything (teardown)

When you no longer need it, from `infra/ec2`:

```bash
terraform destroy
```

Type `yes`. This deletes the server, its disk, the firewall, the alarm and the
budget, and charges stop completely. Check the
[EC2 console](https://console.aws.amazon.com/ec2/home?region=eu-west-1#Instances:)
shows no running or stopped `banking-ai-agent`, and that **Volumes** is empty.

If you will not use Terraform again, also delete the `terraform` user's access key in
the IAM console.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `terraform apply` says the instance type is not eligible for the Free Tier | You are on the Free plan: set `instance_type = "m7i-flex.large"` |
| `terraform apply` says `InsufficientInstanceCapacity` | Try again later, or another type such as `m7i-flex.large` or `t3.xlarge` |
| Page does not load | `bash scripts/status.sh`. If it is stopped, start it. If running, your IP may have changed: `terraform apply`. Right after the first apply, setup is still running (step 6) |
| Browser warns about the certificate | The first certificate takes up to a minute: reload. If it stays, port 80 is closed: run `terraform apply`, then stop and start the server |
| Server stopped during a demo | The idle alarm or 3-hour limit stopped it. `bash scripts/start.sh` and continue; nothing is lost |
| Every case escalates with "LLM" errors | Models still downloading (see the setup log), or the server is short of memory: use `chat_model = "qwen2.5:3b"` and, on the server, `sudo docker compose -f docker-compose.yml -f docker-compose.ec2.yml exec ollama ollama pull qwen2.5:3b`, then set `OLLAMA_CHAT_MODEL=qwen2.5:3b` in `/opt/banking_ai_agent/.env` and run the `up -d` command from step 9 |
| Sign-in fails | Use the `demo_password` from `terraform.tfvars` *at the time of the first apply*; changing it later does not change the server |
| `$'\r': command not found` from a script | Run `git pull`; the repository now forces Unix line endings for scripts |
| Session Manager button is grey | Wait a few minutes after the server starts, then refresh |
