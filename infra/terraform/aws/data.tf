# ---- Postgres 16 (pgvector is available on RDS), Redis, document bucket, image repos ----

resource "random_password" "db" {
  length  = 32
  special = false
}

resource "random_password" "auth_secret" {
  length  = 48
  special = false
}

resource "aws_db_subnet_group" "main" {
  name       = var.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_instance" "main" {
  #checkov:skip=CKV_AWS_293:Demo stack: terraform destroy must work
  #checkov:skip=CKV_AWS_157:A second zone doubles the database cost
  #checkov:skip=CKV_AWS_353:Not available on db.t4g.micro
  #checkov:skip=CKV_AWS_118:Enhanced monitoring is billed; turn it on before real data
  #checkov:skip=CKV2_AWS_30:Query logging would write customer values into CloudWatch
  identifier                 = var.name
  engine                     = "postgres"
  engine_version             = "16"
  instance_class             = var.db_instance_class
  allocated_storage          = 20
  storage_encrypted          = true
  db_name                    = "bank"
  username                   = "bank"
  password                   = random_password.db.result
  db_subnet_group_name       = aws_db_subnet_group.main.name
  vpc_security_group_ids     = [aws_security_group.data.id]
  publicly_accessible        = false
  backup_retention_period    = 7
  auto_minor_version_upgrade = true
  copy_tags_to_snapshot      = true

  iam_database_authentication_enabled = true
  enabled_cloudwatch_logs_exports     = ["postgresql", "upgrade"]

  deletion_protection = false # demo stack: allow terraform destroy
  skip_final_snapshot = true
}

resource "aws_elasticache_subnet_group" "main" {
  name       = var.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_elasticache_cluster" "redis" {
  cluster_id      = var.name
  engine          = "redis"
  node_type       = var.redis_node_type
  num_cache_nodes = 1
  port            = 6379

  snapshot_retention_limit = 1

  subnet_group_name  = aws_elasticache_subnet_group.main.name
  security_group_ids = [aws_security_group.data.id]
}

resource "aws_s3_bucket" "documents" {
  #checkov:skip=CKV_AWS_18:Access logs need a second bucket; turn them on before real data
  #checkov:skip=CKV_AWS_144:Synthetic demo documents need no second region
  #checkov:skip=CKV_AWS_145:AWS-managed encryption is on; a customer key costs USD 1 a month and the data is synthetic
  #checkov:skip=CKV2_AWS_62:Nothing consumes bucket events
  bucket_prefix = "${var.name}-docs-"
  force_destroy = true # synthetic demo data only
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Old versions of a document are kept for 30 days, so an overwrite or delete can be undone.
resource "aws_s3_bucket_versioning" "documents" {
  bucket = aws_s3_bucket.documents.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "documents" {
  bucket     = aws_s3_bucket.documents.id
  depends_on = [aws_s3_bucket_versioning.documents]
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_ecr_repository" "backend" {
  #checkov:skip=CKV_AWS_136:AWS-managed encryption is on; a customer key costs USD 1 a month and the data is synthetic
  name                 = "${var.name}/backend"
  force_delete         = true
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_repository" "frontend" {
  #checkov:skip=CKV_AWS_136:AWS-managed encryption is on; a customer key costs USD 1 a month and the data is synthetic
  name                 = "${var.name}/frontend"
  force_delete         = true
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

# ---- secrets (SSM Parameter Store SecureStrings, read by the ECS execution role) ----

locals {
  secrets = merge(
    {
      DATABASE_URL = "postgresql+psycopg://bank:${random_password.db.result}@${aws_db_instance.main.address}:5432/bank"
      AUTH_SECRET  = random_password.auth_secret.result
    },
    var.openai_api_key == "" ? {} : { OPENAI_API_KEY = var.openai_api_key },
    var.anthropic_api_key == "" ? {} : { ANTHROPIC_API_KEY = var.anthropic_api_key },
    var.langfuse_secret_key == "" ? {} : { LANGFUSE_SECRET_KEY = var.langfuse_secret_key },
  )
}

resource "aws_ssm_parameter" "secret" {
  #checkov:skip=CKV_AWS_337:AWS-managed encryption is on; a customer key costs USD 1 a month and the data is synthetic
  for_each = nonsensitive(toset(keys(local.secrets)))
  name     = "/${var.name}/${each.key}"
  type     = "SecureString"
  value    = local.secrets[each.key]
}
