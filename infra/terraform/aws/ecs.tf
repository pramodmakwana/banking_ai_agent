# Three services on one Fargate cluster: the API, the Celery worker and the web app.
# The API registers in a private DNS namespace (api.<name>.internal) so the web app and
# the worker reach it inside the VPC.

resource "aws_ecs_cluster" "main" {
  #checkov:skip=CKV_AWS_65:Container Insights is billed per metric; turn it on before real data
  name = var.name
  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

resource "aws_cloudwatch_log_group" "app" {
  #checkov:skip=CKV_AWS_158:AWS-managed encryption is on; a customer key costs USD 1 a month and the data is synthetic
  #checkov:skip=CKV_AWS_338:Demo logs; the audit trail lives in Postgres
  name              = "/ecs/${var.name}"
  retention_in_days = 14
}

resource "aws_service_discovery_private_dns_namespace" "internal" {
  name = "${var.name}.internal"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "api" {
  name = "api"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.internal.id
    dns_records {
      ttl  = 10
      type = "A"
    }
  }
}

locals {
  scheme      = local.https ? "https" : "http"
  public_url  = "${local.scheme}://${aws_lb.main.dns_name}"
  internal    = "http://api.${aws_service_discovery_private_dns_namespace.internal.name}:8000"
  backend_img = "${aws_ecr_repository.backend.repository_url}:${var.image_tag}"
  web_img     = "${aws_ecr_repository.frontend.repository_url}:${var.image_tag}"

  backend_env = merge(
    {
      ENVIRONMENT         = "production"
      STORAGE_BACKEND     = "s3"
      S3_BUCKET           = aws_s3_bucket.documents.bucket
      S3_ENDPOINT_URL     = ""
      S3_ACCESS_KEY       = ""
      S3_SECRET_KEY       = ""
      AWS_DEFAULT_REGION  = var.region
      WORKER_MODE         = "celery"
      REDIS_URL           = "redis://${aws_elasticache_cluster.redis.cache_nodes[0].address}:6379/0"
      MOCK_SYSTEMS_URL    = "${local.internal}/mock"
      AGENT_MODE          = var.agent_mode
      DOCUMENT_METHOD     = var.agent_mode
      RAG_USE_VECTOR      = "false" # no Ollama in the cloud; set to true with OpenAI embeddings
      CORS_ORIGINS        = jsonencode([local.public_url])
      LANGFUSE_PROJECT_ID = var.langfuse_project_id
    },
    var.app_env,
  )
  backend_environment = [for k, v in local.backend_env : { name = k, value = v }]
  backend_secrets     = [for k, p in aws_ssm_parameter.secret : { name = k, valueFrom = p.arn }]

  log = {
    logDriver = "awslogs"
    options = {
      awslogs-group         = aws_cloudwatch_log_group.app.name
      awslogs-region        = var.region
      awslogs-stream-prefix = "app"
    }
  }
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.backend_cpu
  memory                   = var.backend_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name             = "api"
    image            = local.backend_img
    essential        = true
    portMappings     = [{ containerPort = 8000 }]
    environment      = local.backend_environment
    secrets          = local.backend_secrets
    logConfiguration = local.log
  }])
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${var.name}-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.backend_cpu
  memory                   = var.backend_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name             = "worker"
    image            = local.backend_img
    essential        = true
    command          = ["celery", "-A", "app.worker", "worker", "--loglevel=info", "--concurrency=2"]
    environment      = local.backend_environment
    secrets          = local.backend_secrets
    logConfiguration = local.log
  }])
}

resource "aws_ecs_task_definition" "web" {
  family                   = "${var.name}-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  container_definitions = jsonencode([{
    name         = "web"
    image        = local.web_img
    essential    = true
    portMappings = [{ containerPort = 3000 }]
    environment = [
      { name = "API_URL", value = local.internal },
      { name = "PUBLIC_API_URL", value = local.public_url },
    ]
    logConfiguration = local.log
  }])
}

resource "aws_ecs_service" "api" {
  #checkov:skip=CKV_AWS_333:Public subnets replace a NAT gateway (about USD 35 a month); the security groups block inbound traffic
  name            = "api"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.api.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true # pulls images without a NAT gateway; the SG blocks inbound
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  service_registries {
    registry_arn = aws_service_discovery_service.api.arn
  }
  health_check_grace_period_seconds = 120
  depends_on                        = [aws_lb_listener.http]
}

resource "aws_ecs_service" "worker" {
  #checkov:skip=CKV_AWS_333:Public subnets replace a NAT gateway (about USD 35 a month); the security groups block inbound traffic
  name            = "worker"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.worker.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true
  }
}

resource "aws_ecs_service" "web" {
  #checkov:skip=CKV_AWS_333:Public subnets replace a NAT gateway (about USD 35 a month); the security groups block inbound traffic
  name            = "web"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.web.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 3000
  }
  depends_on = [aws_lb_listener.http]
}
