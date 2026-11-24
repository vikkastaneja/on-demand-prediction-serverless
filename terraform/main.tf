resource "aws_s3_bucket" "training" {
  bucket_prefix = "einstein-lite-"
}

resource "aws_s3_bucket_public_access_block" "training" {
  bucket = aws_s3_bucket.training.id

  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_dynamodb_table" "tenants" {
  name         = "tenants"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "tenant_id"

  attribute {
    name = "tenant_id"
    type = "S"
  }
}

resource "aws_dynamodb_table" "models" {
  name         = "models"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "tenant_id"
  range_key    = "version"

  attribute {
    name = "tenant_id"
    type = "S"
  }

  attribute {
    name = "version"
    type = "S"
  }
}