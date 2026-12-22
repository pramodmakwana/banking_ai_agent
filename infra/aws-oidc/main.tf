# GitHub Actions signs in to AWS with a short-lived OIDC token, so no AWS key is stored in
# GitHub. The role can start and stop the demo server and run one fixed deployment script
# on it, nothing else. IAM, OIDC and SSM documents are free.

data "aws_caller_identity" "current" {}

locals {
  issuer       = "token.actions.githubusercontent.com"
  account      = data.aws_caller_identity.current.account_id
  provider_arn = "arn:aws:iam::${local.account}:oidc-provider/${local.issuer}"
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_provider ? 1 : 0
  url            = "https://${local.issuer}"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "trust" {
  #checkov:skip=CKV_AWS_358:The subject is one exact value; the check does not know the format with owner and repository IDs
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.provider_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.issuer}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.issuer}:sub"
      values   = [var.github_subject]
    }
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "${var.name}-github-deploy"
  description          = "Assumed by the Deploy workflow through GitHub OIDC"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
  depends_on           = [aws_iam_openid_connect_provider.github]
}

data "aws_iam_policy_document" "deploy" {
  #checkov:skip=CKV_AWS_356:These read-only calls do not support resource-level permissions
  statement {
    sid       = "FindServerAndReadResults"
    actions   = ["ec2:DescribeInstances", "ssm:DescribeInstanceInformation", "ssm:GetCommandInvocation"]
    resources = ["*"]
  }
  statement {
    sid       = "StartAndStopTheDemoServer"
    actions   = ["ec2:StartInstances", "ec2:StopInstances"]
    resources = ["arn:aws:ec2:${var.region}:${local.account}:instance/*"]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.name]
    }
  }
  statement {
    sid       = "RunOnTheDemoServer"
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ec2:${var.region}:${local.account}:instance/*"]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.name]
    }
  }
  statement {
    sid       = "OnlyTheDeployScript"
    actions   = ["ssm:SendCommand"]
    resources = [aws_ssm_document.deploy.arn]
  }
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}

# The only command the role can run. Its inputs are checked against strict patterns, so a
# compromised workflow cannot turn it into a shell.
resource "aws_ssm_document" "deploy" {
  name            = "${var.name}-deploy"
  document_type   = "Command"
  document_format = "JSON"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Deploy signed images to the demo server"
    parameters = {
      Commit         = { type = "String", allowedPattern = "^[0-9a-f]{40}$" }
      BackendDigest  = { type = "String", allowedPattern = "^sha256:[0-9a-f]{64}$" }
      FrontendDigest = { type = "String", allowedPattern = "^sha256:[0-9a-f]{64}$" }
      Rehearse       = { type = "String", default = "false", allowedValues = ["true", "false"] }
    }
    mainSteps = [{
      action = "aws:runShellScript"
      name   = "deploy"
      inputs = {
        timeoutSeconds = "1500"
        runCommand = concat([
          "#!/bin/bash",
          "export COMMIT='{{ Commit }}'",
          "export BACKEND_DIGEST='{{ BackendDigest }}'",
          "export FRONTEND_DIGEST='{{ FrontendDigest }}'",
          "export REHEARSE='{{ Rehearse }}'",
        ], split("\n", replace(file("${path.module}/deploy.sh"), "\r", "")))
      }
    }]
  })
}
