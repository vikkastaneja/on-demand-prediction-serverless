locals {
  lambda_source_dir = abspath("${path.module}\\..\\src")
}

data "archive_file" "lambda" {
  type        = "zip"
  output_path = "${path.module}\\lambda-bundle.zip"

  dynamic "source" {
    for_each = fileset(local.lambda_source_dir, "*.py")

    content {
      content  = file("${local.lambda_source_dir}\\${source.value}")
      filename = "src/${source.value}"
    }
  }
}

locals {
  lambda_environment = {
    onboard = {
      TENANTS_TABLE = aws_dynamodb_table.tenants.name
    }
    ingest = {
      TENANTS_TABLE      = aws_dynamodb_table.tenants.name
      TRAINING_BUCKET    = aws_s3_bucket.training.id
      TRAINING_QUEUE_URL = aws_sqs_queue.training.url
    }
    trainer = {
      TENANTS_TABLE   = aws_dynamodb_table.tenants.name
      TRAINING_BUCKET = aws_s3_bucket.training.id
    }
    register = {
      TENANTS_TABLE = aws_dynamodb_table.tenants.name
      MODELS_TABLE  = aws_dynamodb_table.models.name
    }
    predict = {
      TENANTS_TABLE   = aws_dynamodb_table.tenants.name
      MODELS_TABLE    = aws_dynamodb_table.models.name
      TRAINING_BUCKET = aws_s3_bucket.training.id
    }
    offboard = {
      TENANTS_TABLE      = aws_dynamodb_table.tenants.name
      DELETION_QUEUE_URL = aws_sqs_queue.deletions.url
    }
    "delete-worker" = {
      TENANTS_TABLE   = aws_dynamodb_table.tenants.name
      MODELS_TABLE    = aws_dynamodb_table.models.name
      TRAINING_BUCKET = aws_s3_bucket.training.id
    }
  }
}

resource "aws_lambda_function" "app" {
  for_each = local.lambda_environment

  function_name    = "einstein-${each.key}"
  role             = aws_iam_role.lambda[each.key].arn
  handler          = "src.${replace(each.key, "-", "_")}.lambda_handler"
  runtime          = "python3.11"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  timeout          = each.key == "delete-worker" ? 50 : 15
  memory_size      = 128

  environment {
    variables = each.value
  }

  depends_on = [
    aws_iam_role_policy_attachment.logging,
    aws_iam_role_policy.onboard,
    aws_iam_role_policy.ingest,
    aws_iam_role_policy.trainer,
    aws_iam_role_policy.register,
    aws_iam_role_policy.predict,
    aws_iam_role_policy.offboard,
    aws_iam_role_policy.delete_worker
  ]
}

resource "aws_lambda_event_source_mapping" "training" {
  event_source_arn = aws_sqs_queue.training.arn
  function_name    = aws_lambda_function.app["trainer"].arn
  batch_size       = 1
}

resource "aws_lambda_event_source_mapping" "deletions" {
  event_source_arn = aws_sqs_queue.deletions.arn
  function_name    = aws_lambda_function.app["delete-worker"].arn
  batch_size       = 1
}