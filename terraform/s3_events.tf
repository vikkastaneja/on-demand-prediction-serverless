data "aws_caller_identity" "current" {}

resource "aws_lambda_permission" "allow_s3_register" {
  statement_id   = "AllowS3Models"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.app["register"].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.training.arn
  source_account = data.aws_caller_identity.current.account_id
}

resource "aws_s3_bucket_notification" "models" {
  bucket = aws_s3_bucket.training.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.app["register"].arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "models/"
    filter_suffix       = ".json"
  }

  depends_on = [aws_lambda_permission.allow_s3_register]
}