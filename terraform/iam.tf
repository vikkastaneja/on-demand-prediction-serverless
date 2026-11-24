resource "aws_iam_role" "lambda" {
  for_each = toset([
    "onboard", "ingest", "trainer", "register",
    "predict", "offboard", "delete-worker"
  ])

  name = "einstein-${each.key}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "logging" {
  for_each = aws_iam_role.lambda

  role       = each.value.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "onboard" {
  name = "TenantOnboarding"
  role = aws_iam_role.lambda["onboard"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["dynamodb:PutItem", "dynamodb:GetItem"]
      Resource = aws_dynamodb_table.tenants.arn
    }]
  })
}

resource "aws_iam_role_policy" "ingest" {
  name = "TenantIngest"
  role = aws_iam_role.lambda["ingest"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.tenants.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.training.arn}/raw/*"
      },
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = aws_sqs_queue.training.arn
      }
    ]
  })
}

resource "aws_iam_role_policy" "trainer" {
  name = "TrainerAccess"
  role = aws_iam_role.lambda["trainer"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.tenants.arn
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = aws_sqs_queue.training.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.training.arn}/raw/*"
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.training.arn}/models/*"
      }
    ]
  })
}

resource "aws_iam_role_policy" "register" {
  name = "RegisterAccess"
  role = aws_iam_role.lambda["register"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "dynamodb:PutItem"
        Resource = aws_dynamodb_table.models.arn
      },
      {
        Effect   = "Allow"
        Action   = "dynamodb:ConditionCheckItem"
        Resource = aws_dynamodb_table.tenants.arn
      }
    ]
  })
}

resource "aws_iam_role_policy" "predict" {
  name = "PredictAccess"
  role = aws_iam_role.lambda["predict"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "dynamodb:GetItem"
        Resource = aws_dynamodb_table.tenants.arn
      },
      {
        Effect   = "Allow"
        Action   = "dynamodb:Query"
        Resource = aws_dynamodb_table.models.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.training.arn}/models/*"
      }
    ]
  })
}

resource "aws_iam_role_policy" "offboard" {
  name = "OffboardAccess"
  role = aws_iam_role.lambda["offboard"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.tenants.arn
      },
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = aws_sqs_queue.deletions.arn
      }
    ]
  })
}

resource "aws_iam_role_policy" "delete_worker" {
  name = "DeleteWorkerAccess"
  role = aws_iam_role.lambda["delete-worker"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.tenants.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetBucketVersioning"
        Resource = aws_s3_bucket.training.arn
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = aws_sqs_queue.deletions.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.training.arn
        Condition = {
          StringLike = {
            "s3:prefix" = ["raw/*", "models/*"]
          }
        }
      },
      {
        Effect = "Allow"
        Action = "s3:DeleteObject"
        Resource = [
          "${aws_s3_bucket.training.arn}/raw/*",
          "${aws_s3_bucket.training.arn}/models/*"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:Query", "dynamodb:BatchWriteItem"]
        Resource = aws_dynamodb_table.models.arn
      }
    ]
  })
}