# One EC2 server that runs the whole Docker Compose stack, Ollama included
# (docs/deploy-ec2.md, DEP). It is built to cost as little as possible:
# default VPC (no NAT gateway, no load balancer), no Elastic IP, no SSH port,
# and it stops itself when idle or after max_hours_per_start.

locals {
  # Graviton (ARM) instance families end their generation with "g": t4g, m7g, c7g.
  arch      = can(regex("^[a-z]+[0-9]+g[a-z]*\\.", var.instance_type)) ? "arm64" : "amd64"
  burstable = can(regex("^t[0-9]", var.instance_type))
  my_cidrs  = var.allow_my_ip ? ["${chomp(data.http.my_ip[0].response_body)}/32"] : []
  web_cidrs = toset(concat(local.my_cidrs, var.allowed_cidrs))
}

data "http" "my_ip" {
  count = var.allow_my_ip ? 1 : 0
  url   = "https://checkip.amazonaws.com"
}

# Ubuntu 24.04 LTS, newest build, from Canonical's public parameter.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/${local.arch}/hvm/ebs-gp3/ami-id"
}

data "aws_vpc" "default" {
  default = true
}

# Not every zone offers every instance type: use the first one that does.
data "aws_ec2_instance_type_offerings" "here" {
  location_type = "availability-zone"
  filter {
    name   = "instance-type"
    values = [var.instance_type]
  }
}

data "aws_subnet" "default" {
  vpc_id            = data.aws_vpc.default.id
  availability_zone = sort(data.aws_ec2_instance_type_offerings.here.locations)[0]
  default_for_az    = true
}

resource "aws_security_group" "web" {
  name = "${var.name}-web"
  # Older than the HTTPS setup: AWS would replace the whole group to change this text.
  description = "Port 80 from allowed IPs only; nothing else inbound"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  for_each          = local.web_cidrs
  security_group_id = aws_security_group.web.id
  description       = "App over HTTPS"
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# Let's Encrypt checks from changing addresses that it does not publish. Port 80 serves only
# that check and a redirect to HTTPS, never the app (Caddyfile).
resource "aws_vpc_security_group_ingress_rule" "certificate" {
  #checkov:skip=CKV_AWS_260:Let's Encrypt has no fixed addresses; port 80 only answers its check and redirects to HTTPS
  security_group_id = aws_security_group.web.id
  description       = "Certificate checks and redirect to HTTPS"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.web.id
  description       = "Packages, images, models, AWS APIs"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# Session Manager gives a browser shell from the EC2 console, so no SSH port or key.
resource "aws_iam_role" "server" {
  name = "${var.name}-server"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "server" {
  name = "${var.name}-server"
  role = aws_iam_role.server.name
}

resource "aws_instance" "server" {
  #checkov:skip=CKV_AWS_88:The only server; the security group allows the app from chosen addresses only
  #checkov:skip=CKV_AWS_126:Detailed monitoring is billed; the idle alarm works on basic metrics
  ami                                  = data.aws_ssm_parameter.ubuntu.value
  instance_type                        = var.instance_type
  subnet_id                            = data.aws_subnet.default.id
  vpc_security_group_ids               = [aws_security_group.web.id]
  iam_instance_profile                 = aws_iam_instance_profile.server.name
  associate_public_ip_address          = true
  ebs_optimized                        = true
  instance_initiated_shutdown_behavior = "stop"

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    repo_url            = var.repo_url
    git_ref             = var.git_ref
    swap_gb             = var.swap_gb
    chat_model          = var.chat_model
    embed_model         = var.embed_model
    demo_password       = var.demo_password
    precompute_demo     = var.precompute_demo
    max_hours_per_start = var.max_hours_per_start
  })

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.disk_gb
    encrypted             = true
    delete_on_termination = true
  }

  metadata_options {
    http_tokens = "required"
  }

  # Standard credits: a busy t3/t4g slows down instead of adding surplus-credit charges.
  dynamic "credit_specification" {
    for_each = local.burstable ? [1] : []
    content {
      cpu_credits = "standard"
    }
  }

  # A persistent Spot request that stops (not terminates) on interruption, so the
  # start and stop scripts keep working.
  dynamic "instance_market_options" {
    for_each = var.use_spot ? [1] : []
    content {
      market_type = "spot"
      spot_options {
        spot_instance_type             = "persistent"
        instance_interruption_behavior = "stop"
      }
    }
  }

  tags = { Name = var.name }

  lifecycle {
    # A newer Ubuntu image must not replace a server that already holds the demo.
    # A stopped server has no public address, which must not count as a change either.
    ignore_changes = [ami, user_data, associate_public_ip_address]
  }
}

# Stop the server after idle_stop_minutes of low CPU. Basic 5-minute metrics and
# the stop action are free.
resource "aws_cloudwatch_metric_alarm" "idle_stop" {
  count               = var.idle_stop_minutes > 0 ? 1 : 0
  alarm_name          = "${var.name}-idle-stop"
  alarm_description   = "Stops ${var.name} when it has been idle"
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = max(1, ceil(var.idle_stop_minutes / 5))
  threshold           = var.idle_cpu_percent
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = ["arn:aws:automate:${var.region}:ec2:stop"]
}

# Budget alerts on usage before credits, so they fire even while credits pay the bill.
resource "aws_budgets_budget" "monthly" {
  count        = var.alert_email == "" ? 0 : 1
  name         = "${var.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(max(var.budget_alerts_usd...))
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_types {
    include_credit = false
    include_refund = false
  }

  dynamic "notification" {
    for_each = toset(var.budget_alerts_usd)
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "ABSOLUTE_VALUE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alert_email]
    }
  }
}
